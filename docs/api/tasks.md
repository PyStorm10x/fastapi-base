# Tasks API

## TL;DR

CRUD задач в `tasks_app`: список с фильтром по статусу и пагинацией,
создание, чтение, частичное обновление, физическое удаление, «Дать пинка»
(`GET /tasks/stimul`) и «Дать совет» (`GET /tasks/advice`). Все эндпоинты
требуют Bearer JWT и работают только с
задачами текущего пользователя (`user_id` из токена). Создание, изменение и
удаление задачи публикуют WebSocket-события `task_created` / `task_updated` /
`task_deleted`.

## Аутентификация

Bearer JWT (`Authorization: Bearer <access_token>`). Чужая задача
возвращает `404` — см. `tasks_app/dependencies.py::get_task_or_404` и
`tasks_app/repository.py::get_by_id` (условие `Task.user_id == user_id`).

## Модель ответа `TaskRead`

`tasks_app/schemas.py`:

```json
{
  "id": 42,
  "user_id": 1,
  "voice_message_id": null,
  "title": "Позвонить Ивану",
  "description": "Уточнить сроки поставки",
  "due_at": "2026-12-19T15:00:00Z",
  "assignee": "Иван",
  "template_type": "task",
  "extracted_data": null,
  "status": "open",
  "source": "text",
  "created_at": "2026-12-18T10:00:00Z",
  "updated_at": "2026-12-18T10:00:00Z"
}
```

`status`: `open` | `done` (`cancelled` остаётся в enum для совместимости со
старыми записями, но в UI не используется). `source`: `voice` | `text`.
`voice_message_id` заполнен только для задач из голосовых.

`template_type` — имя шаблона извлечения: `task_finance` (по умолчанию —
задача, финансовая операция или всё сразу), `crm_activity`, `field_report`,
`shift_handover`. Значения `task` и `finance` остаются в старых задачах для
совместимости; для пользователя шаблоны «Задачи» и «Финансы» объединены в
`task_finance` (скрыты из выбора в настройках, старые значения миграция
переводит в `task_finance`).
`extracted_data` — полный payload, как вернула LLM (`model_dump(mode="json")`);
для задач из сообщений (голос, текст, изображение, документ) воркер заполняет
его для всех шаблонов; для задач, созданных вручную через `POST /tasks`, —
`null`. Для `crm_activity`/`field_report`/`shift_handover` формат payload
описан в [ADR-0016](../adr/0016-extraction-templates.md), для `task_finance` —
поля задачи (`title`, `description`, `due_at`, `assignee`) и список операций
`items` (см. ниже). Подробнее:
[guides/how-extraction-templates-work.md](../guides/how-extraction-templates-work.md),
[guides/how-media-and-finance-work.md](../guides/how-media-and-finance-work.md).

Пример ответа `GET /tasks/{id}` для голосового по шаблону `crm_activity`:

```json
{
  "id": 43,
  "user_id": 1,
  "voice_message_id": 7,
  "title": "Отправить коммерческое предложение",
  "description": "Обсудили условия поставки",
  "due_at": "2026-12-19T12:00:00Z",
  "assignee": "Иван Петров",
  "template_type": "crm_activity",
  "extracted_data": {
    "company_name": "ООО Ромашка",
    "contact_person": "Иван Петров",
    "next_action": "Отправить коммерческое предложение",
    "next_action_date": "2026-12-19T12:00:00Z",
    "deal_value": 150000.0,
    "sentiment": "positive",
    "raw_notes": "Обсудили условия поставки"
  },
  "status": "open",
  "source": "voice",
  "created_at": "2026-12-18T10:05:00Z",
  "updated_at": "2026-12-18T10:05:00Z"
}
```

Пример ответа `GET /tasks/{id}` для сообщения (текст/фото/документ) по
шаблону `finance`:

```json
{
  "id": 44,
  "user_id": 1,
  "voice_message_id": 8,
  "title": "Расход: 3500 RUB",
  "description": "Расход: 3500 RUB (Леруа, Материалы)",
  "due_at": null,
  "assignee": null,
  "template_type": "finance",
  "extracted_data": {
    "items": [
      {
        "entry_type": "expense",
        "amount": 3500.0,
        "currency": "RUB",
        "category": "Материалы",
        "description": null,
        "occurred_at": "2026-12-15T10:00:00",
        "vendor": "Леруа",
        "payment_method": "cash"
      }
    ],
    "raw_notes": null
  },
  "status": "open",
  "source": "voice",
  "created_at": "2026-12-19T10:05:00Z",
  "updated_at": "2026-12-19T10:05:00Z"
}
```

