# API: обзор

## TL;DR

Всё приложение отдаётся одним FastAPI-процессом (`main.py`): JSON REST API
(`/auth`, `/tasks`, `/kanban`, `/settings`), публичные webhook'и MAX
(`/webhooks/max` для общего бота и `/webhooks/max/{user_id}` для своего),
WebSocket (`/ws/tasks`), HTML-страницы портала (`/login`, `/register`,
`/portal/enter`, `/portal`) и статику (`/static`). REST и портал используют Bearer JWT,
webhook — заголовок `X-Max-Bot-Api-Secret`, WebSocket — JWT в
query-параметре. Базовый URL — домен, на который указывает `DOMAIN`
(локально — `http://localhost:8000`).

## Карта эндпоинтов

```mermaid
flowchart LR
    subgraph Public["Публичные"]
        H["GET /health"]
        REG["POST /auth/register"]
        LOGIN["POST /auth/login"]
        PLINK["POST /auth/portal-link"]
        WH_GLOBAL["POST /webhooks/max<br/>X-Max-Bot-Api-Secret"]
        WH["POST /webhooks/max/{user_id}<br/>X-Max-Bot-Api-Secret"]
        P_LOGIN["GET /login"]
        P_REG["GET /register"]
        P_ENTER["GET /portal/enter?token=..."]
        P_PORTAL["GET /portal<br/>GET /portal/tasks"]
    end
    subgraph JWT["Bearer JWT"]
        ME["GET /auth/me"]
        T_LIST["GET /tasks"]
        T_CREATE["POST /tasks"]
        T_GET["GET /tasks/{task_id}"]
        T_PATCH["PATCH /tasks/{task_id}"]
        T_DEL["DELETE /tasks/{task_id}"]
        KANBAN["/kanban*"]
        S_GET["GET /settings/max"]
        S_PUT["PUT /settings/max"]
        P_ITEMS["GET /portal/tasks/items"]
        WS["WS /ws/tasks?token=<jwt>"]
    end
```

HTML-страницы портала (`/login`, `/register`, `/portal`, `/portal/tasks`,
`/portal/tasks/items`) — не JSON API, но входят в это приложение и описаны
ниже. Отдельного файла для них нет: они относятся к
[ADR-0011](../adr/0011-jinja2-htmx-no-spa.md) и
[user-guide.md](../user-guide.md).

## Аутентификация

| Способ | Где используется | Как передаётся |
|---|---|---|
| Нет (public) | `GET /health`, `POST /auth/register`, `POST /auth/login`, `POST /auth/portal-link`, `GET /login`, `GET /register`, `GET /portal/enter`, `GET /portal`, `GET /portal/tasks`, `GET /static/*` | — |
| Bearer JWT | `/auth/me`, `/tasks*`, `/kanban*`, `/settings/*`, `GET /portal/tasks/items` | `Authorization: Bearer <access_token>` |
| Webhook secret | `POST /webhooks/max`, `POST /webhooks/max/{user_id}` | заголовок `X-Max-Bot-Api-Secret: <webhook_secret>` |
| Query JWT | `WS /ws/tasks` | `?token=<access_token>` |

JWT выпускается `POST /auth/login` (`auth.py::create_access_token`):
HS256, payload `{"sub": "<user_id>", "exp": ...}`, время жизни —
`JWT_EXPIRE_MINUTES` (по умолчанию 60 минут). Проверка —
`users_app/dependencies.py::get_current_user` через
`OAuth2PasswordBearer(tokenUrl="/auth/login")`; при ошибке — `401` с
заголовком `WWW-Authenticate: Bearer` и телом
`{"detail": "Could not validate credentials"}`.

## Формат ошибок

Стандартный формат FastAPI:

```json
{"detail": "Task not found"}
```

Для ошибок валидации Pydantic (`422`) `detail` — список объектов с полями
`loc`, `msg`, `type`:

```json
{"detail": [{"type": "string_too_short", "loc": ["body", "title"], "msg": "String should have at least 1 character", "input": ""}]}
```

