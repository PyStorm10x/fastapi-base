# Архитектура проекта «Голос → задача»

## TL;DR

Приложение состоит из двух процессов: FastAPI (`main.py`), который принимает
webhook MAX, REST-запросы и WebSocket портала, и ARQ-воркер (`worker.py`),
который скачивает аудио, распознаёт речь, извлекает задачу через GigaChat и
пишет её в PostgreSQL. Связь между процессами идёт через один Redis: очередь
ARQ, Pub/Sub-канал `ws:events` и кэш статусов `voice:{mid}`. Все данные
пользователей изолированы по `user_id` из JWT.

## Диаграмма компонентов

```mermaid
flowchart LR
    MAX["MAX Messenger"] -->|"webhook POST /webhooks/max/{user_id}"| API["FastAPI<br/>main.py"]
    API -->|"INSERT voice_messages"| DB[("PostgreSQL")]
    API -->|"enqueue process_voice"| R["Redis"]
    R -->|"очередь ARQ"| W["ARQ worker<br/>worker.py"]
    W -->|"get_file / send_message"| MAXAPI["MAX Bot API"]
    W --> STT["STTProvider<br/>GigaAM / SaluteSpeech / Stub"]
    W --> LLM["LLMClient<br/>GigaChat / Stub"]
    W -->|"INSERT tasks"| DB
    W -->|"SET voice:{mid}"| R
    W -->|"PUBLISH ws:events"| R
    R -->|"subscriber_loop"| API
    API -->|"WebSocket /ws/tasks"| PORTAL["Портал<br/>Jinja2 + HTMX"]
    PORTAL -->|"REST /tasks, /settings"| API
```