Для `task_finance` (и старых задач `finance`) `extracted_data` содержит
`items: list[FinanceItem]` (одна запись `Task` может содержать несколько
операций) и `raw_notes`; одинаковые операции в одном извлечении
дедуплицируются. Поля элемента: `entry_type` (`income` | `expense`), `amount`,
`currency` (`RUB`), `category`, `description`, `occurred_at`, `vendor`,
`payment_method` (`cash` | `card` | `transfer` | `unknown`). Повторно
отправленный тот же чек (совпадает `file_id` или `transcript`) не создаёт
дубль — воркер отвечает «Этот чек уже учтён — дубль не создаю.». Подробнее:
[ADR-0018](../adr/0018-finance-extraction.md),
[guides/how-media-and-finance-work.md](../guides/how-media-and-finance-work.md).

## Эндпоинты

### GET /tasks

**Аутентификация:** Bearer JWT
**Описание:** Список задач пользователя. Код: `tasks_app/router.py:21–39`.

**Query-параметры:**

| Параметр | Тип | По умолчанию | Описание |
|---|---|---|---|
| `status` | `open` / `done` | — | Фильтр по статусу (`cancelled` допустим только для старых записей) |
| `limit` | int | 50 | Размер страницы, зажимается в `1..200` |
| `offset` | int | 0 | Смещение, отрицательное → `0` |

Сортировка: `Task.id desc`. Без `status` возвращаются все существующие
задачи (удалённые физически отсутствуют).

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
`done` (в UI; `cancelled` остаётся в enum для совместимости).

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
**Описание:** Физическое удаление задачи (без архива). Код:
`tasks_app/router.py::delete_task`, `tasks_app/services.py::delete_task`,
`tasks_app/repository.py::delete`.

**Ответ 204** — тело отсутствует. Повторный `GET /tasks/{task_id}` → 404.

Публикует WS-событие `task_deleted` с `{"id": task_id}`. См.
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

---

### PATCH /tasks/{task_id}/finance/{item_index}

**Аутентификация:** Bearer JWT
**Описание:** Частично отредактировать одну финансовую операцию из
`extracted_data.items` (по индексу в списке). Код:
`tasks_app/router.py::update_finance_item`,
`tasks_app/services.py::update_finance_item`. Тело —
`FinanceItemUpdate`: любое подмножество полей `entry_type`
(`income`/`expense`), `amount` (≥ 0), `currency` (1..8), `category`,
`description`, `occurred_at`, `vendor`, `payment_method`
(`cash`/`card`/`transfer`/`unknown`). Непереданные поля сохраняют прежние
значения; `null` очищает необязательное поле. Обновлённая операция
валидируется `FinanceItem` (невалидные значения → `422`). Для старых задач
`template_type="finance"` `title`/`description` пересчитываются через
`map_to_task_fields`; у `task_finance` заголовок задачи не меняется.

**Ответ 200** — обновлённая `TaskRead`. Публикует WS-событие `task_updated`.

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Нет/битый токен | `{"detail": "Could not validate credentials"}` |
| 404 | Задачи нет, она чужая или индекса нет | `{"detail": "Task not found"}` / `{"detail": "Finance item not found"}` |
| 422 | Невалидные поля или `task_id`/`item_index` не число | `{"detail": [...]}` / `{"detail": "Invalid finance item"}` |

**Пример curl:**

```bash
curl -X PATCH http://localhost:8000/tasks/44/finance/0 \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{"amount": 4200.5, "category": "Инструменты", "vendor": "Петрович"}'
```

Исходный код: `tasks_app/router.py`, `tasks_app/services.py`

---

### DELETE /tasks/{task_id}/finance/{item_index}

