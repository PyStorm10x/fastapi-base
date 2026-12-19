# ADR-0018: Шаблон извлечения «финансы» (доходы и расходы)

- **Статус:** Accepted
- **Дата:** 2026-12-19
- **Связанные:** [ADR-0016](0016-extraction-templates.md), [ADR-0017](0017-multi-media-input.md), [../guides/how-media-and-finance-work.md](../guides/how-media-and-finance-work.md)

## Контекст

B2B-клиенты хотят вести простой финансовый учёт по сообщениям в MAX:
«фото чека → расход», «наличные траты → операция», «поступление на счёт →
доход». Шаблон `field_report` ([ADR-0016](0016-extraction-templates.md))
покрывает только `expenses: list[ExpenseItem]`: в нём нет `income`, нет
признака `entry_type` (доход/расход) и нет семантики «финансовой операции» —
он про полевые отчёты (расходы + инциденты + склад + безопасность).

Нужен отдельный шаблон для финансового учёта, который:

- различает доходы и расходы;
- умеет несколько операций в одном сообщении/чеке;
- работает на том же движке, что и остальные шаблоны (без отдельного
  приложения и миграций).

## Решение

### Модели (`services/extraction_templates.py`)

```python
class FinanceItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_type: Literal["income", "expense"]
    amount: float
    currency: str = "RUB"
    category: str | None = None
    description: str | None = None
    occurred_at: datetime | None = None
    vendor: str | None = None
    payment_method: Literal[
        "cash", "card", "transfer", "unknown"
    ] | None = None


class FinanceExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[FinanceItem]
    raw_notes: str | None = None
```

- `extra="forbid"` на обеих моделях — как у остальных шаблонов.
- В реестр `TEMPLATES` добавлена запись
  `"finance": ExtractionTemplate(name="finance", title_ru="Финансы",
  model_class=FinanceExtraction)` — шаблонов стало 5.
- `StubLLMClient` возвращает детерминированный `FinanceExtraction`
  (`_stub_finance`: расход 3500 RUB «Материалы»/«Леруа»/`cash` + доход
  50000 RUB «ООО Ромашка»/`transfer`).

### Одна запись `Task` с `items`

Сообщение/чек с несколькими операциями создаёт **одну** запись `Task` с
`template_type="finance"` и `extracted_data={"items": [...], "raw_notes": ...}`,
а не отдельные `Task` на каждый доход/расход.

### Маппинг (`services/extraction_mapping.py::_map_finance`)

- одна операция → `title = "Доход: {amount:g} {currency}"` или
  `"Расход: {amount:g} {currency}"` (например, `Расход: 3500 RUB`);
- несколько → `title = "Финансы: N операций"` с плюрализацией
  (`_pluralize_operations`: 1 → «операция», 2–4 → «операции», 5+ →
  «операций», с исключениями 11–14);
- пусто → `title = "Финансы: 0 операций"`;
- `description` — summary по операциям: для одной — `Доход/Расход: сумма
  валюта (vendor, category)`, для нескольких — те же строки через `; `;
  для пустого — `raw_notes`;
- `due_at = None`, `assignee = None`.

### Ответ в MAX

В `worker.py::_build_reply` для `finance` возвращается `fields["title"]`
(«Расход: 3500 RUB», «Финансы: 2 операции») — без двойного префикса
«Сохранено: Финансы».

### Портал

В `templates/tasks_items.html` для `extracted_data` с непустым `items`
рендерится таблица в `<details>`:
`Тип | Сумма | Валюта | Категория | Контрагент | Дата`, где
`entry_type` → «Доход»/«Расход», дата — `occurred_at[:10]`, а остальные
ключи (`raw_notes`) выводятся key-value таблицей под ней. Для остальных
шаблонов (и для `items: []`) рендер key-value не изменился.

## Последствия

### Положительные

- Один шаблон покрывает доходы и расходы; выбирается в настройках
  (`PUT /settings/template {"template": "finance"}`), как любой другой.
- `items` — список, поэтому несколько операций из одного чека/сообщения
  сохраняются в одной задаче.
- Не нужны ни миграции БД, ни новое приложение: `extracted_data` (JSON) уже
  есть с [ADR-0016](0016-extraction-templates.md).
- Портал показывает финансы отдельной таблицей, а не сырым JSON.

### Отрицательные

- JSON payload не индексируется — агрегация/отчёты (суммы за период по
  категориям) — future work; отдельной таблицы `transactions` и
  `finance_app` осознанно нет.
- Одна запись = один `Task`: если в чеке 5 позиций, все они в `items`, а не
  5 отдельных задач — список портала не разбивает финансы построчно.
- `category` — строка, а не справочник: опечатки/разночтения категорий не
  нормализуются.
- `payment_method` ограничен `cash`/`card`/`transfer`/`unknown`; новые
  способы потребуют расширения `Literal` и переобучения/промпта.

### Нейтральные

- `raw_notes` хранится как есть (как в `field_report`/`crm_activity`).
- `occurred_at` — `datetime | None`; при отсутствии даты в сообщении LLM
  может вернуть `null`, таблица портала покажет пустую дату.

## Рассмотренные альтернативы

### Альтернатива A: отдельная таблица `transactions`
- Плюсы: агрегация SQL, индексы по полям, отчёты.
- Минусы: ломает «один движок» [ADR-0016](0016-extraction-templates.md),
  нужен отдельный `finance_app` с CRUD/порталом.
- Почему отклонена: future work; для MVP достаточно `Task` + JSON.

### Альтернатива B: одна запись = одна операция (два `Task` на доход и расход из одного сообщения)
- Плюсы: проще маппинг, каждая операция — отдельная строка списка.
- Минусы: разрывает «одно сообщение = одна сущность»; ломает
  идемпотентность (`tasks.voice_message_id` UNIQUE не позволяет две задачи
  на один `voice_message_id`).
- Почему отклонена: противоречит [ADR-0008](0008-idempotency-voice-message-id.md).

### Альтернатива C: расширить `field_report` (добавить `income` и `entry_type`)
- Плюсы: меньше шаблонов в реестре.
- Минусы: `field_report` — про полевые отчёты (расходы + инциденты + склад
  + безопасность); смешивать его с финансовым учётом плохо и для промпта,
  и для портала.
- Почему отклонена: разные продуктовые сценарии.

## Ссылки и связанные документы

- Код: [`services/extraction_templates.py`](../../services/extraction_templates.py)
  (`FinanceItem`, `FinanceExtraction`, `TEMPLATES["finance"]`),
  [`services/extraction_mapping.py`](../../services/extraction_mapping.py)
  (`_map_finance`, `_pluralize_operations`),
  [`services/llm.py`](../../services/llm.py) (`_stub_finance`),
  [`worker.py`](../../worker.py) (`_build_reply`),
  [`templates/tasks_items.html`](../../templates/tasks_items.html)
- Guide: [../guides/how-media-and-finance-work.md](../guides/how-media-and-finance-work.md)
- API: [../api/tasks.md](../api/tasks.md) — пример `extracted_data` для `finance`
- Связанные ADR: [ADR-0016](0016-extraction-templates.md),
  [ADR-0017](0017-multi-media-input.md),
  [ADR-0008](0008-idempotency-voice-message-id.md)
