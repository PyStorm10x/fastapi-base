# Деплой на VPS

## TL;DR

Деплой — Linux VPS с Docker и Docker Compose. Нужны: домен с A-записью на
IP сервера, `.env` с секретами и `DOMAIN`/`ACME_EMAIL`, файл `acme.json` с
правами `600`, затем `docker compose up -d --build`. Traefik (v3.5) получает
TLS-сертификат Let's Encrypt по TLS-challenge и проксирует HTTPS на `api:8000`;
`api` и `arq-worker` ждут healthy `postgres`/`redis`, `api` при старте делает
`alembic upgrade head`. Пошаговый чек-лист — в
[../VPS_CHECKLIST.md](../VPS_CHECKLIST.md).

## Что нужно

| Ресурс | Требование |
|---|---|
| VPS | Linux (Ubuntu/Debian), Docker Engine + Docker Compose v2, открытые порты **80** и **443** |
| Домен | A-запись на IP VPS; `DOMAIN` в `.env` |
| Email | `ACME_EMAIL` для Let's Encrypt |
| Секреты | `JWT_SECRET` (≥32 случайных символа), `FERNET_KEY` (валидный ключ Fernet), `GIGACHAT_CREDENTIALS` (base64 `client_id:client_secret`) |
| `MAX_WEBHOOK_BASE_URL` | `https://<DOMAIN>` — MAX требует публичный HTTPS |
| `SALUTE_API_KEY` | опционально (для fallback STT) |
| `STT_PROVIDER` | `gigaam` / `salutespeech` / `stub` |

## Архитектура на VPS

`docker-compose.yml` поднимает 5 сервисов:

| Сервис | Образ / сборка | Назначение |
|---|---|---|
| `postgres` | `postgres:16-alpine` | БД, volume `postgres_data`, healthcheck `pg_isready` |
| `redis` | `redis:7-alpine`, `--appendonly yes` | очередь ARQ, Pub/Sub, статусы, volume `redis_data` |
| `api` | `build: .` | FastAPI (`uvicorn main:app --host 0.0.0.0 --port 8000`), метки Traefik для `Host(${DOMAIN})` |
| `arq-worker` | `build: .`, `command: ["arq", "worker.WorkerSettings"]` | обработка голосовых |
| `traefik` | `traefik:v3.5` | 80→443 редирект, TLS Let's Encrypt (TLS-challenge), `acme.json` |

`api` и `arq-worker` получают `DB_URL` и `REDIS_URL` с хостами `postgres` и
`redis` (переопределяются в `environment` compose поверх `env_file: .env`).

Dockerfile — двухстадийный (`python:3.12-slim`): venv в builder, копирование
в runtime, запуск от пользователя `app` (uid 1000), `ENTRYPOINT
["/app/entrypoint.sh"]` → `alembic upgrade head` → `exec "$@"` (`CMD` —
uvicorn).

## Шаг 1: DNS

1. Направить A-запись домена (и при необходимости `www`) на IP VPS.
2. Дождаться обновления DNS: `dig +short <DOMAIN>` (или `nslookup`) должен
   вернуть IP VPS.

Без этого Let's Encrypt не сможет пройти проверку, Traefik не получит
сертификат.

## Шаг 2: сервер и репозиторий

```bash
# Docker и Compose (пример для Ubuntu)
sudo apt-get update
sudo apt-get install -y docker.io docker-compose-plugin
sudo systemctl enable --now docker

git clone <repo-url> /opt/voice-task
cd /opt/voice-task
```

## Шаг 3: `.env`

```bash
cp .env.example .env
```

Обязательно заполнить:

```env
DB_URL=postgresql+asyncpg://app:app@postgres:5432/app   # переопределяется compose
REDIS_URL=redis://redis:6379/0                          # переопределяется compose
JWT_SECRET=<случайная строка >= 32 символов>
JWT_EXPIRE_MINUTES=60
FERNET_KEY=<валидный Fernet-ключ>
GIGACHAT_CREDENTIALS=<base64 client_id:client_secret>
GIGACHAT_SCOPE=GIGACHAT_API_PERS
STT_PROVIDER=gigaam            # или salutespeech / stub
SALUTE_API_KEY=                # опционально
MAX_API_BASE_URL=https://botapi.max.ru
MAX_WEBHOOK_BASE_URL=https://<DOMAIN>
LOG_LEVEL=INFO
DOMAIN=<ваш домен>
ACME_EMAIL=<email для Let's Encrypt>
POSTGRES_USER=app
POSTGRES_PASSWORD=<надёжный пароль>
POSTGRES_DB=app
```

