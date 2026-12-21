# Архитектурные решения (ADR)

ADR (Architecture Decision Record) фиксирует одно принятое решение: контекст,
само решение, последствия и рассмотренные альтернативы. Записи иммутабельны:
если решение пересматривается — создаётся новый ADR со статусом
`Supersedes ADR-XXXX`, а старый получает `Superseded by ADR-YYYY`.
Все 19 решений ниже имеют статус **Accepted**.

## Индекс

| № | Решение | Статус | Дата | Суть в одну строку |
|---|---|---|---|---|
| [0001](0001-fastapi-as-core.md) | FastAPI как ядро | Accepted | 2026-12-17 | Один FastAPI-процесс обслуживает REST, webhook, WebSocket и HTML-портал |
| [0002](0002-sqlalchemy-2-async.md) | SQLAlchemy 2.0 async | Accepted | 2026-12-17 | Асинхронный ORM с `Mapped`/`mapped_column` и Alembic-миграциями |
| [0003](0003-arq-vs-celery.md) | ARQ вместо Celery | Accepted | 2026-12-17 | Асинхронная очередь на Redis без Celery-инфраструктуры |
| [0004](0004-redis-single-instance.md) | Один Redis: кэш + очередь + Pub/Sub | Accepted | 2026-12-17 | Очередь ARQ, канал `ws:events` и статусы `voice:{mid}` в одном Redis |
| [0005](0005-multitenancy-one-bot-per-user.md) | Мультитенантность: один бот на пользователя | Accepted | 2026-12-17 | `max_bots.user_id` UNIQUE, фильтрация всех запросов по `user_id` |
| [0006](0006-stt-provider-abstraction.md) | STTProvider с fallback | Accepted | 2026-12-17 | Интерфейс `STTProvider` и цепочка primary → secondary |
| [0007](0007-fernet-encryption.md) | Fernet для токенов | Accepted | 2026-12-17 | `bot_token` и `webhook_secret` хранятся в БД зашифрованными |
| [0008](0008-idempotency-voice-message-id.md) | Идемпотентность через `voice_message_id` | Accepted | 2026-12-17 | UNIQUE на `voice_messages.max_message_id` и `tasks.voice_message_id` |
| [0009](0009-websocket-auth-query-param.md) | WebSocket auth через `?token=` | Accepted | 2026-12-17 | JWT в query-параметре — осознанный trade-off для MVP |
| [0010](0010-postgresql-vs-sqlite.md) | PostgreSQL + asyncpg vs SQLite | Accepted | 2026-12-17 | PostgreSQL в проде и CI, SQLite in-memory в быстрых тестах |
| [0011](0011-jinja2-htmx-no-spa.md) | Jinja2 + ванильный JS вместо SPA | Accepted | 2026-12-21 | HTML-каркасы на Jinja2, интерактивный портал на ванильном JS/CSS без сборки |
| [0012](0012-structured-json-logging.md) | Structured JSON logging + `request_id` | Accepted | 2026-12-17 | JSON-логи с `request_id` из `ContextVar` через middleware |
| [0013](0013-503-on-arq-pool-none.md) | 503 при `arq_pool=None` | Accepted | 2026-12-17 | Webhook отвечает 503, а не теряет событие молча, если Redis недоступен |
| [0014](0014-gigachat-json-schema.md) | GigaChat JSON-schema `response_format` | Accepted | 2026-12-17 | Модель возвращает задачу по схеме, `temperature=0`, retry на невалидный JSON |
| [0015](0015-soft-delete-tasks.md) | Физическое удаление задач (пересмотр soft-delete) | Accepted | 2026-12-21 | `DELETE /tasks/{id}` удаляет задачу физически, WS-событие `task_deleted` |
| [0016](0016-extraction-templates.md) | Шаблоны извлечения (extraction templates) | Accepted | 2026-12-18 | Гибрид `Task` + JSON payload + `template_type` + реестр из 4 Pydantic-схем |
| [0017](0017-multi-media-input.md) | Мультимедийный вход — voice, text, image, document | Accepted | 2026-12-19 | `message_type` в `voice_messages`, `VisionProvider`, ветвление воркера по типу входа |
| [0018](0018-finance-extraction.md) | Шаблон извлечения «финансы» | Accepted | 2026-12-19 | `FinanceExtraction(items)` — доходы и расходы одной записью `Task`, таблица в портале |
| [0019](0019-document-parsing.md) | Парсинг документов (PDF, DOCX, TXT, CSV, XLSX) | Accepted | 2026-12-19 | `DocumentProvider` с fallback-маршрутизацией, PDF-OCR через vision, XLS осознанно не поддержан |

## Связанные документы

- [../index.md](../index.md) — навигация по документации
- [../architecture.md](../architecture.md) — архитектура и «Почему так»
- [../glossary.md](../glossary.md) — термины
