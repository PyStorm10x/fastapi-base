# ADR-0001: FastAPI как ядро приложения

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0002](0002-sqlalchemy-2-async.md), [ADR-0009](0009-websocket-auth-query-param.md), [ADR-0011](0011-jinja2-htmx-no-spa.md), [../architecture.md](../architecture.md)

## Контекст

Проект «Голос → задача» должен одновременно:
- принимать webhook от MAX (JSON, HTTP POST);
- отдавать REST API для портала (`/auth`, `/tasks`, `/settings`);
- держать WebSocket `/ws/tasks`;
- рендерить HTML-страницы портала;
- запускаться в одном контейнере за Traefik и иметь общий `lifespan`
  для ресурсов (ARQ-пул, `httpx.AsyncClient`, Redis-подписчик).

Команда — один разработчик, сроки 4–6 недель, уже знакомый стек Python + FastAPI.

## Решение

Один экземпляр `FastAPI` в `main.py` объединяет все HTTP- и WebSocket-роутеры
и HTML-портал:

- `app = FastAPI(title="Голос → задача", lifespan=lifespan)` (`main.py:72`);
- роутеры подключаются через `app.include_router(...)` (`main.py:90–95`):
  `users_router`, `settings_router`, `webhook_router`, `tasks_router`,
  `ws_router`, `portal_router`;
- общие ресурсы создаются в `lifespan` (`main.py:34–69`) и кладутся в
  `app.state` (`arq_pool`, `http_client`, `redis`, `ws_subscriber_task`);
- зависимости FastAPI (`Depends`) используются для сессии БД
  (`get_async_session`), текущего пользователя (`get_current_user`),
  `MaxClient` (`get_max_client`) и проверки секрета webhook
  (`verify_max_secret`) — это позволяет подменять их в тестах через
  `dependency_overrides`.

## Последствия

### Положительные

- Один процесс, один порт, один `lifespan` — проще деплой и локальный запуск.
- Встроенная валидация Pydantic v2 и автодокументация OpenAPI из коробки.
- `Depends` + `dependency_overrides` дают чистую подмену внешних сервисов в
  тестах без патчинга модулей (`tests/conftest.py:85`).
- Нативная поддержка WebSocket (`tasks_app/websocket.py`) без отдельного
  сервера.

### Отрицательные

- Все запросы (включая HTML-портал и WebSocket) идут через один процесс
  uvicorn; горизонтальное масштабирование потребует внешнего состояния
  (Redis Pub/Sub уже есть, но `ConnectionManager` — in-memory).
- Смешение API и HTML-портала в одном приложении усложняет разделение прав
  и кэширование.

### Нейтральные

- Аутентификация API — `OAuth2PasswordBearer(tokenUrl="/auth/login")`
  (`users_app/dependencies.py:12`), поэтому `/auth/login` принимает
  form-data (`OAuth2PasswordRequestForm`).

## Рассмотренные альтернативы

### Альтернатива A: Flask + отдельный ASGI-сервер для WebSocket
- Плюсы: привычный синхронный код.
- Минусы: нет нативного async, WebSocket требует отдельной инфраструктуры,
  две точки входа.
- Почему отклонена: проект целиком async (SQLAlchemy async, httpx, ARQ).

### Альтернатива B: Django + Django REST Framework + Channels
- Плюсы: админка, ORM, зрелая экосистема.
- Минусы: тяжёлый стек, Channels требует отдельного слоя (ASGI + Redis),
  async ORM в Django ограничен.
- Почему отклонена: оверинжиниринг для одного разработчика и 6 эндпоинтов.

### Альтернатива C: FastAPI для API + отдельный SPA-фронтенд
- Плюсы: независимый фронтенд.
- Минусы: отдельный репозиторий/сборка, CORS, ещё одна инфраструктура.
- Почему отклонена: см. [ADR-0011](0011-jinja2-htmx-no-spa.md).

## Ссылки и связанные документы

- Код: [`main.py`](../../main.py), [`users_app/dependencies.py`](../../users_app/dependencies.py), [`tasks_app/websocket.py`](../../tasks_app/websocket.py)
- Документация: FastAPI — [Lifespan Events](https://fastapi.tiangolo.com/advanced/events/), [Dependencies with yield](https://fastapi.tiangolo.com/tutorial/dependencies/dependencies-with-yield/), [Testing dependencies](https://fastapi.tiangolo.com/advanced/testing-dependencies/)
- Связанные ADR: [ADR-0002](0002-sqlalchemy-2-async.md), [ADR-0009](0009-websocket-auth-query-param.md), [ADR-0011](0011-jinja2-htmx-no-spa.md)
