import pytest
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select

import services.llm as llm_module
from services.extraction_templates import (
    TEMPLATES,
    CrmActivityExtraction,
    ExtractionTemplate,
    FieldReportExtraction,
    FinanceExtraction,
    FinanceItem,
    ShiftHandoverExtraction,
    TaskExtraction,
    TaskFinanceExtraction,
    get_template,
    list_templates,
)
from services.llm import StubLLMClient

EXPECTED_TEMPLATES = {
    "task_finance",
    "task",
    "crm_activity",
    "field_report",
    "shift_handover",
    "finance",
}

MINIMAL_VALID_PAYLOADS = {
    "task_finance": {
        "title": None,
        "description": None,
        "due_at": None,
        "assignee": None,
    },
    "task": {"title": "Задача"},
    "crm_activity": {
        "company_name": "ООО Ромашка",
        "next_action": "Позвонить",
    },
    "field_report": {
        "report_type": ["other"],
        "expenses": [],
        "incidents": [],
    },
    "shift_handover": {"shift_status": "unknown"},
    "finance": {"items": [{"entry_type": "expense", "amount": 100}]},
}


def test_registry_contains_expected_templates():
    assert set(TEMPLATES) == EXPECTED_TEMPLATES
    assert len(TEMPLATES) == 6


def test_get_template_returns_expected_models():
    assert get_template("task_finance").model_class is TaskFinanceExtraction
    assert get_template("task_finance").title_ru == "Задачи и финансы"
    assert get_template("task").model_class is TaskExtraction
    assert get_template("crm_activity").model_class is CrmActivityExtraction
    assert get_template("field_report").model_class is FieldReportExtraction
    assert get_template("shift_handover").model_class is ShiftHandoverExtraction
    assert get_template("finance").model_class is FinanceExtraction
    assert get_template("finance").title_ru == "Финансы"


def test_get_template_unknown_raises_key_error():
    with pytest.raises(KeyError):
        get_template("does_not_exist")


def test_list_templates_returns_serializable_entries():
    entries = list_templates()
    assert {entry["name"] for entry in entries} == EXPECTED_TEMPLATES
    for entry in entries:
        assert entry["title_ru"]
        schema = entry["json_schema"]
        assert "properties" in schema
        assert "required" in schema


@pytest.mark.parametrize("name", sorted(EXPECTED_TEMPLATES))
def test_json_schema_is_valid(name: str):
    template = get_template(name)
    schema = template.json_schema
    assert isinstance(schema, dict)
    assert "properties" in schema
    assert "required" in schema
    assert isinstance(schema["required"], list)


@pytest.mark.parametrize("name", sorted(EXPECTED_TEMPLATES))
def test_extra_field_forbidden(name: str):
    template = get_template(name)
    payload = dict(MINIMAL_VALID_PAYLOADS[name])
    payload["unexpected_field"] = "should fail"
    with pytest.raises(ValidationError):
        template.model_class.model_validate(payload)


@pytest.mark.parametrize("name", sorted(EXPECTED_TEMPLATES))
def test_minimal_payload_valid(name: str):
    template = get_template(name)
    instance = template.model_class.model_validate(MINIMAL_VALID_PAYLOADS[name])
    assert isinstance(instance, template.model_class)


async def test_stub_llm_returns_model_instance_for_each_template():
    llm = StubLLMClient()
    for template in TEMPLATES.values():
        result = await llm.extract("транскрипт", template)
        assert isinstance(result, template.model_class)


async def test_stub_llm_records_calls():
    llm = StubLLMClient()
    template = TEMPLATES["task"]
    await llm.extract("первый", template)
    await llm.extract("второй", template)
    assert llm.calls == ["первый", "второй"]


def test_task_extraction_reexported_from_llm():
    assert llm_module.TaskExtraction is TaskExtraction


def test_extraction_template_is_dataclass_with_schema_property():
    template = TEMPLATES["task"]
    assert isinstance(template, ExtractionTemplate)
    assert template.json_schema == TaskExtraction.model_json_schema()


def test_nested_models_accept_valid_payload():
    report = FieldReportExtraction.model_validate(
        {
            "report_type": ["expense", "incident"],
            "expenses": [
                {
                    "amount": 100.5,
                    "currency": "RUB",
                    "payment_method": "cash",
                }
            ],
            "incidents": [{"description": "Инцидент", "priority": "high"}],
        }
    )
    assert report.expenses[0].amount == 100.5
    assert report.incidents[0].priority == "high"


