# Голос → задача (MAX + GigaChat + STT)

## Что это

Принимает голосовые сообщения в MAX-боте, извлекает задачу через GigaChat и показывает её в веб-портале. Каждый пользователь портала имеет собственного независимого MAX-бота.

## Документация

Полная документация — в [`docs/index.md`](docs/index.md): руководство пользователя, архитектура, ADR, API, guides, разработка и эксплуатация.

## Демо

> Плейсхолдер: добавьте сюда гифку сценария «голосовое в MAX → задача в портале» и скриншот портала со списком задач.

- `docs/demo-voice-to-task.gif` — сценарий «голосовое → задача»
- `docs/demo-portal.png` — портал `/portal/tasks`

## Быстрый старт

### Через Docker Compose (рекомендуется)

```bash
# 1. Скопировать переменные окружения и заполнить секреты
cp .env.example .env

# 2. Сгенерировать валидный Fernet-ключ и JWT_SECRET
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# вписать в .env: FERNET_KEY=..., JWT_SECRET=..., DOMAIN=..., ACME_EMAIL=...

# 3. Подготовить файл для сертификатов Let's Encrypt
touch acme.json && chmod 600 acme.json

# 4. Запустить все сервисы
docker compose up -d --build

# 5. Проверить статус
curl -k https://<DOMAIN>/health   # → {"status":"ok"}
```

После старта:

1. Открыть `https://<DOMAIN>/register`, зарегистрироваться (email + пароль).
2. Войти на `/login`, попасть в `/portal/tasks`.
3. В настройках MAX-бота указать `bot_token` и `webhook_secret` своего бота
   (бэкенд валидирует токен через `getMe` и регистрирует webhook на
   `https://<DOMAIN>/webhooks/max/{user_id}`).
4. Отправить боту голосовое в MAX — задача появится в портале.

### Локально без Docker

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/Mac: source .venv/bin/activate
pip install -r requirements.txt

# Локальный .env: DB_URL=sqlite+aiosqlite:///db.sqlite3, REDIS_URL=redis://localhost:6379/0
alembic upgrade head
uvicorn main:app --reload

# В отдельном терминале — ARQ-воркер
arq worker.WorkerSettings
```

> В dev без запущенного Redis старт приложения занимает ~10–11 секунд
> (ретраи подключения ARQ pool), после чего приложение поднимается и
> webhook возвращает 503, пока Redis не появится. В проде с Redis этого нет.

## Архитектура

```mermaid
flowchart LR
    MAX[MAX Messenger] -->|webhook| WH[FastAPI /webhooks/max/:user_id]
    WH -->|voice_message| DB[(PostgreSQL)]
    WH -->|enqueue process_voice| Q[(Redis / ARQ)]
    Q --> W[ARQ worker]
    W -->|get_file| MAXAPI[MAX Bot API]
    W --> STT[STTProvider: GigaAM / SaluteSpeech / Stub]
    W --> LLM[LLMClient: GigaChat / Stub]
    LLM -->|TaskExtraction| W
    W -->|create task| DB
    W -->|sendMessage| MAXAPI
    W -->|voice:status| Q
    W -->|PUBLISH ws:events| Q
    Q -->|subscriber| API[FastAPI]
    API -->|WebSocket| PORTAL[Портал Jinja2 + HTMX]
    API --> DB
