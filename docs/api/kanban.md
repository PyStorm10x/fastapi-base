# Kanban API

## TL;DR

Вкладка «Канбан» — дополнительный инструмент планирования, не связанный с
задачами (`tasks`): у пользователя одна доска с четырьмя фиксированными
колонками (`backlog`, `in_progress`, `review`, `done`) и произвольными
карточками. Колонки можно переименовать (`PUT /kanban/columns`), карточки —
создавать, редактировать, перемещать и удалять. Все эндпоинты требуют Bearer
JWT и фильтруют данные по `user_id`; изменения транслируются в портал
WebSocket-событием `kanban_updated`.

## Модель

| Поле | Где | Описание |
|---|---|---|
| `KANBAN_COLUMN_KEYS` | `kanban_app/models.py` | `("backlog", "in_progress", "review", "done")` — неизменяемые ключи 4 колонок |
| `users.kanban_columns` | `users_app/models.py` | `JSON`, nullable — пользовательские названия колонок; `NULL` → названия по умолчанию |
| `kanban_cards` | `kanban_app/models.py` | `id`, `user_id` (FK `users.id`), `title` (1..500), `description` (≤ 5000), `column` (32), `position` (≥ 0), `created_at`, `updated_at` |

Названия по умолчанию: «Бэклог», «В работе», «На проверке», «Готово».
Карточки не создают `Task` и не влияют на вкладки «Задачи» и «Финансы».
При удалении аккаунта карточки удаляются каскадно
(`max_integration/accounts.py::delete_account`).

## Эндпоинты

### GET /kanban

**Аутентификация:** Bearer JWT
**Описание:** Доска пользователя: колонки (в порядке `KANBAN_COLUMN_KEYS`) и
все карточки, отсортированные по `column`, `position`, `id`. Код:
`kanban_app/router.py::read_board`.

**Ответ 200** (`KanbanBoardRead`):

```json
{
  "columns": [
    {"key": "backlog", "title": "Бэклог"},
    {"key": "in_progress", "title": "В работе"},
    {"key": "review", "title": "На проверке"},
    {"key": "done", "title": "Готово"}
  ],
  "cards": [
    {
      "id": 1,
      "title": "Разобрать входящие",
      "description": null,
      "column": "backlog",
      "position": 0,
      "created_at": "2026-12-22T10:00:00Z",
      "updated_at": "2026-12-22T10:00:00Z"
    }
  ]
}
```

**Ошибки:** 401 — нет/битый токен.

---

### PUT /kanban/columns

**Аутентификация:** Bearer JWT
**Описание:** Переименовать колонки. Тело `KanbanColumnsUpdate` — все четыре
ключа (`backlog`, `in_progress`, `review`, `done`), названия 1..60 символов
(пробелы обрезаются; пустые → `422`). Сохраняется в `users.kanban_columns`.
Код: `kanban_app/router.py::update_columns`,
`kanban_app/services.py::update_columns`.

**Ответ 200** — `{"columns": [...]}` (актуальные названия). Публикует WS
`kanban_updated` с доской.

---

### POST /kanban/cards

**Аутентификация:** Bearer JWT
**Описание:** Создать карточку. Тело `KanbanCardCreate`: `title` (1..500,
обязательно), `description` (≤ 5000, необязательно), `column` (по умолчанию
`backlog`; неизвестный ключ → `422`). Карточка встаёт в конец колонки
(`position = число карточек в колонке`). Код:
`kanban_app/router.py::create_card`, `kanban_app/services.py::create_card`.

**Ответ 201** — `KanbanCardRead`. Публикует WS `kanban_updated`.

---

### PATCH /kanban/cards/{card_id}

**Аутентификация:** Bearer JWT
**Описание:** Частично обновить карточку. Тело `KanbanCardUpdate`: `title`,
`description`, `column`, `position` (≥ 0) — любое подмножество. `title: null`
или `column: null` → `422`. При смене `column` или `position` выполняется
переиндексация: карточка вставляется в целевую колонку на позицию `position`
(если не задана — в конец), позиции остальных карточек целевой и исходной
колонок пересчитываются `0..N-1`. Редактирование только текста позицию не
меняет. Код: `kanban_app/router.py::update_card`,
`kanban_app/services.py::update_card`.

**Ответ 200** — `KanbanCardRead`. Публикует WS `kanban_updated`.

**Ошибки:** 401; 404 — карточки нет или она чужая
(`{"detail": "Kanban card not found"}`); 422 — невалидные поля/колонка.

---

### DELETE /kanban/cards/{card_id}

**Аутентификация:** Bearer JWT
**Описание:** Удалить карточку физически; оставшиеся карточки колонки
переиндексируются. Код: `kanban_app/router.py::delete_card`,
`kanban_app/services.py::delete_card`.

**Ответ 204** — без тела. Публикует WS `kanban_updated`.

**Ошибки:** 401; 404 — карточки нет или она чужая.

## WebSocket

Все изменения доски публикуют событие `kanban_updated` с данными
`KanbanBoardRead` (см. [websocket.md](websocket.md)). Портал обновляет
состояние `state.kanban` без перезагрузки страницы.

## Связанные документы

- [README.md](README.md) — обзор API
- [websocket.md](websocket.md) — события портала
- [../user-guide.md](../user-guide.md) — вкладка «Канбан» в портале
- [../architecture.md](../architecture.md) — модуль `kanban_app`
