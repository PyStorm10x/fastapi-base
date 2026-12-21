# Бэкап и восстановление

## TL;DR

Важнее всего — **PostgreSQL**: таблицы `users`, `max_bots` (токены
зашифрованы Fernet — без `FERNET_KEY` бесполезны), `tasks`, `voice_messages`.
Бэкап — `pg_dump` по расписанию (cron), хранение вне сервера, проверка
восстановления `pg_restore`. Redis: очередь ARQ теряется при рестарте, если
не включён AOF; в `deploy/docker-compose.yml` включён `--appendonly yes`,
статусы `voice:*` с TTL 1 час не критичны. `acme.json` — сертификаты
существующего Traefik на сервере, стоит сохранить, чтобы не упираться в
лимиты Let's Encrypt при частых пересозданиях.

## Что бэкапить

| Что | Где | Критичность | Комментарий |
|---|---|---|---|
| PostgreSQL | volume `postgres_data` (таблицы `users`, `max_bots`, `tasks`, `voice_messages`) | **Высокая** | Источник правды. `max_bots` содержит `bot_token_encrypted` и `webhook_secret_encrypted` — без `FERNET_KEY` бэкап бесполезен для токенов |
| `deploy/.env` | файл на сервере | **Высокая** | Хранить в менеджере секретов/зашифрованном месте. Без `FERNET_KEY` и `JWT_SECRET` восстановление БД не даст работающих ботов |
| `acme.json` | на сервере, у существующего Traefik | Средняя | Сертификаты Let's Encrypt; можно переполучить, но при частых пересозданиях — лимиты |
| Redis | volume `redis_data` | Низкая | Очередь ARQ, Pub/Sub (не хранится), статусы `voice:{mid}` (TTL 3600). Потеря Redis не ломает данные: `tasks`/`voice_messages` в PostgreSQL |

## PostgreSQL

### Резервная копия

В контейнере `postgres` (пользователь/БД из `deploy/.env`: `POSTGRES_USER`,
`POSTGRES_DB`):

```bash
COMPOSE="docker compose -f deploy/docker-compose.yml --env-file deploy/.env"

# Разовая копия (custom format, сжатая)
$COMPOSE exec -T postgres pg_dump -U app -d app -Fc \
  > backup_$(date +%F_%H%M).dump

# Плейн-текст (удобно читать/грепать)
$COMPOSE exec -T postgres pg_dump -U app -d app \
  > backup_$(date +%F_%H%M).sql
```

Если Postgres не в Docker:

```bash
pg_dump -U app -d app -Fc -f /backups/app_$(date +%F).dump
```

### Расписание (cron)

Пример `/etc/cron.d/voice-task-backup` на хосте:

```cron
# каждый день в 03:15 — дамп, сжатие, ротация старше 14 дней
15 3 * * * root cd /opt/voice-task && \
  docker compose -f deploy/docker-compose.yml --env-file deploy/.env \
  exec -T postgres pg_dump -U app -d app -Fc \
  > /backups/app_$(date +\%F).dump && \
  find /backups -name 'app_*.dump' -mtime +14 -delete
```

Каталог `/backups` лучше вынести на отдельный диск/объектное хранилище и
синхронизировать вне сервера (rsync, S3-совместимое хранилище).

### Восстановление

```bash
COMPOSE="docker compose -f deploy/docker-compose.yml --env-file deploy/.env"

# 1. Остановить api и arq-worker, чтобы не было записи во время восстановления
$COMPOSE stop api arq-worker

# 2. Пересоздать БД
$COMPOSE exec -T postgres psql -U app -d postgres \
  -c "DROP DATABASE IF EXISTS app; CREATE DATABASE app OWNER app;"

# 3. Восстановить custom-format дамп
$COMPOSE exec -T postgres pg_restore -U app -d app --clean --if-exists \
  < backup_2026-12-18_0315.dump

# 4. Применить миграции (на случай, если дамп старше кода)
$COMPOSE exec api alembic upgrade head

# 5. Запустить обратно
$COMPOSE start api arq-worker
```

Для `.sql`-дампа — `psql -U app -d app < backup.sql`.

Проверка после восстановления:

```bash
COMPOSE="docker compose -f deploy/docker-compose.yml --env-file deploy/.env"
$COMPOSE exec postgres psql -U app -d app -c \
  "SELECT count(*) FROM users; SELECT count(*) FROM tasks; SELECT count(*) FROM voice_messages;"
curl -fsS https://<DOMAIN>/health
```

> Без исходного `FERNET_KEY` из `deploy/.env` восстановленная БД не сможет
> расшифровать `max_bots` — пользователям придётся заново ввести токены
> бота через `PUT /settings/max`. Поэтому `deploy/.env` — часть бэкапа.

## Redis

- В `deploy/docker-compose.yml` Redis запущен с `--appendonly yes` и volume
  `redis_data` — данные переживают рестарт контейнера.
- Очередь ARQ: если задача была в Redis в момент падения и не выполнена,
  она может потеряться при потере AOF/volume; webhook её уже не повторит,
  если получил 200. Для MVP это принято (см. README «Ограничения» и
  [ADR-0004](../adr/0004-redis-single-instance.md)).
- Статусы `voice:{max_message_id}` — TTL 1 час (`services/voice_status.py`),
  не критичны: это только отображение состояния для отладки.
- Бэкап Redis (если нужен):

```bash
COMPOSE="docker compose -f deploy/docker-compose.yml --env-file deploy/.env"
$COMPOSE exec redis redis-cli BGSAVE      # или SAVE (блокирует)
$COMPOSE cp redis:/data/appendonlydir ./redis_backup_$(date +%F)
```

Восстановление — положить файлы обратно в volume `redis_data` (или
`appendonlydir`) до запуска контейнера.

## `acme.json`

- Внутри — JSON с сертификатами и приватными ключами Let's Encrypt (Traefik
  хранит их в этом файле). Права на Linux — `600`.
- Бэкап:

```bash
sudo cp acme.json /backups/acme_$(date +%F).json
sudo chmod 600 /backups/acme_*.json
```

- Восстановление: положить файл обратно с правами `600` и перезапустить
  контейнер Traefik (`docker restart <traefik-container>`).
- Если бэкапа нет — Traefik переполучит сертификат при старте (нужны DNS и
  порты 80/443, см. [deployment.md](deployment.md)).

## Связанные документы

- [deployment.md](deployment.md) — деплой, `deploy/.env`, `acme.json`
- [security.md](security.md) — `FERNET_KEY`, ротация ключей
- [monitoring.md](monitoring.md) — проверка после восстановления
- [../adr/0004-redis-single-instance.md](../adr/0004-redis-single-instance.md)
- [../adr/0007-fernet-encryption.md](../adr/0007-fernet-encryption.md)
- [../adr/0010-postgresql-vs-sqlite.md](../adr/0010-postgresql-vs-sqlite.md)
- Внешняя документация: PostgreSQL — `https://www.postgresql.org/docs/current/app-pgdump.html`,
  `https://www.postgresql.org/docs/current/app-pgrestore.html`;
  Redis persistence — `https://redis.io/docs/latest/operate/oss_and_stack/management/persistence/`.
