# Документация проекта «Голос → задача»

Это точка входа в документацию. Проект принимает голосовые сообщения в MAX-боте,
извлекает из них задачу через GigaChat и показывает её в веб-портале.
Каждый пользователь портала подключает собственного MAX-бота.

Краткая витрина проекта (что это, быстрый старт, переменные окружения,
ограничения) — в [корневом README.md](../README.md). Здесь — детали.

## Куда идти

### Я пользователь (мастер / менеджер)

| Документ | О чём |
|---|---|
| [user-guide.md](user-guide.md) | Регистрация, подключение MAX-бота, отправка голосовых, работа со списком задач |
| [faq.md](faq.md) | Частые вопросы пользователей и разработчиков |

### Я разработчик и хочу понять, как всё устроено

| Документ | О чём |
|---|---|
| [architecture.md](architecture.md) | Компоненты, диаграммы, ключевые решения |
| [glossary.md](glossary.md) | Термины: JWT, webhook, ARQ, STT, LLM и другие |
| [adr/README.md](adr/README.md) | 15 архитектурных решений (ADR) с контекстом и альтернативами |
| [guides/how-max-bot-works.md](guides/how-max-bot-works.md) | Webhook MAX, проверка секрета, формат update |
| [guides/how-gigachat-works.md](guides/how-gigachat-works.md) | OAuth GigaChat, JSON-schema, промпт |
| [guides/how-stt-works.md](guides/how-stt-works.md) | `STTProvider`, fallback-цепочка, `STTUnavailable` |
| [guides/how-arq-works.md](guides/how-arq-works.md) | ARQ-воркер, `process_voice`, retry |
| [guides/how-websocket-works.md](guides/how-websocket-works.md) | WebSocket, Redis Pub/Sub, `ConnectionManager` |
| [guides/how-idempotency-works.md](guides/how-idempotency-works.md) | Три уровня идемпотентности |
| [guides/how-multitenancy-works.md](guides/how-multitenancy-works.md) | «Один пользователь = один бот», изоляция данных |
| [guides/how-request-id-works.md](guides/how-request-id-works.md) | `request_id`, `ContextVar`, JSON-логи |

### Я хочу запустить или задеплоить

| Документ | О чём |
|---|---|
| [development/setup.md](development/setup.md) | Локальный запуск без Docker, `.env`, миграции, тесты |
| [development/testing.md](development/testing.md) | Фикстуры, моки, SQLite и PostgreSQL |
| [development/code-style.md](development/code-style.md) | Конвенции кода, слои модуля, ruff |
| [development/adding-feature.md](development/adding-feature.md) | Walkthrough: как добавить фичу |
| [operations/deployment.md](operations/deployment.md) | VPS, Traefik, TLS, DNS, Docker Compose |
| [operations/monitoring.md](operations/monitoring.md) | `/health`, JSON-логи, Redis-статусы, ARQ-логи |
| [operations/troubleshooting.md](operations/troubleshooting.md) | Типовые проблемы и решения |
| [operations/security.md](operations/security.md) | Секреты, Fernet, HTTPS, ротация ключей |
| [operations/backup.md](operations/backup.md) | Бэкап PostgreSQL, Redis, `acme.json` |
| [VPS_CHECKLIST.md](VPS_CHECKLIST.md) | Пошаговый чек-лист деплоя на VPS |

### Я интегрируюсь с API

| Документ | О чём |
|---|---|
| [api/README.md](api/README.md) | Обзор API, аутентификация, формат ошибок |
| [api/auth.md](api/auth.md) | `/auth/register`, `/auth/login`, `/auth/me` |
| [api/tasks.md](api/tasks.md) | `/tasks` CRUD |
| [api/settings.md](api/settings.md) | `/settings/max` GET/PUT |
| [api/webhooks.md](api/webhooks.md) | `/webhooks/max/{user_id}` |
| [api/websocket.md](api/websocket.md) | `/ws/tasks?token=<jwt>` |

### Я хочу контрибьютить

| Документ | О чём |
|---|---|
| [contributing.md](contributing.md) | Ветки, коммиты, PR, ADR, обновление docs |
| [development/code-style.md](development/code-style.md) | Стиль кода и структура модулей |
| [development/testing.md](development/testing.md) | Как писать тесты |

## Общая карта проекта

```mermaid
flowchart LR
    U["Пользователь MAX"] -->|голосовое| MAX["MAX Messenger"]
    MAX -->|"webhook POST /webhooks/max/{user_id}"| API["FastAPI<br/>main.py"]
    API -->|"INSERT voice_messages"| DB[("PostgreSQL")]
    API -->|"enqueue process_voice"| R["Redis<br/>очередь ARQ + Pub/Sub"]
    R --> W["ARQ worker<br/>worker.py"]
    W -->|"скачать аудио"| MAXAPI["MAX Bot API"]
    W --> S["STTProvider<br/>services/stt.py"]
    W --> L["GigaChat<br/>services/llm.py"]
    W -->|"INSERT tasks"| DB
    W -->|"ответ в MAX"| MAXAPI
    W -->|"PUBLISH ws:events"| R
    R -->|subscriber_loop| API
    API -->|"WebSocket /ws/tasks"| P["Портал<br/>Jinja2 + HTMX"]
    P -->|"REST /tasks, /settings"| API
```

Подробнее — в [architecture.md](architecture.md).

## Правила навигации

- Все ссылки в `/docs` относительные — работают на GitHub и локально.
- У каждого документа в конце есть раздел «Связанные документы».
- Если что-то в коде неясно — в документе стоит пометка
  `TODO: уточнить у автора`, а не догадка.

## Связанные документы

- [README.md](../README.md) — витрина проекта
- [architecture.md](architecture.md)
- [glossary.md](glossary.md)