```

Ключевые решения:

- **Мультитенантность**: все запросы фильтруются по `user_id` из JWT;
  webhook определяет `user_id` по сегменту URL; `max_bots.user_id` — UNIQUE.
- **Идемпотентность**: `voice_messages.max_message_id` UNIQUE и
  `tasks.voice_message_id` UNIQUE — повторная доставка не создаёт вторую задачу.
- **Секреты**: `bot_token` и `webhook_secret` хранятся зашифрованными (Fernet);
  в API-ответах и логах не раскрываются.
- **Абстракции**: `MaxClient`, `STTProvider`, `LLMClient` мокаются в тестах.
- **События**: воркер публикует в Redis Pub/Sub (`ws:events`), FastAPI
  подписан и рассылает по WebSocket только задачам своего `user_id`.

## Переменные окружения

| Переменная | Описание | Пример |
|---|---|---|
| `DB_URL` | DSN PostgreSQL (asyncpg) или SQLite для dev | `postgresql+asyncpg://app:app@postgres:5432/app` |
| `REDIS_URL` | Redis для ARQ и Pub/Sub | `redis://redis:6379/0` |
| `JWT_SECRET` | Секрет подписи JWT (в prod ≥32 случайных символов) | `change-me-in-production` |
| `JWT_EXPIRE_MINUTES` | Время жизни access-токена, мин | `60` |
| `FERNET_KEY` | Валидный Fernet-ключ (приложение падает на старте, если невалиден) | `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `GIGACHAT_CREDENTIALS` | Base64 `client_id:client_secret` для OAuth GigaChat | `change-me` |
| `GIGACHAT_SCOPE` | Scope GigaChat | `GIGACHAT_API_PERS` |
| `STT_PROVIDER` | `stub` / `gigaam` / `salutespeech` | `stub` |
| `SALUTE_API_KEY` | Ключ SaluteSpeech (опционально) | *(пусто)* |
| `MAX_API_BASE_URL` | Базовый URL MAX Bot API | `https://botapi.max.ru` |
| `MAX_WEBHOOK_BASE_URL` | Публичный HTTPS-адрес приложения для webhook MAX | `https://your-domain.example` |
| `LOG_LEVEL` | Уровень логирования | `INFO` |
| `DOMAIN` | Домен для Traefik (docker compose) | `your-domain.example` |
| `ACME_EMAIL` | Email для Let's Encrypt | `admin@your-domain.example` |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | Учётные данные Postgres в compose | `app` / `change-me` / `app` |

## Тесты

```bash
# Локально (SQLite in-memory, быстро)
pytest tests -v

# Против PostgreSQL (как в CI)
TEST_DB_URL=postgresql+asyncpg://app:app@localhost:5432/app_test pytest tests -v
```

- По умолчанию `tests/conftest.py` поднимает SQLite in-memory (`StaticPool`),
  схема создаётся/удаляется на каждый тест.
- Если задан `TEST_DB_URL` с `postgresql`, используется PostgreSQL: схема
  создаётся один раз, а между тестами таблицы очищаются через
  `TRUNCATE ... RESTART IDENTITY CASCADE`.
- В CI (`.github/workflows/ci.yml`) два job: `test-sqlite` (ruff + pytest)
  и `test-postgres` (сервисы postgres/redis + `TEST_DB_URL`).
- Покрыто: регистрация/логин/JWT, CRUD задач, изоляция пользователей,
  soft-delete, WebSocket-события и изоляция WS, настройки MAX-бота
  (валидация, шифрование, повторный PUT), webhook (403/404/400/503,
  идемпотентность, лимит размера), STT/LLM fallback и retry, воркер
  (идемпотентность, ошибки), Redis Pub/Sub subscriber, graceful shutdown,
  структурированные логи.

## Ограничения

- **Русский язык**: интерфейс, промпты и ответы бота — только на русском,
  мультиязычность не поддерживается.
- **WebSocket-аутентификация через query-параметр** `?token=<jwt>` — токен
  может попасть в access-логи; для продакшена рекомендуется cookie или
  `Authorization`-заголовок.
- **404 при несуществующем `user_id` в webhook** раскрывает существование
  пользователя (осознанный trade-off для MVP).
- **Redis Pub/Sub не гарантирует доставку**: если subscriber отключён в
  момент публикации, событие теряется. Портал перезапрашивает список задач
  по HTMX-таймеру.
