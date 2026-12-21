# Деплой на VPS

## TL;DR

Production-сервер аналогичен примеру `sentinel/`: на нём уже работает
Traefik, подключённый к внешней docker-сети `web` (порты 80/443 заняты им).
Проект клонируется в `/opt/voice-task`; конфигурация деплоя лежит в `deploy/`:
`docker-compose.yml`, `Dockerfile`, `.env.example`, `deploy.sh`.

Push в `main` запускает GitHub Actions: тесты → сборка образа → публикация в
Docker Hub (`voice-task`) → SSH-деплой на сервер (`git pull`,
`docker compose pull`, `up -d --no-build`) → Telegram-уведомление. Вручную на
сервере: `bash deploy/deploy.sh`. Пошаговый чек-лист — в
[../VPS_CHECKLIST.md](../VPS_CHECKLIST.md).

## Что нужно

| Ресурс | Требование |
|---|---|
| VPS | Linux (Ubuntu/Debian), Docker Engine + Docker Compose v2 |
| Traefik | Уже запущенный Traefik с entrypoint `websecure` и certresolver `letsencrypt`, подключённый к сети `web` (или другой — тогда задайте `TRAEFIK_NETWORK`) |
| Домен | A-запись на IP VPS; `DOMAIN` в `deploy/.env` |
| Секреты | `JWT_SECRET` (≥32 случайных символа), `FERNET_KEY` (валидный ключ Fernet), `GIGACHAT_CREDENTIALS` (base64 `client_id:client_secret`) |
| `MAX_API_BASE_URL` | `https://platform-api2.max.ru` — актуальный домен MAX Bot API |
| `MAX_WEBHOOK_BASE_URL` | `https://<DOMAIN>` — MAX требует публичный HTTPS на порту 443 |
| `MAX_CA_BUNDLE` | `certs/russian_trusted_root_ca.pem` — корень НУЦ Минцифры для TLS MAX (файл в репозитории) |
| `SALUTE_API_KEY` | опционально (для fallback STT) |
| `STT_PROVIDER` | `gigaam` / `salutespeech` / `stub` |
| GitHub Secrets | `DOCKER_USERNAME`, `DOCKER_PASSWORD`, `HOST`, `USER`, `SSH_KEY`, `TELEGRAM_TO`, `TELEGRAM_TOKEN` |

## Архитектура на VPS

`deploy/docker-compose.yml` поднимает 4 сервиса (без собственного Traefik):

| Сервис | Образ / сборка | Назначение |
|---|---|---|
| `postgres` | `postgres:16-alpine` | БД, volume `postgres_data`, healthcheck `pg_isready` |
| `redis` | `redis:7-alpine`, `--appendonly yes` | очередь ARQ, Pub/Sub, статусы, volume `redis_data` |
| `api` | `${DOCKER_USERNAME}/voice-task:latest` | FastAPI (`uvicorn main:app --host 0.0.0.0 --port 8000`), метки Traefik для `Host(${DOMAIN})`, сеть `web` |
| `arq-worker` | `${DOCKER_USERNAME}/voice-task:latest`, `command: ["arq", "worker.WorkerSettings"]` | обработка голоса, медиа и документов |

`api` и `arq-worker` получают `DB_URL` и `REDIS_URL` с хостами `postgres` и
`redis` (переопределяются в `environment` compose поверх `env_file`).
Traefik из внешней сети `web` проксирует HTTPS на `api:8000`; сертификат
Let's Encrypt выдаёт существующий Traefik.

`deploy/Dockerfile` — двухстадийный (`python:3.12-slim`): venv в builder,
копирование в runtime, запуск от пользователя `app` (uid 1000), `ENTRYPOINT
["/app/entrypoint.sh"]` → `alembic upgrade head` → `exec "$@"` (`CMD` —
uvicorn; для воркера `command` переопределён на `arq`). Один образ
`voice-task` используется и для `api`, и для `arq-worker`.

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

# Сеть должна существовать: её использует уже запущенный Traefik.
docker network inspect web >/dev/null 2>&1 || docker network create web