def test_shift_handover_defaults_lists():
    extraction = ShiftHandoverExtraction.model_validate(
        {"shift_status": "completed_ok"}
    )
    assert extraction.equipment_issues == []
    assert extraction.safety_incidents == []


def test_extra_field_forbidden_in_nested_models():
    with pytest.raises(ValidationError):
        FieldReportExtraction.model_validate(
            {
                "report_type": ["expense"],
                "expenses": [{"amount": 1, "currency": "RUB", "extra": "x"}],
                "incidents": [],
            }
        )


def test_models_are_pydantic_base_models():
    for template in TEMPLATES.values():
        assert issubclass(template.model_class, BaseModel)


async def test_task_and_user_model_defaults(db_engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from tasks_app.models import Task
    from users_app.models import User

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        user = User(email="tpl@example.com", hashed_password="x")
        session.add(user)
        await session.flush()
        assert user.extraction_template == "task_finance"
        task = Task(user_id=user.id, title="Задача")
        session.add(task)
        await session.commit()
        await session.refresh(task)
        assert task.template_type == "task"
        assert task.extracted_data is None


def test_mapping_task():
    from services.extraction_mapping import map_to_task_fields

    extraction = TaskExtraction(title="Задача", description="d", assignee="Иван")
    fields = map_to_task_fields(extraction, "task")
    assert fields == {
        "title": "Задача",
        "description": "d",
        "due_at": None,
        "assignee": "Иван",
    }


def test_mapping_crm_activity_and_fallback_title():
    from services.extraction_mapping import map_to_task_fields

    extraction = CrmActivityExtraction(
        company_name="ООО Ромашка",
        contact_person="Петров",
        next_action="Позвонить",
        raw_notes="notes",
    )
    fields = map_to_task_fields(extraction, "crm_activity")
    assert fields["title"] == "Позвонить"
    assert fields["assignee"] == "Петров"
    assert fields["description"] == "notes"

    empty_action = CrmActivityExtraction(company_name="ООО Ромашка", next_action="   ")
    fallback = map_to_task_fields(empty_action, "crm_activity")
    assert fallback["title"] == "CRM: ООО Ромашка"


def test_mapping_field_report_summary():
    from services.extraction_mapping import map_to_task_fields

    extraction = FieldReportExtraction(
        report_type=["expense", "incident"],
        expenses=[
            {"amount": 2000.0, "currency": "RUB"},
            {"amount": 1500.0, "currency": "RUB"},
        ],
        incidents=[{"description": "x", "priority": "low"}],
    )
    fields = map_to_task_fields(extraction, "field_report")
    assert fields["title"] == "Отчёт: expense, incident"
    assert "Расходы: 2 на 3500 RUB" in fields["description"]
    assert "Инциденты: 1" in fields["description"]
    assert fields["due_at"] is None
    assert fields["assignee"] is None


def test_mapping_shift_handover_fallback_description():
    from services.extraction_mapping import map_to_task_fields

    extraction = ShiftHandoverExtraction(
        shift_status="failed",
        equipment_issues=["Насос"],
        safety_incidents=["Провод"],
    )
    fields = map_to_task_fields(extraction, "shift_handover")
    assert fields["title"] == "Смена: failed"
    assert fields["description"] == "Насос; Провод"

    empty = ShiftHandoverExtraction(shift_status="completed_ok")
    assert (
        map_to_task_fields(empty, "shift_handover")["description"]
        == "Смена без замечаний"
    )


def test_mapping_unknown_template_raises_value_error():
    from services.extraction_mapping import map_to_task_fields

    with pytest.raises(ValueError):
        map_to_task_fields(TaskExtraction(title="x"), "unknown")


def test_finance_minimal_payload_defaults_currency():
    extraction = FinanceExtraction.model_validate(
        {"items": [{"entry_type": "expense", "amount": 100}]}
    )
    assert len(extraction.items) == 1
    item = extraction.items[0]
    assert isinstance(item, FinanceItem)
    assert item.entry_type == "expense"
    assert item.amount == 100
    assert item.currency == "RUB"
    assert item.payment_method is None


def test_finance_schema_contains_items_and_raw_notes():
    schema = TEMPLATES["finance"].json_schema
    assert "properties" in schema
    assert "items" in schema["properties"]
    assert "raw_notes" in schema["properties"]
    assert schema["required"] == ["items"]


def test_finance_extra_field_forbidden_in_root_and_item():
    with pytest.raises(ValidationError):
        FinanceExtraction.model_validate({"items": [], "unexpected_field": "x"})
    with pytest.raises(ValidationError):
        FinanceExtraction.model_validate(
            {
                "items": [
                    {
                        "entry_type": "expense",
                        "amount": 1,
                        "unexpected_field": "x",
                    }
                ]
            }
        )


def test_finance_payment_method_literal_validation():
    extraction = FinanceExtraction.model_validate(
        {
            "items": [
                {
                    "entry_type": "income",
                    "amount": 50000,
                    "payment_method": "transfer",
                }
            ]
        }
    )
    assert extraction.items[0].payment_method == "transfer"
    with pytest.raises(ValidationError):
        FinanceItem.model_validate(
            {
                "entry_type": "income",
                "amount": 1,
                "payment_method": "crypto",
            }
        )


def test_mapping_finance_single_expense_and_income():
    from services.extraction_mapping import map_to_task_fields

    expense = FinanceExtraction(
        items=[
            FinanceItem(
                entry_type="expense",
                amount=3500.0,
                vendor="Леруа",
                category="Материалы",
            )
        ]
    )
    fields = map_to_task_fields(expense, "finance")
    assert fields["title"] == "Расход: 3500 RUB"
    assert "3500 RUB" in fields["description"]
    assert "Леруа" in fields["description"]
    assert "Материалы" in fields["description"]
    assert fields["due_at"] is None
    assert fields["assignee"] is None

    income = FinanceExtraction(
        items=[
            FinanceItem(
                entry_type="income",
                amount=50000.0,
                vendor="ООО Ромашка",
                payment_method="transfer",
            )
        ]
    )
    income_fields = map_to_task_fields(income, "finance")
    assert income_fields["title"] == "Доход: 50000 RUB"
    assert "ООО Ромашка" in income_fields["description"]
    assert income_fields["due_at"] is None
    assert income_fields["assignee"] is None


def test_mapping_finance_multiple_items_and_empty_fallback():
    from services.extraction_mapping import map_to_task_fields

    two = FinanceExtraction(
        items=[
            FinanceItem(entry_type="expense", amount=3500.0),
            FinanceItem(entry_type="income", amount=50000.0),
        ]
    )
    fields = map_to_task_fields(two, "finance")
    assert fields["title"] == "Финансы: 2 операции"
    assert "Расход: 3500 RUB" in fields["description"]
    assert "Доход: 50000 RUB" in fields["description"]

    five = FinanceExtraction(
        items=[FinanceItem(entry_type="expense", amount=float(i + 1)) for i in range(5)]
    )
    assert map_to_task_fields(five, "finance")["title"] == ("Финансы: 5 операций")

    empty = FinanceExtraction(items=[], raw_notes="пока нет операций")
    empty_fields = map_to_task_fields(empty, "finance")
    assert empty_fields["title"] == "Финансы: 0 операций"
    assert empty_fields["description"] == "пока нет операций"
    assert empty_fields["due_at"] is None
    assert empty_fields["assignee"] is None


async def test_stub_llm_returns_finance_extraction():
    llm = StubLLMClient()
    result = await llm.extract("транскрипт", TEMPLATES["finance"])
    assert isinstance(result, FinanceExtraction)
    assert len(result.items) >= 1
    assert all(isinstance(item, FinanceItem) for item in result.items)


def test_finance_extraction_dedupes_identical_items():
    extraction = FinanceExtraction.model_validate(
        {
            "items": [
                {
                    "entry_type": "expense",
                    "amount": 5000,
                    "currency": "RUB",
                    "category": "Перевод",
                    "vendor": "ВТБ",
                    "description": "Перевод на карту",
                    "payment_method": "transfer",
                    "occurred_at": "2026-12-01T10:00:00+00:00",
                },
                {
                    "entry_type": "expense",
                    "amount": 5000,
                    "currency": "RUB",
                    "category": "Перевод",
                    "vendor": "ВТБ",
                    "description": "Перевод на карту (дубль)",
                    "payment_method": "card",
                    "occurred_at": "2026-12-01T10:05:00+00:00",
                },
            ]
        }
    )
    assert len(extraction.items) == 1


def test_task_finance_extraction_dedupes_and_allows_both():
    extraction = TaskFinanceExtraction.model_validate(
        {
            "title": "Оплатить материалы",
            "description": None,
            "due_at": None,
            "assignee": None,
            "items": [
                {"entry_type": "expense", "amount": 3500},
                {"entry_type": "expense", "amount": 3500},
            ],
        }
    )
    assert extraction.title == "Оплатить материалы"
    assert len(extraction.items) == 1


def test_mapping_task_finance_task_and_finance():
    from services.extraction_mapping import map_to_task_fields

    both = TaskFinanceExtraction(
        title="Позвонить Ивану",
        description="Договориться о встрече",
        due_at=None,
        assignee=None,
        items=[FinanceItem(entry_type="expense", amount=3500.0)],
    )
    fields = map_to_task_fields(both, "task_finance")
    assert fields["title"] == "Позвонить Ивану"
    assert fields["description"] == "Договориться о встрече"
    assert fields["template_type"] == "task_finance"
    assert fields["finance_title"] == "Расход: 3500 RUB"

    finance_only = TaskFinanceExtraction(
        title=None,
        description=None,
        due_at=None,
        assignee=None,
        items=[FinanceItem(entry_type="income", amount=50000.0)],
    )
    finance_fields = map_to_task_fields(finance_only, "task_finance")
    assert finance_fields["title"] == "Доход: 50000 RUB"
    assert finance_fields["template_type"] == "finance"
    assert finance_fields["finance_title"] == "Доход: 50000 RUB"

    empty = TaskFinanceExtraction(
        title=None, description=None, due_at=None, assignee=None
    )
    empty_fields = map_to_task_fields(empty, "task_finance")
    assert empty_fields["title"] == "Не удалось распознать задачу"
    assert empty_fields["template_type"] == "task_finance"


async def _worker_ctx(db_engine, template_name: str):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from test_stt_llm import FakeMaxClient, FakeRedis

    from max_integration.models import VoiceMessage
    from services.crypto import encrypt
    from services.document import StubDocumentProvider
    from services.llm import StubLLMClient
    from services.stt import StubProvider
    from services.vision import StubProvider as VisionStubProvider
    from settings_app.models import MaxBot
    from users_app.models import User

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            User(
                id=1,
                email="tpl-worker@example.com",
                hashed_password="x",
                extraction_template=template_name,
            )
        )
        await session.flush()
        session.add_all(
            [
                MaxBot(
                    user_id=1,
                    bot_token_encrypted=encrypt("bot-token"),
                    webhook_secret_encrypted=encrypt("hook-secret"),
                    is_active=True,
                ),
                VoiceMessage(
                    id=1,
                    user_id=1,
                    max_message_id="msg-1",
                    file_id="tok-1",
                    chat_id="777",
                ),
            ]
        )
        await session.commit()
    ctx = {
        "session_factory": factory,
        "max_client": FakeMaxClient(),
        "stt_provider": StubProvider(),
        "vision_provider": VisionStubProvider(),
        "document_provider": StubDocumentProvider(),
        "llm_client": StubLLMClient(),
        "redis": FakeRedis(),
    }
    return factory, ctx


