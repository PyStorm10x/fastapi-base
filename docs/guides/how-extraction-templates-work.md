# Как работают шаблоны извлечения (extraction templates)

## TL;DR

Схема извлечения из голосового — сменная: пользователь выбирает шаблон
(`task`, `crm_activity`, `field_report`, `shift_handover`), воркер передаёт
его Pydantic-модель в `GigaChatClient.extract`, сохраняет полный payload в
`tasks.extracted_data` и имя шаблона в `tasks.template_type`. Базовые поля
`Task` (`title`, `description`, `due_at`, `assignee`) заполняются маппингом
`map_to_task_fields`, поэтому список портала остаётся универсальным.

## Проблема

Если бы каждый сценарий имел свою таблицу, каждый новый шаблон требовал бы
миграции и разветвления кода, а EAV (`key/value`) — тяжёлых запросов и
отсутствия типов. При этом B2B-клиентам нужны разные наборы полей (CRM:
`deal_value`, `sentiment`; полевой отчёт: расходы и инциденты; передача
смены: статус, оборудование, безопасность) на одном и том же движке
STT → LLM → БД → портал.

## Как устроено

### 1. Реестр шаблонов

`services/extraction_templates.py` содержит 6 Pydantic v2-моделей с
`ConfigDict(extra="forbid")` (шаблон `finance` добавлен в
[ADR-0018](../adr/0018-finance-extraction.md); см.
[how-media-and-finance-work.md](how-media-and-finance-work.md)):

- `TaskFinanceExtraction` (`title`, `description`, `due_at`, `assignee` —
  обязательные, но nullable; `items: list[FinanceItem]`, `raw_notes`) —
  объединённый шаблон «Задачи и финансы» (`task_finance`, по умолчанию):
  LLM сама решает, задача это, операция или всё сразу; одинаковые операции
  в `items` дедуплицируются `model_validator`;
- `TaskExtraction` (`title`, `description`, `due_at`, `assignee`);
- `CrmActivityExtraction` (`company_name`, `contact_person`, `next_action`,
  `next_action_date`, `deal_value`, `sentiment`, `raw_notes`);
- `FieldReportExtraction` (`report_type`, `expenses: list[ExpenseItem]`,
  `incidents: list[IncidentItem]`, `raw_notes`);
- `ShiftHandoverExtraction` (`shift_status`, `equipment_issues`,
  `inventory_notes`, `safety_incidents`, `next_shift_recommendations`);
- `FinanceExtraction` (`items: list[FinanceItem]`, `raw_notes`) — доходы и
  расходы, см. [ADR-0018](../adr/0018-finance-extraction.md).

Метаданные шаблона — frozen dataclass `ExtractionTemplate`:

```python
@dataclass(frozen=True)
class ExtractionTemplate:
    name: str
    title_ru: str
    model_class: type[BaseModel]

    @property
    def json_schema(self) -> dict[str, Any]:
        return self.model_class.model_json_schema()
```

Реестр `TEMPLATES: dict[str, ExtractionTemplate]` с ключами `task_finance`,
`task`, `crm_activity`, `field_report`, `shift_handover`, `finance`.
`get_template(name)` возвращает шаблон или бросает `KeyError` с перечислением
доступных; `list_templates()` — все 6 для совместимости.
`HIDDEN_TEMPLATE_NAMES = {"task", "finance"}` — они скрыты от пользователя
(`list_available_templates()` их отфильтровывает, `PUT /settings/template` с
ними → `422`), но остаются в реестре для старых задач и тестов. Воркер
переводит старые значения `task`/`finance` в `task_finance`.

Маппинг (`services/extraction_mapping.py::_map_task_finance`):
- есть `title` → задача (`template_type="task_finance"`, `finance_title` —
  для ответа в MAX);
- только `items` → финансовая запись (`template_type="finance"`);
- ничего не распознано → `title="Не удалось распознать задачу"`, `items=[]`;
- `TaskExtraction`/`FinanceExtraction` от тестовых/устаревших LLM-клиентов
  обрабатываются фолбэками.

### 2. Выбор шаблона пользователем

