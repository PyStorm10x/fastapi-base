# ADR-0011: Jinja2 + HTMX вместо SPA

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0001](0001-fastapi-as-core.md), [../api/tasks.md](../api/tasks.md), [../user-guide.md](../user-guide.md)

## Контекст

Пользователю (мастеру/менеджеру) нужен портал: регистрация, вход, список
задач, добавление текстовой задачи, обновление списка при появлении задачи
из голосового. Отдельный фронтенд (React/Vue + сборка + CORS + деплой)
для MVP с одним разработчиком — лишняя сложность. Нужен минимальный UI,
работающий на том же origin, что и API.

## Решение

Серверный HTML через **Jinja2** + **HTMX** для частичных обновлений:

- шаблоны в `templates/`: `base.html` (общий каркас + подключение HTMX
  `https://unpkg.com/htmx.org@1.9.12`), `login.html`, `register.html`,
  `tasks.html`, `tasks_items.html`;
- роутер портала `tasks_app/portal.py`:
  - `GET /login` → `login.html` (`строки 20–22`);
  - `GET /register` → `register.html` (`строки 25–27`);
  - `GET /portal/tasks` → `tasks.html` (`строки 30–32`);
  - `GET /portal/tasks/items` → фрагмент списка задач, требует
    `get_current_user` (`строки 35–46`);
- `tasks.html` подгружает список через HTMX:
  `hx-get="/portal/tasks/items" hx-trigger="load, task-changed from:body, every 5s"`
  (`templates/tasks.html:12–16`) — периодический опрос компенсирует
  негарантированную доставку WebSocket-событий;
- создание задачи из формы — `fetch("/tasks", {method: "POST", ...})` с JWT
  из `localStorage` (`templates/tasks.html:27–46`), затем событие
  `task-changed` перезагружает список;
- заголовок `Authorization` добавляется ко всем HTMX-запросам через
  `htmx:configRequest` (`templates/tasks.html:23–25`).

CORS не настраивается: портал и API — один origin (`main.py:86–88`).

## Последствия

### Положительные

- Нет отдельной сборки фронтенда, npm-зависимостей и второго деплоя.
- Страницы рендерятся на сервере — проще отладка.
- HTMX-таймер `every 5s` даёт самовосстановление после потери
  WS-события (Pub/Sub без гарантии, см. [ADR-0004](0004-redis-single-instance.md)).
- Один origin — не нужен CORS.

### Отрицательные

- UI минимальный, без дизайна и богатого UX (README, «Известные проблемы»).
- Авторизация в браузере держится на `localStorage` + JS-редиректе на
  `/login` (`templates/tasks.html:20–21`), а не на серверной сессии/cookie.
- `/portal/tasks` отдаёт HTML без проверки авторизации на сервере —
  проверка происходит в `tasks_items` и в JS; страница без данных может
  открыться, но список не загрузится.
- Опрос раз в 5 секунд создаёт постоянную фоновую нагрузку.

### Нейтральные

- Эндпоинты `/portal/*` не входят в JSON API, но описаны в
  [../api/README.md](../api/README.md).

## Рассмотренные альтернативы

### Альтернатива A: SPA на React/Vue
- Плюсы: богатый UX, разделение фронта и бэка.
- Минусы: отдельная сборка и деплой, CORS, дублирование моделей, время
  на изучение/поддержку.
- Почему отклонена: несоразмерно задаче MVP.

### Альтернатива B: Серверный рендер без HTMX (полная перезагрузка страниц)
- Плюсы: ещё проще.
- Минусы: нет частичного обновления списка, хуже UX при появлении задач
  из голосовых.
- Почему отклонена: HTMX даёт минимум JS за одну строку.

### Альтернатива C: Только WebSocket + JS-рендер списка
- Плюсы: нет HTMX.
- Минусы: при пропущенном событии список не обновится; больше JS.
- Почему отклонена: нужен fallback-опрос, HTMX его уже даёт.

## Ссылки и связанные документы

- Код: [`tasks_app/portal.py`](../../tasks_app/portal.py), [`templates/base.html`](../../templates/base.html), [`templates/tasks.html`](../../templates/tasks.html), [`templates/tasks_items.html`](../../templates/tasks_items.html), [`main.py`](../../main.py)
- Документация: FastAPI — [Templates](https://fastapi.tiangolo.com/advanced/templates/); Jinja2 — [Template Designer Documentation](https://jinja.palletsprojects.com/en/3.1.x/templates/); HTMX — [Attributes: hx-get](https://htmx.org/attributes/hx-get/), [hx-trigger](https://htmx.org/attributes/hx-trigger/)
- Связанные ADR: [ADR-0001](0001-fastapi-as-core.md), [ADR-0004](0004-redis-single-instance.md)
