# Архитектура проекта «Голос → задача»

## TL;DR

Приложение состоит из двух процессов: FastAPI (`main.py`), который принимает
webhook MAX, REST-запросы и WebSocket портала, и ARQ-воркер (`worker.py`),
который скачивает аудио, распознаёт речь, извлекает задачу через GigaChat и
пишет её в PostgreSQL. Связь между процессами идёт через один Redis: очередь
ARQ, Pub/Sub-канал `ws:events` и кэш статусов `voice:{mid}`. Все данные
пользователей изолированы по `user_id` из JWT. Для демонстрации есть
общий MAX-бот (`MAX_BOT_TOKEN`): webhook `POST /webhooks/max` создаёт
аккаунт портала по MAX `user_id` и обрабатывает команды/кнопки
(`max_integration/bot.py`, `max_integration/accounts.py`); аккаунты из него
обслуживаются тем же токеном в воркере.

## Диаграмма компонентов

```mermaid
flowchart LR
    MAX["MAX Messenger"] -->|"webhook /webhooks/max или /webhooks/max/{user_id}"| API["FastAPI<br/>main.py"]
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
    API -->|"WebSocket /ws/tasks"| PORTAL["Портал<br/>Jinja2 + JS"]
    PORTAL -->|"REST /tasks, /settings"| API
```

Источник: `main.py`, `worker.py`, `max_integration/webhook.py`,
`max_integration/events.py`, `tasks_app/websocket.py`, `deploy/docker-compose.yml`.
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
    W->>M: GET payload.url (медиа MAX), retry_async
    W->>S: transcribe(audio)
    S-->>W: transcript
    W->>DB: сохранить transcript в voice_messages
    W->>DB: user.extraction_template → get_template
    W->>G: chat/completions (json_schema шаблона, temperature=0), retry_async
    G-->>W: extraction (Pydantic-модель шаблона)
    W->>DB: INSERT tasks (UNIQUE voice_message_id, template_type, extracted_data)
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

## Sequence: мультимедиа (text, image, document)

```mermaid
flowchart LR
    M["MAX update"] --> WH["webhook<br/>text | image/photo | document/file"]
    WH -->|"message_type + text_content / file_id / original_filename"| DB[("voice_messages")]
    WH -->|enqueue process_voice| R["Redis / ARQ"]
    R --> W["worker._process_voice"]
    W -->|"text"| T1["transcript = text_content"]
    W -->|"image"| G1["get_file → VisionProvider.extract_text"]
    W -->|"document (.xls)"| X1["MSG_XLS_UNSUPPORTED → failed"]
    W -->|"document"| G2["get_file → DocumentProvider.extract_text"]
    W -->|"voice"| S1["get_file → STTProvider"]
    T1 --> TR["transcript"]
    G1 --> TR
    G2 --> TR
    S1 --> TR
    TR --> LLM["llm.extract(transcript, template)"]
    LLM --> T["Task (template_type, extracted_data)"]
```

Ветвление — в `worker.py::_process_voice`; общий хвост (LLM, `Task`, ответ в
MAX, статус в Redis, `ws:events`) не меняется. Подробно —
[guides/how-media-and-finance-work.md](guides/how-media-and-finance-work.md),
[ADR-0017](adr/0017-multi-media-input.md).

## Компоненты