@pytest.mark.parametrize(
    ("template_name", "expected_template_type", "expected_title", "reply_part"),
    [
        (
            "task_finance",
            "task_finance",
            "Позвонить Ивану",
            "Задача создана",
        ),
        # Раздельные шаблоны объединены: старые значения в БД
        # обрабатываются как task_finance.
        ("task", "task_finance", "Позвонить Ивану", "Задача создана"),
        ("finance", "task_finance", "Позвонить Ивану", "Задача создана"),
        (
            "crm_activity",
            "crm_activity",
            "Отправить коммерческое предложение",
            "CRM-активность сохранена",
        ),
        (
            "field_report",
            "field_report",
            "Отчёт: expense, incident",
            "Отчёт сохранён",
        ),
        (
            "shift_handover",
            "shift_handover",
            "Смена: completed_with_issues",
            "Передача смены сохранена",
        ),
    ],
)
async def test_process_voice_by_template(
    db_engine,
    template_name,
    expected_template_type,
    expected_title,
    reply_part,
):
    import worker
    from tasks_app.models import Task

    factory, ctx = await _worker_ctx(db_engine, template_name)
    await worker.process_voice(ctx, 1)
    await worker.process_voice(ctx, 1)

    async with factory() as session:
        tasks = (await session.scalars(select(Task))).all()
        assert len(tasks) == 1
        task = tasks[0]
        assert task.template_type == expected_template_type
        assert task.title == expected_title
        assert isinstance(task.extracted_data, dict)
        assert task.extracted_data

    assert len(ctx["max_client"].sent) == 1
    assert reply_part in ctx["max_client"].sent[0][2]