git clone <repo-url> /opt/voice-task
cd /opt/voice-task
```

## Шаг 3: `deploy/.env`

```bash
cp .env.example deploy/.env
```

Обязательно заполнить:

```env
DOCKER_USERNAME=pystorm10x   # должен совпадать с GitHub secret DOCKER_USERNAME
DOMAIN=<ваш домен>
TRAEFIK_NETWORK=web          # сеть, к которой подключён существующий Traefik
TRAEFIK_ENTRYPOINT=websecure
TRAEFIK_CERTRESOLVER=letsencrypt
JWT_SECRET=<случайная строка >= 32 символов>
JWT_EXPIRE_MINUTES=60
FERNET_KEY=<валидный Fernet-ключ>
GIGACHAT_CREDENTIALS=<base64 client_id:client_secret>
GIGACHAT_SCOPE=GIGACHAT_API_PERS
STT_PROVIDER=gigaam            # или salutespeech / stub
SALUTE_API_KEY=                # опционально
MAX_API_BASE_URL=https://platform-api2.max.ru
MAX_WEBHOOK_BASE_URL=https://<DOMAIN>
MAX_CA_BUNDLE=certs/russian_trusted_root_ca.pem
MAX_BOT_TOKEN=<токен общего бота>
MAX_WEBHOOK_SECRET=<секрет webhook, 5–256 [A-Za-z0-9_-]>
PORTAL_LINK_EXPIRE_MINUTES=10080
LOG_LEVEL=INFO
POSTGRES_USER=app
POSTGRES_PASSWORD=<надёжный пароль>
POSTGRES_DB=app
```

`DB_URL` и `REDIS_URL` в `deploy/docker-compose.yml` переопределяются на
хосты `postgres` и `redis` автоматически.

`MAX_BOT_TOKEN` и `MAX_WEBHOOK_SECRET` включают **общий бот портала**
(демо/портфолио): один бот на всё приложение, пользователь пишет `/start` —
аккаунт создаётся по MAX `user_id`, бот присылает логин/пароль и кнопку
«Открыть портал». При старте приложение само вызывает `POST /subscriptions`
на `https://<DOMAIN>/webhooks/max` (события `message_created`, `bot_started`,
`message_callback`) и `PATCH /me/commands` (меню команд). Токен берётся на
`https://business.max.ru/self` → «Чат-боты» → «⋮» → «Настройки»; секрет
придумайте сами — 5–256 символов `[A-Za-z0-9_-]`. Оставьте оба пустыми,
если нужен только режим «свой бот у пользователя» (`PUT /settings/max`,
шифрование Fernet в `max_bots`). Сертификат
`certs/russian_trusted_root_ca.pem` уже в репозитории и попадает в образ;
без него TLS-запросы к `platform-api2.max.ru` падают с
`CERTIFICATE_VERIFY_FAILED` (сертификат MAX выпущен НУЦ Минцифры).

Генерация ключей:

```bash
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Права на `.env`:

```bash
chmod 600 deploy/.env
```

> Пароль `POSTGRES_PASSWORD` в `deploy/.env` подставляется в `DB_URL`:
> `postgresql+asyncpg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@postgres:5432/${POSTGRES_DB}`.
> Если меняете пароль — меняйте его до первого запуска (или меняйте и
> `POSTGRES_PASSWORD`, и пересоздавайте volume).

## Шаг 4: GitHub Actions

Добавьте secrets в настройках репозитория:

| Secret | Назначение |
|---|---|
| `DOCKER_USERNAME` / `DOCKER_PASSWORD` | Docker Hub (логин и access token) |
| `HOST` / `USER` / `SSH_KEY` | SSH-доступ к серверу для деплоя |
| `TELEGRAM_TO` / `TELEGRAM_TOKEN` | уведомления об успехе/ошибке деплоя |

Pipeline на push в `main`:

1. `test-sqlite`, `test-postgres` — ruff и pytest.
2. `docker-build` — сборка образов и smoke-тест импорта приложения.
3. `publish` — push образа `voice-task` в Docker Hub (`latest` и SHA
   коммита).
4. `deploy` — `git pull --ff-only`, `docker compose pull`, `up -d --no-build`
   в `/opt/voice-task`.
5. `notify` / `notify-failure` — сообщение в Telegram.

## Шаг 5: запуск

Автоматически — push в `main` (см. шаг 4). Вручную на сервере:

```bash
cd /opt/voice-task
docker compose -f deploy/docker-compose.yml --env-file deploy/.env config
bash deploy/deploy.sh
```

`deploy/deploy.sh` проверяет наличие `deploy/.env` и сети Traefik, собирает
образы локально (`up -d --build`), ждёт `https://<DOMAIN>/health` и выводит
адреса портала/документации. Для деплоя готовых образов из Docker Hub:

```bash
docker compose -f deploy/docker-compose.yml --env-file deploy/.env pull
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --no-build
```

Порядок старта: `postgres`/`redis` healthy → `api` (entrypoint применяет
миграции) и `arq-worker` → существующий Traefik регистрирует роутер по меткам
`api`.

## Шаг 6: проверка после старта

