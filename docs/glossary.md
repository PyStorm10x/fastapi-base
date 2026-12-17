# Глоссарий

Термины, которые встречаются в коде и документации проекта.
Каждое определение — 1–3 предложения; где есть подробное объяснение,
стоит ссылка на ADR или guide.

## Архитектура и HTTP

| Термин | Определение |
|---|---|
| **FastAPI** | Python-фреймворк для HTTP API и WebSocket на ASGI. В проекте — ядро приложения: `main.py` создаёт `FastAPI(title="Голос → задача", lifespan=lifespan)` и подключает роутеры. См. [ADR-0001](adr/0001-fastapi-as-core.md). |
| **lifespan** | Асинхронный контекстный менеджер FastAPI, выполняющийся при старте и остановке приложения. В `main.py:34` в нём создаются ARQ-пул, `httpx.AsyncClient`, Redis и задача `subscriber_loop`. |
| **Depends** | Механизм внедрения зависимостей FastAPI: функция-зависимость (например, `get_current_user`, `get_async_session`) вызывается перед обработчиком. В тестах подменяется через `dependency_overrides`. |
| **dependency override** | Подмена зависимости в тестах через `app.dependency_overrides` — так тесты подменяют сессию БД, `MaxClient` и ARQ-пул, не ходя в реальные сервисы. См. [development/testing.md](development/testing.md). |
| **Pydantic v2** | Библиотека валидации и сериализации данных. В проекте — схемы запросов/ответов (`*_app/schemas.py`) с `ConfigDict(from_attributes=True)` и `model_dump()`. См. [ADR-0001](adr/0001-fastapi-as-core.md). |
| **SQLAlchemy 2.0 async** | ORM и SQL-тулкит в асинхронном режиме. В проекте — модели с `Mapped`/`mapped_column`, движок в `database.py`, сессии через `async_sessionmaker`. См. [ADR-0002](adr/0002-sqlalchemy-2-async.md). |
| **asyncpg** | Асинхронный драйвер PostgreSQL, используемый в DSN `postgresql+asyncpg://...`. См. [ADR-0010](adr/0010-postgresql-vs-sqlite.md). |
| **Alembic** | Инструмент миграций SQLAlchemy. В проекте миграции лежат в `migrations/versions/`, а `entrypoint.sh` выполняет `alembic upgrade head` при старте контейнера. См. [ADR-0002](adr/0002-sqlalchemy-2-async.md). |

## Безопасность

| Термин | Определение |
|---|---|
| **JWT** | JSON Web Token — подписанный токен с payload `{"sub": "<user_id>", "exp": ...}`. Выпускается в `auth.py::create_access_token` (HS256, секрет `JWT_SECRET`). См. [api/auth.md](api/auth.md). |
| **Bearer-токен** | Способ передать JWT в заголовке `Authorization: Bearer <token>`. В коде проверяется через `OAuth2PasswordBearer(tokenUrl="/auth/login")` в `users_app/dependencies.py`. |
| **Fernet** | Симметричное аутентифицированное шифрование из `cryptography`. В проекте шифрует `bot_token` и `webhook_secret` перед сохранением в `max_bots` (`services/crypto.py`). См. [ADR-0007](adr/0007-fernet-encryption.md). |
| **HMAC** | Код аутентификации сообщения на основе хэша. В webhook секрет сравнивается через `hmac.compare_digest` — это защищает от атак по времени. См. [guides/how-max-bot-works.md](guides/how-max-bot-works.md). |
| **Webhook** | HTTP-запрос от внешнего сервиса на наш сервер при событии. MAX отправляет webhook на `POST /webhooks/max/{user_id}` при новом сообщении. См. [api/webhooks.md](api/webhooks.md), [guides/how-max-bot-works.md](guides/how-max-bot-works.md). |
| **X-Max-Bot-Api-Secret** | HTTP-заголовок, в котором MAX передаёт `webhook_secret` бота. Проверяется в `max_integration/webhook.py::verify_max_secret`. |

## Очередь и события

| Термин | Определение |
|---|---|
| **ARQ** | Асинхронная очередь задач на Redis. В проекте — `worker.py::WorkerSettings` и функция `process_voice`. См. [ADR-0003](adr/0003-arq-vs-celery.md), [guides/how-arq-works.md](guides/how-arq-works.md). |
| **Worker** | Процесс, который забирает задачи из очереди ARQ и выполняет их. Запускается командой `arq worker.WorkerSettings`; в `docker-compose.yml` — сервис `arq-worker`. |
| **Redis Pub/Sub** | Механизм «опубликовал — все подписчики получили» без хранения истории. Воркер публикует события в канал `ws:events`, а FastAPI читает их через `subscriber_loop`. См. [ADR-0004](adr/0004-redis-single-instance.md), [guides/how-websocket-works.md](guides/how-websocket-works.md). |
| **WebSocket** | Двустороннее постоянное соединение поверх HTTP. Портал подключается к `/ws/tasks?token=<jwt>` и получает события `task_created`, `task_updated`. См. [api/websocket.md](api/websocket.md). |
| **ConnectionManager** | Класс в `tasks_app/websocket.py` с `dict[int, set[WebSocket]]`: хранит сокеты по `user_id` и рассылает им события через `publish_local`. См. [guides/how-websocket-works.md](guides/how-websocket-works.md). |

## Надёжность