**Аутентификация:** Bearer JWT
**Описание:** Удалить одну финансовую операцию из `extracted_data.items` (по
индексу в списке). Код: `tasks_app/router.py::delete_finance_item`,
`tasks_app/services.py::delete_finance_item`. Для задач с
`template_type="task_finance"` задача остаётся (даже с пустым `items`); для
старых задач `template_type="finance"` при удалении последней операции задача
удаляется целиком. `title`/`description` задачи `finance` пересчитываются
через `map_to_task_fields`.

**Ответ 200** — обновлённая `TaskRead`, либо `null`, если задача удалена
(последняя операция `finance`). Публикует WS-событие `task_updated` или
`task_deleted`.

**Ошибки:**

| Код | Когда | Тело |
|---|---|---|
| 401 | Нет/битый токен | `{"detail": "Could not validate credentials"}` |
| 404 | Задачи нет, она чужая или индекса нет | `{"detail": "Task not found"}` / `{"detail": "Finance item not found"}` |
| 422 | `task_id`/`item_index` не число | `{"detail": [...]}` |

**Пример curl:**

```bash
curl -X DELETE http://localhost:8000/tasks/44/finance/0 \
  -H "Authorization: Bearer <access_token>"
```

Исходный код: `tasks_app/router.py`, `tasks_app/services.py`

---

### GET /tasks/stimul

**Аутентификация:** Bearer JWT
**Описание:** «Дать пинка» — художественный разбор текущих задач и финансов
пользователя (просрочки, открытые/выполненные задачи, доходы, расходы,
баланс). Текст генерирует LLM (`LLMClient.generate`, GigaChat, temperature
0.95) по ролевому промпту «старый британский дворецкий отчитывает своего
принца»: 1–3 абзаца, задачи и финансы — во втором абзаце, без списков и
мата. Пользователь может изменить промпт и максимальную длину ответа в
настройках (`GET/PUT /settings/prompts`, поля `stimul_prompt`,
`stimul_max_chars`); ответ обрезается по границе слова с «…». При
ошибке/отсутствии LLM используется детерминированный fallback
`build_stimul_text` в том же стиле. Код: `services/motivation.py`
(`generate_stimul`, `collect_user_stats`, `build_stimul_text`). Тот же текст
приходит в MAX-боте по команде `/stimul` и кнопке «Дать пинка».

**Ответ 200:**

```json
{"text": "Ваше Высочество, позвольте отчитаться..."}
```

**Ошибки:** 401 — нет/битый токен.

Исходный код: `tasks_app/router.py`, `services/motivation.py`

---

### GET /tasks/advice

**Аутентификация:** Bearer JWT
**Описание:** «Дать совет» — беспристрастный разбор планов и финансов от
личного коуча-тренера (LLM, temperature 0.7). Оценивает задачи и финансы,
предлагает конкретные действия; если задач или операций нет — предлагает,
с каких задач/финансовых привычек начать. Промпт и лимит символов
(`advice_prompt`, `advice_max_chars`) редактируются в
`GET/PUT /settings/prompts`. Fallback — `build_advice_text`. Тот же текст
приходит в MAX-боте по команде `/advice` и кнопке «Дать совет». Код:
`services/motivation.py::generate_advice`.

**Ответ 200:**

```json
{"text": "Иван, начнём с честной картины..."}
```

**Ошибки:** 401 — нет/битый токен.

Исходный код: `tasks_app/router.py`, `services/motivation.py`

## Связанные документы

- [README.md](README.md) — обзор API
- [websocket.md](websocket.md) — события `task_created` / `task_updated` / `task_deleted`
- [../guides/how-idempotency-works.md](../guides/how-idempotency-works.md) — `voice_message_id` UNIQUE
- [../guides/how-multitenancy-works.md](../guides/how-multitenancy-works.md) — изоляция по `user_id`
- [../adr/0015-soft-delete-tasks.md](../adr/0015-soft-delete-tasks.md) — физическое удаление задач
- [../guides/how-extraction-templates-work.md](../guides/how-extraction-templates-work.md) — шаблоны извлечения и `extracted_data`
- [../guides/how-media-and-finance-work.md](../guides/how-media-and-finance-work.md) — медиа-вход и шаблон `finance`
- [../adr/0018-finance-extraction.md](../adr/0018-finance-extraction.md) — шаблон «финансы»
- [../development/adding-feature.md](../development/adding-feature.md) — пример добавления эндпоинта