Поле `users.extraction_template` (`String(64)`, `default='task_finance'`,
`server_default='task_finance'`; миграция `c9f1a2b3d4e5` переводит старые
`task`/`finance` в `task_finance`). API:

- `GET /settings/template` → `{current, available: [{name, title_ru, json_schema}]}`
  (`available` — 4 пользовательских шаблона);
- `PUT /settings/template` `{"template": "crm_activity"}` → `200 {"ok": true}`,
  неизвестное или скрытое имя → `422`.

Оба эндпоинта — Bearer JWT, `user_id` берётся из токена
(`settings_app/router.py`, `settings_app/services.py`).

### 3. LLM-клиент

`LLMClient.extract(transcript, template) -> BaseModel`. В
`GigaChatClient.extract` схема берётся из шаблона:

```python
```python
schema = template.json_schema
body["model_options"]["response_format"] = {
    "type": "json_schema",
    "schema": schema,
    "strict": True,
}
```

Используется v2 endpoint (`GIGACHAT_CHAT_URL=https://api.giga.chat/v2/chat/completions`,
модель `GIGACHAT_MODEL=GigaChat-2-Max`): на v1 структурированный вывод
работает некорректно — вложенный `json_schema.schema` даёт 400, а плоский
`schema` игнорируется.
```

`$defs` для вложенных моделей (`ExpenseItem`, `IncidentItem`) передаются как
есть. Промпт требует «Верни JSON строго по схеме `<template.name>`. Не
добавляй поля вне схемы», передаёт текущее время для относительных дат и
ISO8601 для `datetime`. `temperature=0`. Результат валидируется
`template.model_class.model_validate(content)`; ошибки JSON/схемы/лишнего поля
→ `LLMInvalidResponse` (retryable).

### 4. Воркер

`worker.py::_process_voice`:

1. читает `user = session.get(User, voice.user_id)` и
   `template_name = user.extraction_template if user else "task_finance"`;
   старые `task`/`finance` заменяются на `task_finance`;
2. `template = get_template(template_name)` (неизвестное значение → статус
   `failed`, сообщение `MSG_RETRY`, задача не создаётся);
3. `extraction = await retry_async(lambda: llm.extract(transcript, template))`;
4. `fields = map_to_task_fields(extraction, template.name)`;
5. создаёт `Task(..., title/description/due_at/assignee=fields[...],
   template_type=fields.get("template_type", template.name),
   extracted_data=extraction.model_dump(mode="json"))`;
6. ответ в MAX — по шаблону: `task_finance` собирает части «Задача создана:
   ...» и `finance_title` через `; `; остальные — короткие формулировки
   («CRM-активность сохранена: ...», «Отчёт сохранён: ...», «Передача смены
   сохранена: ...»);
7. в Redis-событие `task_created` добавлено поле `template_type` (остальные
   поля не менялись).

```mermaid
flowchart LR
    U["users.extraction_template"] --> GT["get_template(name)"]
    GT --> LLM["llm.extract(transcript, template)<br/>json_schema = template.json_schema"]
    LLM --> EX["extraction (Pydantic)"]
    EX --> MAP["map_to_task_fields"]
    EX --> ED["Task.extracted_data (model_dump)"]
    MAP --> T["Task базовые поля"]
    GT --> TT["Task.template_type"]