Генерация ключей:

```bash
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Права на `.env`:

```bash
chmod 600 .env
```

> Пароль `POSTGRES_PASSWORD` в `.env` влияет на `DB_URL` в compose: он
> подставляется в `postgresql+asyncpg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@postgres:5432/${POSTGRES_DB}`.
> Если меняете пароль — меняйте его до первого запуска (или меняйте и
> `POSTGRES_PASSWORD`, и пересоздавайте volume).

## Шаг 4: `acme.json`

```bash
touch acme.json
chmod 600 acme.json
```

На Linux права должны быть строго `600` — Traefik отклоняет `acme.json` с
другими правами. Файл смонтирован в контейнер Traefik как
`./acme.json:/acme.json` (`docker-compose.yml:74`).

## Шаг 5: запуск

```bash
docker compose config          # проверить синтаксис и подстановку переменных
docker compose up -d --build
docker compose ps              # все сервисы Up / healthy
```

Порядок старта: `postgres`/`redis` healthy → `api` (entrypoint применяет
миграции) и `arq-worker` → Traefik регистрирует роутер по меткам `api`.

## Шаг 6: проверка после старта

1. **`/health`:**

   ```bash
   curl -k https://<DOMAIN>/health
   # → {"status":"ok"}
   ```

   `/health` (`main.py:98–100`) проверяет только, что приложение отвечает —
   не проверяет БД и Redis.

2. **Сертификат Traefik:**

   ```bash
   docker compose logs traefik | grep -i "certificate obtained"
   ```

   Должно быть сообщение об успешном получении сертификата; ошибки — см.
   [troubleshooting.md](troubleshooting.md).

3. **Логи API:**

   ```bash
   docker compose logs api | tail -50
   ```

   В логах JSON-записи (`timestamp`, `level`, `event`, ...). Норма — нет
   `ARQ pool is unavailable at startup`; если есть — Redis не был доступен.

4. **Регистрация через браузер:** открыть `https://<DOMAIN>/register`,
   зарегистрироваться, войти на `/login` → попадёте на `/portal/tasks`.

5. **Настройка MAX-бота:** в настройках портала (или через API
   `PUT /settings/max`) указать `bot_token` и `webhook_secret`. Бэкенд
   вызовет `getMe`, зарегистрирует webhook
   `https://<DOMAIN>/webhooks/max/{user_id}` и сохранит настройки.

6. **Голосовое в MAX → задача:** отправить боту голосовое в MAX; в портале
   задача должна появиться (или в `GET /tasks`).

7. **Идемпотентность и изоляция** — см. [../VPS_CHECKLIST.md](../VPS_CHECKLIST.md).

## Почему не проверено локально

Docker Desktop на Windows: провайдер Traefik может получать `400` от
`docker.sock` (новые версии Docker Engine) и не видеть метки контейнеров; а
bind-mount `acme.json` отдаёт права `777`, и Traefik отклоняет такой файл
(README, «Известные проблемы»). Поэтому полноценный деплой проверен только на
Linux VPS со стандартным `/var/run/docker.sock`.

## Обновление и откат

```bash
git pull
docker compose up -d --build      # api применит новые миграции через entrypoint.sh
```

Откат кода — `git checkout <тег>` и повторный `up -d --build`. Откат миграции
— `docker compose exec api alembic downgrade -1` (осторожно: проверить
`downgrade()` в конкретной миграции).

## Связанные документы

- [../VPS_CHECKLIST.md](../VPS_CHECKLIST.md) — пошаговый чек-лист
- [monitoring.md](monitoring.md) — логи, `/health`, что смотреть
- [troubleshooting.md](troubleshooting.md) — типовые проблемы
- [security.md](security.md) — секреты, HTTPS, Fernet, ротация
- [backup.md](backup.md) — бэкап PostgreSQL, Redis, `acme.json`
- [../development/setup.md](../development/setup.md) — локальный запуск
- [../adr/0001-fastapi-as-core.md](../adr/0001-fastapi-as-core.md)
- [../adr/0010-postgresql-vs-sqlite.md](../adr/0010-postgresql-vs-sqlite.md)
- [../adr/0013-503-on-arq-pool-none.md](../adr/0013-503-on-arq-pool-none.md)
- Внешняя документация: Traefik — `https://doc.traefik.io/traefik/`;
  Let's Encrypt — `https://letsencrypt.org/docs/`; Docker Compose —
  `https://docs.docker.com/compose/`.