Источник: `main.py`, `worker.py`, `max_integration/webhook.py`,
`max_integration/events.py`, `tasks_app/websocket.py`, `docker-compose.yml`.
Та же схема (в упрощённом виде) есть в [README.md](../README.md#архитектура).

## Sequence: голосовое → задача

```mermaid
sequenceDiagram
    participant M as MAX
    participant A as FastAPI webhook
    participant DB as PostgreSQL
    participant R as Redis
    participant W as ARQ worker
    participant S as STT
    participant G as GigaChat
    participant P as Портал WS

    M->>A: POST /webhooks/max/{user_id}<br/>X-Max-Bot-Api-Secret
    A->>A: verify_max_secret: 404 → 403 (inactive) → 403 (secret)
    A->>DB: INSERT voice_messages (UNIQUE max_message_id)
    A->>R: enqueue_job("process_voice", voice_message_id, request_id)
    A->>R: SET voice:{mid} = processing (TTL 1h)
    A-->>M: 200 {"ok": true}

    R->>W: process_voice(ctx, voice_message_id, request_id)
    W->>DB: есть задача с voice_message_id? → выход (идемпотентность)
    W->>DB: получить max_bots, расшифровать bot_token (Fernet)
    W->>M: GET /files/{file_id} (MAX Bot API), retry_async
    W->>S: transcribe(audio)
    S-->>W: transcript
    W->>DB: сохранить transcript в voice_messages
    W->>G: chat/completions (json_schema, temperature=0), retry_async
    G-->>W: TaskExtraction
    W->>DB: INSERT tasks (UNIQUE voice_message_id)
    W->>M: POST /messages (ответ пользователю)
    W->>R: SET voice:{mid} = done, task_id
    W->>R: PUBLISH ws:events {"user_id", "event": "task_created", "data"}
    R-->>A: subscriber_loop → ws_manager.publish_local
    A-->>P: WebSocket {"event": "task_created", "data": {...}}
```

Ключевые шаги и их код:

- проверка секрета — `max_integration/webhook.py::verify_max_secret` (строки 25–56);
- идемпотентность webhook — `max_integration/webhook.py` (строки 146–186);
- постановка в очередь — `max_integration/webhook.py` (строки 188–209);
- обработка — `worker.py::process_voice` → `_process_voice` (строки 56–240);
- публикация события — `worker.py` (строки 218–240) и `max_integration/events.py::build_event`;
- рассылка по WebSocket — `main.py::_ws_event_handler` → `tasks_app/websocket.py::ConnectionManager.publish_local`.

## Компоненты

| Компонент | Зачем | Где в коде | Связанные ADR |
|---|---|---|---|
| FastAPI-приложение | Точка входа HTTP/WS, lifespan, middleware `request_id`, `/health` | `main.py` | [ADR-0001](adr/0001-fastapi-as-core.md), [ADR-0012](adr/0012-structured-json-logging.md) |
| Аутентификация | Регистрация, логин, JWT, `get_current_user` | `users_app/`, `auth.py` | — |
| Задачи | CRUD `/tasks`, фильтрация по `user_id`, soft-delete | `tasks_app/router.py`, `services.py`, `repository.py`, `models.py`, `schemas.py`, `dependencies.py` | [ADR-0002](adr/0002-sqlalchemy-2-async.md), [ADR-0015](adr/0015-soft-delete-tasks.md) |
| Настройки MAX-бота | `GET/PUT /settings/max`, шифрование токенов, регистрация webhook у MAX | `settings_app/` | [ADR-0005](adr/0005-multitenancy-one-bot-per-user.md), [ADR-0007](adr/0007-fernet-encryption.md) |
| Webhook MAX | Приём update, проверка секрета, запись `voice_messages`, постановка в ARQ | `max_integration/webhook.py` | [ADR-0008](adr/0008-idempotency-voice-message-id.md), [ADR-0013](adr/0013-503-on-arq-pool-none.md) |
| MaxClient | HTTP-клиент MAX Bot API (`get_me`, `set_webhook`, `send_message`, `get_file`) | `max_integration/client.py` | [guides/how-max-bot-works.md](guides/how-max-bot-works.md) |
| ARQ-воркер | Обработка голосового: скачивание, STT, LLM, создание задачи, ответ, событие WS | `worker.py` | [ADR-0003](adr/0003-arq-vs-celery.md) |
| STT | Распознавание речи с fallback-цепочкой | `services/stt.py` | [ADR-0006](adr/0006-stt-provider-abstraction.md) |
| LLM | Извлечение задачи из транскрипта через GigaChat | `services/llm.py` | [ADR-0014](adr/0014-gigachat-json-schema.md) |
| Retry | Повтор транзиентных ошибок (3 попытки, `2**attempt`) | `services/retry.py` | [guides/how-arq-works.md](guides/how-arq-works.md) |
| Redis | Очередь ARQ, Pub/Sub `ws:events`, статусы `voice:{mid}` (TTL 1 час) | `redis_db.py`, `services/voice_status.py`, `max_integration/events.py` | [ADR-0004](adr/0004-redis-single-instance.md) |
| WebSocket | Соединения портала, рассылка событий по `user_id` | `tasks_app/websocket.py`, `max_integration/events.py` | [ADR-0004](adr/0004-redis-single-instance.md), [ADR-0009](adr/0009-websocket-auth-query-param.md) |
| Портал | HTML-страницы и HTMX-фрагмент списка задач | `tasks_app/portal.py`, `templates/` | [ADR-0011](adr/0011-jinja2-htmx-no-spa.md) |
| PostgreSQL | Основное хранилище (`users`, `max_bots`, `voice_messages`, `tasks`) | `database.py`, `shared.py`, `migrations/` | [ADR-0002](adr/0002-sqlalchemy-2-async.md), [ADR-0010](adr/0010-postgresql-vs-sqlite.md) |
| Шифрование | Шифрование/расшифровка `bot_token` и `webhook_secret` | `services/crypto.py` | [ADR-0007](adr/0007-fernet-encryption.md) |
| Логирование | JSON-логи с `request_id` через `ContextVar` | `services/logging.py` | [ADR-0012](adr/0012-structured-json-logging.md) |
| Инфраструктура | Postgres, Redis, api, arq-worker, Traefik | `docker-compose.yml`, `Dockerfile`, `entrypoint.sh` | [operations/deployment.md](operations/deployment.md) |

## Почему так: ключевые решения

1. **ARQ вместо Celery.** Воркер асинхронный, использует тот же Redis и
   не тянет отдельный брокер. Для двух шагов обработки Celery — лишняя
   инфраструктура. См. [ADR-0003](adr/0003-arq-vs-celery.md).
2. **Один Redis на всё.** Очередь ARQ, Pub/Sub для WebSocket и кэш статусов
   `voice:{mid}` живут в одном экземпляре Redis — меньше сервисов для
   эксплуатации. Минус: Pub/Sub не гарантирует доставку. См.
   [ADR-0004](adr/0004-redis-single-instance.md).
3. **Мультитенантность «один пользователь = один MAX-бот».** `max_bots.user_id`
   UNIQUE, `user_id` берётся из JWT (REST) или из сегмента URL (webhook),
   репозиторий всегда фильтрует по `user_id`. См.
   [ADR-0005](adr/0005-multitenancy-one-bot-per-user.md).
4. **Идемпотентность на уровне БД.** `voice_messages.max_message_id` UNIQUE и
   `tasks.voice_message_id` UNIQUE — повторная доставка webhook или повторный
   запуск `process_voice` не создают дублей. См.
   [ADR-0008](adr/0008-idempotency-voice-message-id.md).
5. **Секреты бота зашифрованы.** `bot_token` и `webhook_secret` хранятся в
   `max_bots` в зашифрованном виде (Fernet), в API-ответах возвращается только
   `has_token`. См. [ADR-0007](adr/0007-fernet-encryption.md).
6. **STT за абстракцией с fallback.** `STTProvider` позволяет подменить
   провайдера (GigaAM / SaluteSpeech / Stub) без изменения воркера; при отказе
   primary используется secondary. См.
   [ADR-0006](adr/0006-stt-provider-abstraction.md).
7. **WebSocket через Redis Pub/Sub.** Воркер — отдельный процесс, поэтому
   событие о задаче публикуется в `ws:events`, а FastAPI пересылает его
   подключённым сокетам своего `user_id`. Аутентификация WS — `?token=<jwt>`
   (осознанный trade-off). См. [ADR-0004](adr/0004-redis-single-instance.md),
   [ADR-0009](adr/0009-websocket-auth-query-param.md).

## Что было бы, если...

- **Без ARQ (обработка прямо в webhook).** Webhook ждал бы скачивание файла,
  STT и GigaChat — секунды на каждый запрос. MAX ретраил бы webhook по
  таймауту, а повторные запросы создавали бы дубли задач. См.
  [ADR-0003](adr/0003-arq-vs-celery.md).
- **Без UNIQUE `voice_message_id`.** Повторная доставка webhook или повторный
  запуск `process_voice` (например, ARQ перезапустил задачу) создали бы вторую
  задачу с тем же голосовым. См.
  [guides/how-idempotency-works.md](guides/how-idempotency-works.md).
- **Без Redis Pub/Sub.** Воркер не смог бы напрямую отправить событие в
  WebSocket, открытый в процессе FastAPI: портал не узнал бы о новой задаче
  до перезагрузки списка (HTMX-таймер всё равно перезапрашивает
  `/portal/tasks/items`). См. [guides/how-websocket-works.md](guides/how-websocket-works.md).
- **Без Fernet.** Токены MAX-ботов лежали бы в БД в открытом виде; утечка
  дампа PostgreSQL означала бы утечку ботов всех пользователей. См.
  [ADR-0007](adr/0007-fernet-encryption.md).

## Try it yourself

```bash
# Проверить, что приложение живо
curl http://localhost:8000/health        # → {"status":"ok"}

# Идемпотентность webhook (дубликат не создаёт вторую voice_message)
pytest tests/test_webhook.py -k duplicate_creates_single_voice_message -v

# Идемпотентность воркера (второй вызов process_voice ничего не создаёт)
pytest tests/test_stt_llm.py -k process_voice_second_call_is_idempotent -v

# Событие из воркера доходит до subscriber и ConnectionManager
pytest tests/test_worker_events.py -k publishes_to_redis_and_subscriber -v

# Статусы голосовых в Redis (TTL 1 час)
redis-cli keys 'voice:*'
redis-cli get 'voice:<max_message_id>'
```

## Связанные документы

- [index.md](index.md) — навигация
- [glossary.md](glossary.md) — термины
- [adr/README.md](adr/README.md) — индекс ADR
- [guides/how-max-bot-works.md](guides/how-max-bot-works.md)
- [guides/how-arq-works.md](guides/how-arq-works.md)
- [guides/how-websocket-works.md](guides/how-websocket-works.md)
- [guides/how-idempotency-works.md](guides/how-idempotency-works.md)
- [guides/how-multitenancy-works.md](guides/how-multitenancy-works.md)
- [README.md](../README.md) — витрина проекта