| Компонент | Зачем | Где в коде | Связанные ADR |
|---|---|---|---|
| FastAPI-приложение | Точка входа HTTP/WS, lifespan, middleware `request_id`, `/health` | `main.py` | [ADR-0001](adr/0001-fastapi-as-core.md), [ADR-0012](adr/0012-structured-json-logging.md) |
| Аутентификация | Регистрация, логин, JWT, `get_current_user` | `users_app/`, `auth.py` | — |
| Задачи | CRUD `/tasks`, фильтрация по `user_id`, физическое удаление, `GET /tasks/stimul` и `GET /tasks/advice` (LLM + fallback) | `tasks_app/router.py`, `services.py`, `repository.py`, `models.py`, `schemas.py`, `dependencies.py`, `services/motivation.py` | [ADR-0002](adr/0002-sqlalchemy-2-async.md), [ADR-0015](adr/0015-soft-delete-tasks.md) |
| Настройки MAX-бота | `GET/PUT /settings/max`, шифрование токенов, регистрация webhook у MAX | `settings_app/` | [ADR-0005](adr/0005-multitenancy-one-bot-per-user.md), [ADR-0007](adr/0007-fernet-encryption.md) |
| Webhook MAX | Приём update (voice/text/image/document), проверка секрета, запись `voice_messages`, постановка в ARQ | `max_integration/webhook.py` | [ADR-0008](adr/0008-idempotency-voice-message-id.md), [ADR-0013](adr/0013-503-on-arq-pool-none.md), [ADR-0017](adr/0017-multi-media-input.md) |
| MaxClient | HTTP-клиент MAX Bot API (`get_me`, `set_webhook`, `send_message`, `get_file`) | `max_integration/client.py` | [guides/how-max-bot-works.md](guides/how-max-bot-works.md) |
| ARQ-воркер | Обработка голосового: скачивание, STT, LLM, создание задачи, ответ, событие WS | `worker.py` | [ADR-0003](adr/0003-arq-vs-celery.md) |
| STT | Распознавание речи с fallback-цепочкой | `services/stt.py` | [ADR-0006](adr/0006-stt-provider-abstraction.md) |
| Vision | OCR изображений (чеков): GigaChat Vision / Tesseract / Stub / Fallback | `services/vision.py` | [ADR-0017](adr/0017-multi-media-input.md) |
| DocumentProvider | Парсинг документов: PDF (текст/OCR), DOCX, TXT/CSV, XLSX; fallback по расширению/mime | `services/document.py` | [ADR-0019](adr/0019-document-parsing.md) |
| LLM | Извлечение по схеме шаблона через GigaChat (`extract(transcript, template)`) | `services/llm.py` | [ADR-0014](adr/0014-gigachat-json-schema.md), [ADR-0016](adr/0016-extraction-templates.md) |
| Шаблоны извлечения | Реестр 6 Pydantic-схем (4 пользовательских; `task_finance` объединяет задачи и финансы), выбор в `/settings/template`, маппинг в базовые поля `Task` | `services/extraction_templates.py`, `services/extraction_mapping.py`, `settings_app/router.py` | [ADR-0016](adr/0016-extraction-templates.md), [ADR-0018](adr/0018-finance-extraction.md) |
| Мотивация и промпты | «Дать пинка»/«Дать совет» (LLM + fallback), пользовательские промпты и лимиты символов (`/settings/prompts`) | `services/motivation.py`, `settings_app/`, `static/js/portal.js` | [guides/how-gigachat-works.md](guides/how-gigachat-works.md) |
| Retry | Повтор транзиентных ошибок (3 попытки, `2**attempt`) | `services/retry.py` | [guides/how-arq-works.md](guides/how-arq-works.md) |
| Redis | Очередь ARQ, Pub/Sub `ws:events`, статусы `voice:{mid}` (TTL 1 час) | `redis_db.py`, `services/voice_status.py`, `max_integration/events.py` | [ADR-0004](adr/0004-redis-single-instance.md) |
| WebSocket | Соединения портала, рассылка событий по `user_id` | `tasks_app/websocket.py`, `max_integration/events.py` | [ADR-0004](adr/0004-redis-single-instance.md), [ADR-0009](adr/0009-websocket-auth-query-param.md) |
| Канбан | Отдельная от задач доска: 4 фиксированные колонки с пользовательскими названиями (`users.kanban_columns`), карточки (`kanban_cards`), CRUD `/kanban*`, переиндексация `position`, WS `kanban_updated` | `kanban_app/` | [api/kanban.md](api/kanban.md) |
| Портал | HTML-каркасы (Jinja2) + ванильный JS/CSS: обзор, задачи, канбан, финансы, настройки; статика `/static` | `tasks_app/portal.py`, `templates/`, `static/` | [ADR-0011](adr/0011-jinja2-htmx-no-spa.md) |
| PostgreSQL | Основное хранилище (`users`, `max_bots`, `voice_messages`, `tasks`, `kanban_cards`) | `database.py`, `shared.py`, `migrations/` | [ADR-0002](adr/0002-sqlalchemy-2-async.md), [ADR-0010](adr/0010-postgresql-vs-sqlite.md) |
| Шифрование | Шифрование/расшифровка `bot_token` и `webhook_secret` | `services/crypto.py` | [ADR-0007](adr/0007-fernet-encryption.md) |
| Логирование | JSON-логи с `request_id` через `ContextVar` | `services/logging.py` | [ADR-0012](adr/0012-structured-json-logging.md) |
| Инфраструктура | Postgres, Redis, api, arq-worker, существующий Traefik | `deploy/docker-compose.yml`, `deploy/Dockerfile`, `entrypoint.sh` | [operations/deployment.md](operations/deployment.md) |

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
8. **Сменные шаблоны извлечения.** `Task` остаётся контейнером с базовыми
   полями, а полный payload LLM хранится в `tasks.extracted_data` (JSON)
   рядом с `template_type`; реестр схем — в `services/extraction_templates.py`,
   выбор пользователя — `users.extraction_template` (`GET/PUT
   /settings/template`). См. [ADR-0016](adr/0016-extraction-templates.md).
9. **Один движок для всех типов входа.** `voice_messages.message_type`
   (`voice` | `text` | `image` | `document`) и ветвление в воркере сводят
   голос, текст, изображения и документы к одному `transcript`; OCR и парсинг
   вынесены в `VisionProvider` и `DocumentProvider`. См.
   [ADR-0017](adr/0017-multi-media-input.md),
   [ADR-0019](adr/0019-document-parsing.md).
10. **Задачи и финансы одним шаблоном.** `TaskFinanceExtraction` объединяет
    поля задачи и `items` (доходы/расходы/переводы) в одной записи `Task`
    (JSON `extracted_data`); старые шаблоны `task`/`finance` скрыты из
    настроек, но поддерживаются для существующих задач. Повторные чеки не
    дублируются (сверка по `file_id`/`transcript`), операции удаляются
    построчно, в портале — отдельные вкладки «Задачи» и «Финансы». См.
    [ADR-0018](adr/0018-finance-extraction.md).
11. **Канбан — отдельная лёгкая сущность.** `kanban_cards` не ссылается на
    `tasks`: доска — дополнительный инструмент планирования, а не
    представление задач. Колонки фиксированы по ключам, переименовываются
    только подписи; порядок задаётся целочисленным `position` с
    переиндексацией при перемещении. См. [api/kanban.md](api/kanban.md).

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
  до перезагрузки страницы или следующего действия пользователя. См.
  [guides/how-websocket-works.md](guides/how-websocket-works.md).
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
- [guides/how-extraction-templates-work.md](guides/how-extraction-templates-work.md)
- [guides/how-media-and-finance-work.md](guides/how-media-and-finance-work.md)
- [adr/0016-extraction-templates.md](adr/0016-extraction-templates.md)
- [adr/0017-multi-media-input.md](adr/0017-multi-media-input.md)
- [adr/0018-finance-extraction.md](adr/0018-finance-extraction.md)
- [adr/0019-document-parsing.md](adr/0019-document-parsing.md)
- [README.md](../README.md) — витрина проекта