| Термин | Определение |
|---|---|
| **Идемпотентность** | Свойство операции: повторный вызов не меняет результат. В проекте — три уровня: `voice_messages.max_message_id` UNIQUE, `tasks.voice_message_id` UNIQUE и Redis-статус `voice:{mid}`. См. [ADR-0008](adr/0008-idempotency-voice-message-id.md), [guides/how-idempotency-works.md](guides/how-idempotency-works.md). |
| **Retry и backoff** | Повтор операции при временной ошибке с паузой, растущей экспоненциально. В `services/retry.py::retry_async` — до 3 попыток с задержкой `2**attempt` секунд; повторяются только ошибки, признанные `is_retryable`. См. [guides/how-arq-works.md](guides/how-arq-works.md). |
| **max_message_id** | Идентификатор сообщения в MAX (`message.body.mid`). Хранится в `voice_messages` с ограничением UNIQUE — дубликат webhook не создаёт вторую запись. |
| **voice_message_id** | Внешний ключ задачи (`tasks.voice_message_id`) на запись `voice_messages` с ограничением UNIQUE — дубликат обработки не создаёт вторую задачу. |
| **Мультитенантность** | Изоляция данных разных пользователей в одном приложении. В проекте: `max_bots.user_id` UNIQUE (один бот на пользователя), все запросы фильтруются по `user_id` из JWT. См. [ADR-0005](adr/0005-multitenancy-one-bot-per-user.md), [guides/how-multitenancy-works.md](guides/how-multitenancy-works.md). |
| **Soft-delete** | «Мягкое» удаление: запись не удаляется физически, а получает статус `cancelled`. `DELETE /tasks/{id}` переводит задачу в `TaskStatus.cancelled`. См. [ADR-0015](adr/0015-soft-delete-tasks.md). |

## Интеграции

| Термин | Определение |
|---|---|
| **STT** | Speech-to-Text — распознавание речи. В проекте абстрагировано интерфейсом `STTProvider` в `services/stt.py`. См. [ADR-0006](adr/0006-stt-provider-abstraction.md), [guides/how-stt-works.md](guides/how-stt-works.md). |
| **STTProvider** | Абстрактный базовый класс с методом `transcribe(file_bytes, mime)`. Конкретные реализации: `StubProvider`, `GigaAMProvider`, `SaluteSpeechProvider`, `FallbackProvider`. |
| **FallbackProvider** | Провайдер-обёртка: пробует primary, при любой ошибке — secondary; если упали оба, выбрасывает `STTUnavailable`. |
| **STTUnavailable** | Исключение «все STT-провайдеры недоступны». Оно не считается retryable — все варианты уже испробованы, повторять бессмысленно. |
| **GigaAM** | Провайдер STT, обращающийся к HTTP-эндпоинту `/transcribe` (по умолчанию `http://localhost:8001`, переменная `GIGAAM_URL`). |
| **SaluteSpeech** | Внешний STT API от Сбера (`smartspeech.sber.ru`). Требует `SALUTE_API_KEY`; из-за изменения условий продажи используется в fallback-цепочке. |
| **LLM** | Large Language Model — языковая модель, извлекающая структуру задачи из текста. В проекте абстрагировано интерфейсом `LLMClient` (`services/llm.py`). См. [guides/how-gigachat-works.md](guides/how-gigachat-works.md). |
| **GigaChat** | LLM от Сбера. `GigaChatClient` получает OAuth-токен и вызывает `chat/completions`; в тестах заменяется `StubLLMClient`. |
| **JSON-schema response_format** | Параметр запроса к GigaChat `response_format={"type": "json_schema", ...}`, заставляющий модель вернуть JSON по заданной схеме. Плюс `temperature=0` для стабильности. См. [ADR-0014](adr/0014-gigachat-json-schema.md). |
| **MaxClient** | HTTP-клиент MAX Bot API (`max_integration/client.py`): `get_me`, `set_webhook`, `delete_webhook`, `send_message`, `get_file`. В тестах подменяется `FakeMaxClient`. |
| **HTMX и Jinja2** | Jinja2 рендерит HTML-шаблоны портала (`templates/`), HTMX подгружает фрагменты (например, `/portal/tasks/items`) без SPA-фреймворка. См. [ADR-0011](adr/0011-jinja2-htmx-no-spa.md). |
| **Traefik и acme.json** | Traefik — reverse-proxy из `docker-compose.yml`, получающий TLS-сертификаты Let's Encrypt. Сертификаты хранятся в файле `acme.json`, которому на Linux нужны права `600`. См. [operations/deployment.md](operations/deployment.md). |

## Наблюдаемость

| Термин | Определение |
|---|---|
| **ContextVar** | Контекстная переменная Python (`contextvars.ContextVar`) — значение, доступное в текущей задаче/контексте. `request_id_var` в `services/logging.py` хранит `request_id` запроса, чтобы форматтер логов мог его добавить. См. [guides/how-request-id-works.md](guides/how-request-id-works.md). |
| **request_id** | UUID, генерируемый middleware в `main.py` на каждый HTTP-запрос. Передаётся в ARQ-джоб `process_voice(..., request_id)` и попадает в JSON-логи. См. [guides/how-request-id-works.md](guides/how-request-id-works.md). |
| **Structured logging** | Логи в виде JSON-объектов с фиксированными полями (`timestamp`, `level`, `event`, `request_id`, `stage`, ...). Реализовано `JsonFormatter` в `services/logging.py`. См. [ADR-0012](adr/0012-structured-json-logging.md). |

## Связанные документы

- [index.md](index.md) — навигация по документации
- [architecture.md](architecture.md) — общая картина
- [adr/README.md](adr/README.md) — индекс архитектурных решений