Коды, встречающиеся в коде:

| Код | Когда |
|---|---|
| 400 | `PUT /settings/max` — MAX отклонил `bot_token` (`MaxAuthError`); webhook — невалидный JSON / нет `mid` / нет file id |
| 401 | Нет/битый/истёкший JWT; неверный email или пароль в `/auth/login` |
| 403 | Webhook: бот неактивен, нет секрета, неверный секрет |
| 404 | Задача не найдена или принадлежит другому пользователю; webhook: нет `max_bots` для `user_id` |
| 409 | `POST /auth/register` — email уже зарегистрирован |
| 422 | Невалидные поля тела/query/path |
| 502 | `PUT /settings/max` — прочая ошибка MAX API (`MaxAPIError`) |
| 503 | Webhook: `arq_pool is None` (Redis недоступен); `PUT /settings/max` — MAX API недоступен (`MaxAPIUnavailable`) |

## Пагинация

Только `GET /tasks`: query-параметры `limit` (по умолчанию 50, зажимается в
диапазон `1..200`) и `offset` (по умолчанию 0, отрицательный → 0). Ответ —
`{"items": [...], "total": <общее число с учётом фильтра status>}`.
Остальные списки в проекте отсутствуют.

## Соглашения

- Все JSON-тела — UTF-8; даты — ISO8601 с таймзоной (сериализация Pydantic).
- `POST /auth/login` принимает **form-data** (`application/x-www-form-urlencoded`),
  а не JSON, потому что использует `OAuth2PasswordRequestForm` с полем
  `username` (в него передаётся email).
- CORS не настроен: портал и API — один origin (`main.py:86–88`).
- Все `404` по чужим ресурсам возвращаются как «не найдено» — чужая задача
  неотличима от несуществующей (`tasks_app/dependencies.py::get_task_or_404`).

## HTML-страницы портала

| Метод и путь | Аутентификация | Что возвращает |
|---|---|---|
| `GET /login` | нет | `templates/login.html` (форма входа, JS шлёт `POST /auth/login` form-data, кладёт `access_token` в `localStorage`) |
| `GET /register` | нет | `templates/register.html` (форма регистрации, JS шлёт JSON `POST /auth/register`) |
| `GET /portal` | нет на сервере (проверка токена в JS: редирект на `/login`) | `templates/portal.html` — оболочка портала (вкладки `#overview`, `#tasks`, `#kanban`, `#finance`, `#settings`; данные грузятся из REST API) |
| `GET /portal/tasks` | нет на сервере | то же `portal.html` (старый адрес открывает вкладку «Задачи») |
| `GET /portal/tasks/items` | Bearer JWT | HTML-фрагмент списка задач текущего пользователя (`templates/tasks_items.html`), оставлен для совместимости и тестов |
| `GET /static/*` | нет | CSS/JS портала: `static/css/app.css`, `static/js/portal.js`, `static/js/auth.js` |

Код: `tasks_app/portal.py`, `templates/*`, `static/*`.

## Документы API

| Документ | Модуль |
|---|---|
| [auth.md](auth.md) | `/auth/register`, `/auth/login`, `/auth/me` |
| [tasks.md](tasks.md) | `/tasks` CRUD, `PATCH/DELETE /tasks/{id}/finance/{index}`, `/tasks/stimul`, `/tasks/advice` |
| [kanban.md](kanban.md) | `/kanban` — доска, колонки и карточки |
| [settings.md](settings.md) | `/settings/max`, `/settings/template`, `/settings/prompts` GET/PUT |
| [webhooks.md](webhooks.md) | `/webhooks/max/{user_id}` |
| [websocket.md](websocket.md) | `/ws/tasks?token=<jwt>` |

## Связанные документы

- [../index.md](../index.md) — навигация
- [../architecture.md](../architecture.md) — как устроено
- [../adr/README.md](../adr/README.md) — архитектурные решения
- [../glossary.md](../glossary.md) — термины
