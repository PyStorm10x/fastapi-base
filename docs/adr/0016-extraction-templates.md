# ADR-0016: Гибридная модель Task + JSON payload + `template_type` + реестр шаблонов

- **Статус:** Accepted
- **Дата:** 2026-12-18
- **Связанные:** [ADR-0002](0002-sqlalchemy-2-async.md), [ADR-0008](0008-idempotency-voice-message-id.md), [ADR-0014](0014-gigachat-json-schema.md), [../guides/how-extraction-templates-work.md](../guides/how-extraction-templates-work.md)

## Контекст

Изначально продукт извлекал из голосового только задачу (`TaskExtraction`:
`title`, `description`, `due_at`, `assignee`). B2B-клиенты хотят разные
сценарии на одном и том же движке (STT → LLM → БД → портал):

- обычная задача — как сейчас;
- CRM-активность (`CrmActivityExtraction`): компания, контакт, `next_action`,
  `deal_value`, `sentiment`;
- полевой отчёт (`FieldReportExtraction`): расходы и инциденты;
- передача смены (`ShiftHandoverExtraction`): статус смены, проблемы
  оборудования, склад, безопасность.

Нужно хранить полный payload, извлечённый по выбранной схеме, и при этом
сохранить «один движок» и обратную совместимость. Полная свобода кастомных
схем от пользователя — ад для валидации и непредсказуемость для LLM.

## Решение

Гибридная модель `Task`:

- Базовые поля `Task` (`title`, `description`, `due_at`, `assignee`, `status`,
  `source`, ...) остаются для универсального отображения в списке портала.
- Добавлены два поля:
  - `template_type: String(64)`, NOT NULL, `default='task'` — имя шаблона, по
    которому извлечена запись;
  - `extracted_data: JSON`, nullable — полный payload как результат
    `extraction.model_dump(mode="json")` (заполняется для всех шаблонов,
    включая `task`).
- Реестр шаблонов — `services/extraction_templates.py`:
  - 4 Pydantic v2-модели с `ConfigDict(extra="forbid")`: `TaskExtraction`,
    `CrmActivityExtraction`, `FieldReportExtraction` (с вложенными
    `ExpenseItem`, `IncidentItem`), `ShiftHandoverExtraction`;
  - frozen dataclass `ExtractionTemplate(name, title_ru, model_class)` со
    свойством `json_schema` (`model_class.model_json_schema()`);
  - `TEMPLATES: dict[str, ExtractionTemplate]`, `get_template(name)` (KeyError
    с понятным текстом), `list_templates()`.
- LLM-клиент: `LLMClient.extract(transcript, template) -> BaseModel`; у
  `GigaChatClient` (v2 chat/completions)
  `model_options.response_format = {"type": "json_schema", "schema":
  template.json_schema, "strict": true}` (`$defs` передаются как есть),
  `model_options.temperature=0`, ошибки JSON/схемы/лишнего
  поля → `LLMInvalidResponse` (retryable).
- Маппинг payload в базовые поля `Task` —
  `services/extraction_mapping.py::map_to_task_fields(extraction, template_name)`.
- Выбор шаблона — поле `users.extraction_template` (String(64),
  `default='task'`), API `GET/PUT /settings/template` (Bearer JWT, изоляция по
  `user_id`, 422 на неизвестное имя).
- Воркер `worker.py::_process_voice` читает `user.extraction_template` →
  `get_template` → `llm.extract(transcript, template)` →
  `map_to_task_fields` → `Task(template_type=..., extracted_data=...)`.
- Миграция `a7c9d1e2f3b4_add_extraction_templates.py`: три колонки через
  `batch_alter_table`, `server_default='task'`, `sa.JSON()`, индекс
  `ix_tasks_user_id_template_type`.

## Последствия

### Положительные

- Один движок обслуживает все шаблоны: STT, retry, идемпотентность, WebSocket
  и портал не дублируются.
- Добавление нового шаблона — новый Pydantic-класс + запись в `TEMPLATES` +
  ветка маппинга + тесты; миграция БД не нужна.
- Обратная совместимость: шаблон `task` работает как раньше, существующие
  клиенты API получают лишь дополнительные поля в `TaskRead`.
- Схема ответа LLM гарантируется Pydantic-моделью (`model_json_schema()`).

### Отрицательные

- `extracted_data` (JSON) не индексируется — фильтровать по полям payload
  нельзя (для MVP ок).
- Шаблон выбирается глобально на пользователя, а не на конкретное голосовое.
- `extra="forbid"`: если LLM вернёт поле вне схемы, будет
  `LLMInvalidResponse` (retryable) — цена строгой валидации.
- Если конкретная версия GigaChat отклонит `$defs` в схеме вложенных моделей,
  потребуется разворачивать ссылки inline.

### Нейтральные

- Миграция использует `batch_alter_table` — единообразно и безопасно на
  SQLite и PostgreSQL.
- `sa.JSON()` вместо `JSONB` — кросс-диалектно; индексов по JSON нет.

## Рассмотренные альтернативы

### Альтернатива A: отдельные таблицы под каждый шаблон
- Плюсы: строгая типизация, индексы по каждому полю.
- Минусы: миграция на каждый новый шаблон, ломает «один движок», N+1 и
  разветвление кода.
- Почему отклонена: новый сценарий должен добавляться без миграций.

### Альтернатива B: EAV (`extracted_fields: task_id, key, value`)
- Плюсы: гибко, не нужна миграция под новые поля.
- Минусы: тяжёлые запросы, нет типов, портал всё равно рендерит key-value.
- Почему отклонена: JSON-колонка проще и быстрее для целого payload.

### Альтернатива C: кастомные схемы от пользователя (JSON Schema в `users`)
- Плюсы: максимальная гибкость.
- Минусы: ад для валидации, непредсказуемость LLM, невозможно гарантировать
  маппинг в базовые поля `Task`.
- Почему отклонена: для MVP только 4 предустановленных шаблона.

### Альтернатива D: хранить только базовые поля, payload не хранить
- Плюсы: проще схема БД.
- Минусы: теряются ключевые поля CRM/отчётов (`deal_value`, `sentiment`,
  `expenses`, `incidents`) — суть продукта для B2B.
- Почему отклонена: payload — продуктовая ценность шаблонов.

## Ссылки и связанные документы

- Код: [`services/extraction_templates.py`](../../services/extraction_templates.py),
  [`services/extraction_mapping.py`](../../services/extraction_mapping.py),
  [`services/llm.py`](../../services/llm.py),
  [`worker.py`](../../worker.py),
  [`settings_app/router.py`](../../settings_app/router.py),
  [`migrations/versions/a7c9d1e2f3b4_add_extraction_templates.py`](../../migrations/versions/a7c9d1e2f3b4_add_extraction_templates.py)
- Guide: [../guides/how-extraction-templates-work.md](../guides/how-extraction-templates-work.md)
- Связанные ADR: [ADR-0002](0002-sqlalchemy-2-async.md),
  [ADR-0008](0008-idempotency-voice-message-id.md),
  [ADR-0014](0014-gigachat-json-schema.md)