async def test_process_voice_template_switch(db_engine):
    import worker
    from max_integration.models import VoiceMessage
    from tasks_app.models import Task
    from users_app.models import User

    factory, ctx = await _worker_ctx(db_engine, "task")
    await worker.process_voice(ctx, 1)

    async with factory() as session:
        user = await session.get(User, 1)
        user.extraction_template = "crm_activity"
        session.add(
            VoiceMessage(
                id=2,
                user_id=1,
                max_message_id="msg-2",
                file_id="tok-1",
                chat_id="777",
            )
        )
        await session.commit()

    await worker.process_voice(ctx, 2)

    async with factory() as session:
        tasks = (await session.scalars(select(Task).order_by(Task.id))).all()
        assert [t.template_type for t in tasks] == [
            "task_finance",
            "crm_activity",
        ]


async def test_process_voice_unknown_template_no_task(db_engine):
    import worker
    from tasks_app.models import Task

    factory, ctx = await _worker_ctx(db_engine, "unknown")
    await worker.process_voice(ctx, 1)

    async with factory() as session:
        count = await session.scalar(select(func.count()).select_from(Task))
        assert count == 0
    assert "failed" in ctx["redis"].data["voice:msg-1"]
    assert len(ctx["max_client"].sent) == 1


async def test_worker_skips_duplicate_receipt(db_engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from test_stt_llm import FakeMaxClient, FakeRedis

    import worker
    from max_integration.models import VoiceMessage
    from services.crypto import encrypt
    from services.document import StubDocumentProvider
    from services.llm import StubLLMClient
    from services.stt import StubProvider
    from services.vision import StubProvider as VisionStubProvider
    from settings_app.models import MaxBot
    from tasks_app.models import Task
    from users_app.models import User

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        session.add(User(id=1, email="dup@example.com", hashed_password="x"))
        await session.flush()
        session.add_all(
            [
                MaxBot(
                    user_id=1,
                    bot_token_encrypted=encrypt("bot-token"),
                    webhook_secret_encrypted=encrypt("hook-secret"),
                    is_active=True,
                ),
                VoiceMessage(
                    id=1,
                    user_id=1,
                    max_message_id="doc-1",
                    message_type="document",
                    file_id="same-file",
                    file_url="https://files/1",
                    original_filename="receipt.pdf",
                    chat_id="777",
                ),
                VoiceMessage(
                    id=2,
                    user_id=1,
                    max_message_id="doc-2",
                    message_type="document",
                    file_id="same-file",
                    file_url="https://files/1",
                    original_filename="receipt.pdf",
                    chat_id="777",
                ),
            ]
        )
        await session.commit()

    ctx = {
        "session_factory": factory,
        "max_client": FakeMaxClient(),
        "stt_provider": StubProvider(),
        "vision_provider": VisionStubProvider(),
        "document_provider": StubDocumentProvider(),
        "llm_client": StubLLMClient(),
        "redis": FakeRedis(),
    }
    await worker.process_voice(ctx, 1)
    await worker.process_voice(ctx, 2)

    async with factory() as session:
        tasks = (await session.scalars(select(Task))).all()
        assert len(tasks) == 1
    assert len(ctx["max_client"].sent) == 2
    assert "дубль" in ctx["max_client"].sent[1][2]


async def test_voice_message_defaults_message_type_and_allows_text(db_engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from max_integration.models import VoiceMessage
    from users_app.models import User

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        user = User(email="vm@example.com", hashed_password="x")
        session.add(user)
        await session.flush()
        voice = VoiceMessage(user_id=user.id, max_message_id="msg-defaults")
        text_message = VoiceMessage(
            user_id=user.id,
            max_message_id="msg-text",
            message_type="text",
            text_content="Купил цемент 3500 рублей",
        )
        document_message = VoiceMessage(
            user_id=user.id,
            max_message_id="msg-doc",
            message_type="document",
            file_id="tok-doc",
            original_filename="report.xlsx",
        )
        session.add_all([voice, text_message, document_message])
        await session.commit()
        await session.refresh(voice)
        await session.refresh(text_message)
        await session.refresh(document_message)
        assert voice.message_type == "voice"
        assert voice.text_content is None
        assert voice.original_filename is None
        assert text_message.file_id is None
        assert text_message.text_content == "Купил цемент 3500 рублей"
        assert document_message.original_filename == "report.xlsx"
        assert document_message.file_id == "tok-doc"


def test_task_read_has_template_defaults():
    from datetime import UTC, datetime

    from tasks_app.models import TaskSource, TaskStatus
    from tasks_app.schemas import TaskRead

    now = datetime.now(UTC)
    read = TaskRead.model_validate(
        {
            "id": 1,
            "user_id": 1,
            "title": "Задача",
            "description": None,
            "due_at": None,
            "assignee": None,
            "status": TaskStatus.open,
            "source": TaskSource.text,
            "created_at": now,
            "updated_at": now,
        }
    )
    assert read.template_type == "task"
    assert read.extracted_data is None
