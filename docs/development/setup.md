# Локальный запуск

## TL;DR

Скопировать `.env.example` → `.env`, сгенерировать валидный `FERNET_KEY` и
`JWT_SECRET`, поднять Redis (или весь стек через `docker compose up -d --build`),
накатить миграции `alembic upgrade head`, запустить `uvicorn main:app --reload`
и во втором терминале — воркер `arq worker.WorkerSettings`. Проверка:
`curl http://localhost:8000/health` → `{"status":"ok"}`. Быстрый старт в
витрине — [README.md](../../README.md#быстрый-старт).

## Требования

- Python 3.12 (в CI и `Dockerfile` используется `python:3.12-slim`).
- Redis 7 (для очереди ARQ, Pub/Sub и статусов).
- PostgreSQL 16 — для прод-режима; для локальной разработки можно SQLite.
- Docker + Docker Compose — опционально (вариант «всё в контейнерах»).

## Вариант 1: локально без Docker

### Шаг 1. Клонирование и виртуальное окружение

```bash
git clone <repo-url>
cd fastapi-base

python -m venv .venv
# Windows (PowerShell):
.venv\Scripts\Activate.ps1
# Linux/Mac:
source .venv/bin/activate

pip install -r requirements.txt
```

### Шаг 2. `.env`

```bash
cp .env.example .env
```

Ключевые переменные для локального запуска (все — в `config.py::Settings`,
`extra="ignore"`):

| Переменная | Для локали | Примечание |
|---|---|---|
| `DB_URL` | `sqlite+aiosqlite:///db.sqlite3` | или `postgresql+asyncpg://app:app@localhost:5432/app` |
| `REDIS_URL` | `redis://localhost:6379/0` | |
| `JWT_SECRET` | случайная строка | в prod ≥32 символов |
| `JWT_EXPIRE_MINUTES` | `60` | |
| `FERNET_KEY` | валидный Fernet-ключ | **обязательно** — приложение падает на старте при невалидном ключе (`config.py:37–48`) |
| `GIGACHAT_CREDENTIALS` | `change-me` (если LLM не нужен) | base64 `client_id:client_secret` |
| `GIGACHAT_SCOPE` | `GIGACHAT_API_PERS` | |
| `STT_PROVIDER` | `stub` | `gigaam` / `salutespeech` / `stub` |
| `SALUTE_API_KEY` | пусто | опционально |
| `MAX_API_BASE_URL` | `https://botapi.max.ru` | |
| `MAX_WEBHOOK_BASE_URL` | `https://your-domain.example` | для локальной проверки webhook не обязателен |
| `LOG_LEVEL` | `INFO` | |

Сгенерировать ключи:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Первое — в `FERNET_KEY`, второе — в `JWT_SECRET`.

### Шаг 3. Redis

```bash
docker run -d --name redis-dev -p 6379:6379 redis:7-alpine
```

Проверка: `redis-cli ping` → `PONG`.

### Шаг 4. Миграции

```bash
alembic upgrade head
```

`migrations/env.py` берёт `DB_URL` из `config.py` (`settings.db_url`), поэтому
миграции применяются к той же БД, что и приложение. Цепочка — 6 миграций
(`users`, `tasks`, `max_bots`, `voice_messages`, `+chat_id`,
`+voice_message_id`).

### Шаг 5. API

```bash
uvicorn main:app --reload
```

Приложение стартует на `http://localhost:8000`. В `lifespan` (`main.py:34–69`)
создаются ARQ-пул, `httpx.AsyncClient`, Redis-клиент и задача
`subscriber_loop`.

### Шаг 6. ARQ-воркер (второй терминал)

```bash
arq worker.WorkerSettings
```

Без воркера webhook будет ставить задачи в очередь, но они не будут
обрабатываться. `WorkerSettings` — в `worker.py:273–277`.

### Шаг 7. Проверка

```bash
curl http://localhost:8000/health
# → {"status":"ok"}
```

Полный сценарий вручную:

1. `POST /auth/register` → `POST /auth/login` → получить `access_token`.
2. `PUT /settings/max` с `bot_token` и `webhook_secret` (нужен реальный бот
   MAX — вызовет `getMe` и `set_webhook`).
3. Отправить голосовое боту в MAX → задача появится в `GET /tasks` и в
   портале `/portal/tasks`.

Для проверки без реального MAX можно прогнать тесты (см. ниже) или
посмотреть `tests/test_webhook.py::_voice_update` — так выглядит update.

### Шаг 8. Тесты

```bash
# SQLite in-memory (быстро, по умолчанию)
pytest tests -v

# Против PostgreSQL (как в CI)
TEST_DB_URL=postgresql+asyncpg://app:app@localhost:5432/app_test pytest tests -v
```

Подробнее — [testing.md](testing.md).

## Вариант 2: всё в Docker Compose

```bash
cp .env.example .env
# заполнить DOMAIN, ACME_EMAIL, JWT_SECRET, FERNET_KEY, GIGACHAT_CREDENTIALS,
# MAX_WEBHOOK_BASE_URL=https://<DOMAIN>
touch acme.json && chmod 600 acme.json   # Linux/Mac; на Windows см. ниже
docker compose up -d --build
```

Сервисы в `docker-compose.yml`: `postgres` (16-alpine), `redis`
(7-alpine, `--appendonly yes`), `api`, `arq-worker`, `traefik` (v3.5,
Let's Encrypt). `api` и `arq-worker` ждут `service_healthy` у postgres/redis;
`api` при старте выполняет `alembic upgrade head` через `entrypoint.sh`.

> На Windows Docker Desktop Traefik может получать `400` от `docker.sock` и не
> видеть метки контейнеров, а `acme.json` в bind-mount получает права `777` —
> Traefik такой файл отклоняет. Полноценный деплой рассчитан на Linux VPS —
> см. [../operations/deployment.md](../operations/deployment.md) и
> [../VPS_CHECKLIST.md](../VPS_CHECKLIST.md).

## Если что-то пошло не так

- **Старт занимает ~10–11 секунд, в логах warning `ARQ pool is unavailable at
  startup`** — это норма в dev без Redis: `create_pool` ретраит подключение,
  затем приложение поднимается с `app.state.arq_pool = None`, и webhook
  отвечает `503 Queue unavailable`. Запустите Redis (`docker run ...`) и
  перезапустите `uvicorn`.
- **Приложение не стартует с `FERNET_KEY is not a valid Fernet key`** —
  сгенерируйте ключ командой из шага 2 и впишите в `.env` целиком.
- **`alembic upgrade head` не находит БД** — проверьте `DB_URL` в `.env`; для
  SQLite файл создаётся автоматически, для PostgreSQL БД должна существовать.
- **`pytest` не видит `main`** — запускайте из корня репозитория; в
  `tests/pytest.ini` задано `pythonpath = ..`.
- **`sqlalchemy.exc.MissingGreenlet` / событийный цикл** — проверьте, что не
  смешиваете sync-вызовы ORM; подробности в
  [../operations/troubleshooting.md](../operations/troubleshooting.md).

## Связанные документы

- [testing.md](testing.md) — тесты, фикстуры, моки
- [code-style.md](code-style.md) — конвенции кода
- [adding-feature.md](adding-feature.md) — как добавить фичу
- [../operations/deployment.md](../operations/deployment.md) — деплой на VPS
- [../operations/troubleshooting.md](../operations/troubleshooting.md) — типовые проблемы
- [../operations/security.md](../operations/security.md) — секреты и ключи
- [README.md](../../README.md#быстрый-старт) — быстрый старт в витрине
- Внешняя документация: FastAPI — `https://fastapi.tiangolo.com/tutorial/`;
  Alembic — `https://alembic.sqlalchemy.org/en/latest/tutorial.html`;
  ARQ — `https://arq-docs.helpmanual.io/`.