```

### 5. Портал

`tasks_app/portal.py` строит mapping `name → title_ru` из `list_templates()` и
передаёт каждой задаче `template_title`. В `templates/tasks_items.html`:

- бейдж `<span class="badge">{{ task.template_title or task.template_type }}</span>`;
- при непустом `extracted_data` — сворачиваемый `<details>` с таблицей
  key-value; строки/числа выводятся как есть, вложенные значения — через
  `tojson(indent=2)`.

### 6. Идемпотентность

Не изменилась: `tasks.voice_message_id` UNIQUE и проверка
`get_by_voice_message_id` в начале `_process_voice` — см.
[ADR-0008](../adr/0008-idempotency-voice-message-id.md).

## Где в коде

| Файл | Что делает |
|---|---|
| `services/extraction_templates.py` | 6 Pydantic-моделей (`task_finance`, `task`, `crm_activity`, `field_report`, `shift_handover`, `finance`), `ExtractionTemplate`, `TEMPLATES`, `HIDDEN_TEMPLATE_NAMES`, `get_template`, `list_templates` |
| `services/extraction_mapping.py` | `map_to_task_fields(extraction, template_name)` — маппинг в `title/description/due_at/assignee` |
| `services/llm.py` | `LLMClient.extract`, `GigaChatClient.extract` (схема из шаблона), `StubLLMClient.extract`, `TaskExtraction` (реэкспорт) |
| `worker.py` | чтение `user.extraction_template`, `get_template`, `llm.extract`, `map_to_task_fields`, запись `template_type`/`extracted_data`, ответ в MAX, `template_type` в событии WS |
| `settings_app/router.py` | `GET/PUT /settings/template` |
| `settings_app/services.py` | `get_extraction_template`, `set_extraction_template`, `list_available_templates` |
| `tasks_app/portal.py` | `template_title` в контексте задач |
| `templates/tasks_items.html` | бейдж и `<details>` с payload |
| `migrations/versions/a7c9d1e2f3b4_add_extraction_templates.py` | три колонки, индекс `ix_tasks_user_id_template_type` |

## Частые ловушки

- **`extra="forbid"`** — лишнее поле от LLM даёт `ValidationError` →
  `LLMInvalidResponse` (retryable). Это намеренно: модель должна следовать
  схеме.
- **`$defs` в `json_schema`** — для вложенных моделей передаются как есть; если
  конкретная версия GigaChat начнёт отклонять `$defs`, нужно развернуть
  ссылки inline.
- **Два дефолта `'task'`** — `default` в модели (Python) нужен, чтобы
  регистрация (`create_user` не передаёт поле) и старые тесты работали без
  правок; `server_default` — для существующих строк при миграции.
- **Смена шаблона не переписывает старые задачи** — у них остаётся прежний
  `template_type` и `extracted_data`.
- **`batch_alter_table`** — используется для `ALTER TABLE ADD COLUMN` с
  NOT NULL + `server_default` на SQLite.

## Как отладить

```bash
# тесты шаблонов, маппинга и воркера
python -m pytest -c tests/pytest.ini tests -k extraction_templates -q

# распределение задач по шаблонам
psql "$DB_URL" -c "SELECT template_type, count(*) FROM tasks GROUP BY 1"

# текущий шаблон пользователя
curl http://localhost:8000/settings/template -H "Authorization: Bearer <jwt>"
```

Логи воркера: `stage=llm_start template=<name>`, `stage=llm_failed
error=LLMInvalidResponse`, `stage=template_failed error=KeyError`.

## Как расширить (добавить новый шаблон)

1. Добавить Pydantic-модель в `services/extraction_templates.py` с
   `model_config = ConfigDict(extra="forbid")`.
2. Добавить запись в `TEMPLATES` (`name`, `title_ru`, `model_class`).
3. Добавить ветку маппинга в `services/extraction_mapping.py`
   (`_MAPPERS[name] = _map_<name>`), при необходимости — ветку ответа в
   `worker.py::_build_reply` (иначе сработает fallback
   `Сохранено: <title_ru>`).
4. Написать тесты: `extract` (Stub и GigaChat с `MockTransport`),
   `process_voice`, портал.
5. Миграция БД не нужна — JSON-колонка и `template_type` уже есть.

## Связанные документы

- [ADR-0016](../adr/0016-extraction-templates.md) — решение и альтернативы
- [ADR-0002](../adr/0002-sqlalchemy-2-async.md) — SQLAlchemy 2.0 и Alembic
- [ADR-0008](../adr/0008-idempotency-voice-message-id.md) — идемпотентность
- [ADR-0014](../adr/0014-gigachat-json-schema.md) — GigaChat `json_schema`
- [../api/settings.md](../api/settings.md) — `GET/PUT /settings/template`
- [../api/tasks.md](../api/tasks.md) — `TaskRead` с `template_type` и `extracted_data`
- [../glossary.md](../glossary.md) — термины