- **~11 сек старт в dev без Redis** (ретраи ARQ pool); в проде с Redis нет.
- **SQLite в дефолтных тестах, PostgreSQL в CI и проде** — диалект-специфичные
  баги ловятся job'ом `test-postgres`.
- **STT-провайдер зависит от доступности API**: SaluteSpeech — продажа новых
  пакетов физлицам прекращена, для юрлиц ограничена; поэтому реализована
  fallback-цепочка.
- **HTTPS обязателен для webhook MAX** — MAX требует TLS-эндпоинт.
- **Лимит файла 10 МБ**: проверяется в webhook, если `size` известен в
  update, иначе — в воркере при скачивании.
- **Один бот на пользователя** (`UNIQUE(user_id)` на `max_bots`).
- **CORS удалён**: портал (Jinja2 + HTMX) и API работают на одном origin.

## Почему STT через абстракцию

SaluteSpeech — внешний API, условия которого меняются (продажа новых пакетов
для физлиц прекращена, для юрлиц ограничена), а GigaAM может быть развёрнут
локально. Поэтому STT вынесен за интерфейс `STTProvider`:

- `GigaAMProvider` и `SaluteSpeechProvider` — реальные провайдеры;
- `FallbackProvider` — цепочка primary → secondary, при отказе обоих
  выбрасывается `STTUnavailable`;
- `StubProvider` — детерминированный провайдер для тестов.

Это не переусложнение, а предусмотрительность: замена или отключение
провайдера не затрагивает воркер и бизнес-логику.

## Как деплоить

1. Направить A-запись домена на VPS.
2. Установить Docker и Docker Compose.
3. Скопировать репозиторий, создать `.env` из `.env.example`, заполнить
   `DOMAIN`, `ACME_EMAIL`, `JWT_SECRET`, `FERNET_KEY`, `GIGACHAT_CREDENTIALS`,
   `MAX_WEBHOOK_BASE_URL=https://<DOMAIN>`.
4. Создать `acme.json` с правами `600`.
5. `docker compose up -d --build` — Traefik получит сертификат Let's Encrypt,
   api и arq-worker поднимутся после healthy postgres/redis.
6. Зарегистрироваться в портале, настроить MAX-бота (`PUT /settings/max`
   зарегистрирует webhook у MAX).
7. Отправить голосовое боту и убедиться, что задача появилась в портале.

## Как я тестировал интеграции

- `dependency_overrides` для `get_async_session`, `get_max_client` и
  `arq_pool` (через `app.state`) — тесты не ходят в реальные сервисы.
- `FakeMaxClient` / `FakePool` / `FakeRedis` / `StubProvider` /
  `StubLLMClient` — детерминированные заглушки.
- `httpx.MockTransport` — проверка, что `MaxClient` передаёт
  `Authorization`-заголовок и не использует query-параметр `access_token`.
- `caplog` — проверка, что секреты и транскрипты не попадают в логи.

## Известные проблемы / future work

- Redis Pub/Sub без гарантии доставки (см. «Ограничения»); при необходимости —
  Redis Streams или outbox-таблица.
- `voice:{max_message_id}` статус в Redis живёт 1 час; долговременная история
  статусов не хранится.
- UI портала минимальный (Jinja2 + HTMX), без полноценного дизайна.
- Интеграционные тесты с реальными MAX/GigaChat/STT не автоматизированы
  (требуют внешних credentials и доступности API).
- На Windows Docker Desktop провайдер Traefik может получать `400` от
  `docker.sock` (новые версии Docker Engine) и не видеть метки контейнеров;
  деплой рассчитан на Linux VPS со стандартным `/var/run/docker.sock`.
- `acme.json` на Linux должен иметь права `600`; на Windows bind-mount
  отдаёт `777`, и Traefik отклоняет такой файл.

## Лицензия

MIT.

---

`IMPLEMENTATION_PROMPT.md` оставлен в репозитории как design doc.