1. **`/health`:**

   ```bash
   curl -fsS https://<DOMAIN>/health
   # → {"status":"ok"}
   ```

   `/health` (`main.py`) проверяет только, что приложение отвечает —
   не проверяет БД и Redis.

2. **Контейнеры:**

   ```bash
   docker compose -f deploy/docker-compose.yml --env-file deploy/.env ps
   ```

   `postgres` и `redis` — healthy; `api` и `arq-worker` — Up.

3. **Сертификат существующего Traefik:**

   ```bash
   docker logs <traefik-container> 2>&1 | grep -i "certificate obtained"
   ```

   Должно быть сообщение об успешном получении сертификата; ошибки — см.
   [troubleshooting.md](troubleshooting.md).

4. **Логи API:**

   ```bash
   docker compose -f deploy/docker-compose.yml --env-file deploy/.env logs api | tail -50
   ```

   В логах JSON-записи (`timestamp`, `level`, `event`, ...). Норма — нет
   `ARQ pool is unavailable at startup`; если есть — Redis не был доступен.

5. **Регистрация через браузер:** открыть `https://<DOMAIN>/register`,
   зарегистрироваться, войти на `/login` → попадёте на `/portal/tasks`.

6. **Настройка MAX-бота:** получить токен бота на
   `https://business.max.ru/self` → «Чат-боты» → «⋮» → «Настройки» (нужен
   верифицированный профиль ИП/юрлица/самозанятого — резидента РФ), затем
   через `PUT /settings/max` указать `bot_token` и `webhook_secret`.
   Бэкенд вызовет `GET /me`, зарегистрирует webhook
   `https://<DOMAIN>/webhooks/max/{user_id}` (`POST /subscriptions`) и
   сохранит настройки. Проверка токена:
   `curl -H "Authorization: <токен>" https://platform-api2.max.ru/me`.

7. **Голосовое в MAX → задача:** отправить боту голосовое в MAX; в портале
   задача должна появиться (или в `GET /tasks`).

8. **Идемпотентность и изоляция** — см. [../VPS_CHECKLIST.md](../VPS_CHECKLIST.md).

## Локальный запуск и production

Локальный запуск — без Docker-стека приложения: PostgreSQL и Redis можно
поднять отдельными контейнерами (`docker run`), а `uvicorn` и `arq` запустить
из venv. Подробно — [../development/setup.md](../development/setup.md).

Production-сервер с уже работающим Traefik использует
`deploy/docker-compose.yml` — без сервиса Traefik, с внешней сетью `web` и
образом `voice-task` из Docker Hub. Корневого `docker-compose.yml` в проекте
нет: вся деплой-инфраструктура собрана в `deploy/`.

Docker Desktop на Windows: провайдер Traefik может получать `400` от
`docker.sock` (новые версии Docker Engine) и не видеть метки контейнеров; а
bind-mount `acme.json` отдаёт права `777`, и Traefik отклоняет такой файл.
Поэтому полноценный деплой проверен только на Linux VPS со стандартным
`/var/run/docker.sock`.

## Обновление и откат

Автоматически — push в `main`. Вручную:

```bash
cd /opt/voice-task
git pull --ff-only
docker compose -f deploy/docker-compose.yml --env-file deploy/.env pull
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --no-build
# api применит новые миграции через entrypoint.sh
```

Откат кода — `git checkout <тег>` и повторный `up -d --build` (или сборка и
push нужного тега образа). Откат миграции — `docker compose -f
deploy/docker-compose.yml --env-file deploy/.env exec api alembic downgrade -1`
(осторожно: проверить `downgrade()` в конкретной миграции).

## Связанные документы

- [../VPS_CHECKLIST.md](../VPS_CHECKLIST.md) — пошаговый чек-лист
- [monitoring.md](monitoring.md) — логи, `/health`, что смотреть
- [troubleshooting.md](troubleshooting.md) — типовые проблемы
- [security.md](security.md) — секреты, HTTPS, Fernet, ротация
- [backup.md](backup.md) — бэкап PostgreSQL, Redis, `deploy/.env`, `acme.json` (внешний Traefik)
- [../development/setup.md](../development/setup.md) — локальный запуск
- [../adr/0001-fastapi-as-core.md](../adr/0001-fastapi-as-core.md)
- [../adr/0010-postgresql-vs-sqlite.md](../adr/0010-postgresql-vs-sqlite.md)
- [../adr/0013-503-on-arq-pool-none.md](../adr/0013-503-on-arq-pool-none.md)
- Внешняя документация: Traefik — `https://doc.traefik.io/traefik/`;
  Let's Encrypt — `https://letsencrypt.org/docs/`; Docker Compose —
  `https://docs.docker.com/compose/`.
