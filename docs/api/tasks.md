# Tasks API

## TL;DR

CRUD задач в `tasks_app`: список с фильтром по статусу и пагинацией,
создание, чтение, частичное обновление и «мягкое» удаление (перевод в
статус `cancelled`). Все эндпоинты требуют Bearer JWT и работают только с
задачами текущего пользователя (`user_id` из токена). Создание и изменение
задачи публикуют WebSocket-событие `task_created` / `task_updated`.

## Аутентификация

Bearer JWT (`Authorization: Bearer <access_token>`). Чужая задача
возвращает `404` — см. `tasks_app/dependencies.py::get_task_or_404` и
`tasks_app/repository.py::get_by_id` (условие `Task.user_id == user_id`).

## Модель ответа `TaskRead`

`tasks_app/schemas.py:24–37`:

```json
{
  "id": 42,
  "user_id": 1,
  "voice_message_id": null,
  "title": "Позвонить Ивану",
  "description": "Уточнить сроки поставки",
  "due_at": "2026-12-19T15:00:00Z",
  "assignee": "Иван",
  "status": "open",
  "source": "text",
  "created_at": "2026-12-18T10:00:00Z",
  "updated_at": "2026-12-18T10:00:00Z"
}
```

`status`: `open` | `done` | `cancelled`. `source`: `voice` | `text`.
`voice_message_id` заполнен только для задач из голосовых.

## Эндпоинты

### GET /tasks

**Аутентификация:** Bearer JWT
**Описание:** Список задач пользователя. Код: `tasks_app/router.py:21–39`.

**Query-параметры:**

| Параметр | Тип | По умолчанию | Описание |
|---|---|---|---|
| `status` | `open` / `done` / `cancelled` | — | Фильтр по статусу |
| `limit` | int | 50 | Размер страницы, зажимается в `1..200` |
| `offset` | int | 0 | Смещение, отрицательное → `0` |

Сортировка: `Task.id desc`. Без `status` возвращаются все статусы, включая
`cancelled`.

**Ответ 200** (`TaskList`):

```json
{
  "items": [ { "id": 42, "title": "Позвонить Ивану", "...": "..." } ],
  "total": 1
}
```

`total` — общее количество задач пользователя с учётом фильтра `status`.

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Нет/битый токен | `{"detail": "Could not validate credentials"}` |
| 422 | `status` не из перечисления, нечисловые `limit`/`offset` | `{"detail": [...]}` |

**Пример curl:**

```bash
curl "http://localhost:8000/tasks?status=open&limit=20&offset=0" \
  -H "Authorization: Bearer <access_token>"
```

Исходный код: `tasks_app/router.py`, `tasks_app/repository.py`, `tasks_app/schemas.py`

---

### POST /tasks

**Аутентификация:** Bearer JWT
**Описание:** Создать задачу вручную. Код: `tasks_app/router.py:42–54`.

**Тело запроса** (`TaskCreate`, `tasks_app/schemas.py:8–13`):

```json
{
  "title": "Позвонить Ивану",
  "description": "Уточнить сроки поставки",
  "due_at": "2026-12-19T15:00:00Z",
  "assignee": "Иван",
  "source": "text"
}
```

Ограничения: `title` — 1..500 символов (обязателен), `assignee` — до 255,
`description` — без ограничения длины, `source` — по умолчанию `text`.
Статус создаётся `open` (`tasks_app/repository.py:60–69`).

**Ответ 201** (`TaskRead`) — см. модель выше (`voice_message_id: null`).

После создания вызывается `ws_manager.publish_local(user_id, "task_created",
...)` — событие получают открытые WebSocket-соединения этого пользователя.

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Нет/битый токен | `{"detail": "Could not validate credentials"}` |
| 422 | Пустой/слишком длинный `title`, невалидная дата, неверный `source` | `{"detail": [...]}` |

**Пример curl:**

```bash
curl -X POST http://localhost:8000/tasks \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{"title": "Позвонить Ивану", "description": "Уточнить сроки поставки"}'
```

Исходный код: `tasks_app/router.py`, `tasks_app/services.py`, `tasks_app/repository.py`

---

### GET /tasks/{task_id}

**Аутентификация:** Bearer JWT
**Описание:** Получить задачу по id. Код: `tasks_app/router.py:57–63`.

**Ответ 200** (`TaskRead`).

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Нет/битый токен | `{"detail": "Could not validate credentials"}` |
| 404 | Задачи нет или она принадлежит другому пользователю | `{"detail": "Task not found"}` |
| 422 | `task_id` не число | `{"detail": [...]}` |

**Пример curl:**

```bash
curl http://localhost:8000/tasks/42 \
  -H "Authorization: Bearer <access_token>"
```

Исходный код: `tasks_app/router.py`, `tasks_app/dependencies.py`

---

### PATCH /tasks/{task_id}

**Аутентификация:** Bearer JWT
**Описание:** Частично обновить задачу. Код: `tasks_app/router.py:66–80`.

**Тело запроса** (`TaskUpdate`, `tasks_app/schemas.py:16–21`): любые из
полей `title`, `description`, `due_at`, `assignee`, `status`. Передаются
только изменяемые поля (`payload.model_dump(exclude_unset=True)` в
`tasks_app/services.py:22–28`); пустое тело — задача не меняется и
возвращается как есть.

```json
{
  "status": "done"
}
```

Ограничения: `title` — 1..500, `assignee` — до 255, `status` — `open` /
`done` / `cancelled`.

**Ответ 200** (`TaskRead`).

Публикует WS-событие `task_updated`.

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Нет/битый токен | `{"detail": "Could not validate credentials"}` |
| 404 | Задачи нет или она чужая | `{"detail": "Task not found"}` |
| 422 | Невалидные поля | `{"detail": [...]}` |

**Пример curl:**

```bash
curl -X PATCH http://localhost:8000/tasks/42 \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{"status": "done"}'
```

Исходный код: `tasks_app/router.py`, `tasks_app/services.py`, `tasks_app/repository.py`

---

### DELETE /tasks/{task_id}

**Аутентификация:** Bearer JWT
**Описание:** «Мягкое» удаление: задача переводится в статус `cancelled`,
физически не удаляется. Код: `tasks_app/router.py:83–96`,
`tasks_app/services.py:31–32`.

**Ответ 204** — тело отсутствует.

Публикует WS-событие `task_updated` с задачей в статусе `cancelled`.
Запись остаётся в БД, поэтому `tasks.voice_message_id` UNIQUE продолжает
защищать от повторного создания задачи из того же голосового — см.
[ADR-0015](../adr/0015-soft-delete-tasks.md).

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Нет/битый токен | `{"detail": "Could not validate credentials"}` |
| 404 | Задачи нет или она чужая | `{"detail": "Task not found"}` |
| 422 | `task_id` не число | `{"detail": [...]}` |

**Пример curl:**

```bash
curl -i -X DELETE http://localhost:8000/tasks/42 \
  -H "Authorization: Bearer <access_token>"
```

Исходный код: `tasks_app/router.py`, `tasks_app/services.py`

## Связанные документы

- [README.md](README.md) — обзор API
- [websocket.md](websocket.md) — события `task_created` / `task_updated`
- [../guides/how-idempotency-works.md](../guides/how-idempotency-works.md) — `voice_message_id` UNIQUE
- [../guides/how-multitenancy-works.md](../guides/how-multitenancy-works.md) — изоляция по `user_id`
- [../adr/0015-soft-delete-tasks.md](../adr/0015-soft-delete-tasks.md) — soft-delete
- [../development/adding-feature.md](../development/adding-feature.md) — пример добавления эндпоинта
