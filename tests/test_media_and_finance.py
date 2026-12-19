"""Тесты портала: рендер finance items в /portal/tasks/items."""

from sqlalchemy.ext.asyncio import async_sessionmaker

from tasks_app.models import Task


async def _auth_headers(client, email: str) -> dict[str, str]:
    await client.post(
        "/auth/register", json={"email": email, "password": "secret123"}
    )
    login = await client.post(
        "/auth/login", data={"username": email, "password": "secret123"}
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


_FINANCE_ITEMS = [
    {
        "entry_type": "expense",
        "amount": 3500,
        "currency": "RUB",
        "category": "Материалы",
        "vendor": "Леруа",
        "occurred_at": "2026-12-15T10:00:00",
    },
    {
        "entry_type": "income",
        "amount": 50000,
        "currency": "RUB",
        "category": "Оплата",
        "vendor": "ООО Ромашка",
        "occurred_at": "2026-12-14T15:00:00",
    },
]


async def _add_task(db_engine, **kwargs) -> None:
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Task(user_id=1, source="voice", **kwargs))
        await session.commit()


async def test_portal_finance_items_table(client, db_engine):
    headers = await _auth_headers(client, "finance-portal@example.com")
    await _add_task(
        db_engine,
        title="Финансы: 2 операции",
        template_type="finance",
        extracted_data={"items": _FINANCE_ITEMS},
    )

    response = await client.get("/portal/tasks/items", headers=headers)
    assert response.status_code == 200
    html = response.text
    assert "Финансы" in html
    assert "Расход" in html
    assert "Доход" in html
    assert "3500" in html
    assert "50000" in html
    assert "RUB" in html
    assert "Леруа" in html
    assert "ООО Ромашка" in html
    assert "Материалы" in html
    assert "Оплата" in html
    assert "2026-12-15" in html
    assert "2026-12-14" in html
    assert "Тип" in html
    assert "Сумма" in html
    assert "Контрагент" in html


async def test_portal_finance_with_raw_notes(client, db_engine):
    headers = await _auth_headers(client, "finance-notes@example.com")
    await _add_task(
        db_engine,
        title="Расход: 3500 RUB",
        template_type="finance",
        extracted_data={
            "items": _FINANCE_ITEMS[:1],
            "raw_notes": "Купил цемент 3500 рублей",
        },
    )

    response = await client.get("/portal/tasks/items", headers=headers)
    assert response.status_code == 200
    html = response.text
    assert "3500" in html
    assert "Леруа" in html
    assert "raw_notes" in html
    assert "Купил цемент 3500 рублей" in html


async def test_portal_task_regression(client, db_engine):
    headers = await _auth_headers(client, "task-portal@example.com")
    await _add_task(
        db_engine,
        title="Позвонить Ивану",
        template_type="task",
        extracted_data={
            "title": "Позвонить Ивану",
            "description": None,
            "due_at": None,
            "assignee": "Иван",
        },
    )
    await _add_task(
        db_engine,
        title="Задача без данных",
        template_type="task",
        extracted_data=None,
    )

    response = await client.get("/portal/tasks/items", headers=headers)
    assert response.status_code == 200
    html = response.text
    assert "Задача" in html
    assert "Дополнительные поля" in html
    assert "assignee" in html
    assert "Иван" in html
    assert "Задача без данных" in html
    # Таблица finance items не рендерится
    assert "Контрагент" not in html
    assert "Тип" not in html


async def test_portal_crm_activity_regression(client, db_engine):
    headers = await _auth_headers(client, "crm-portal@example.com")
    await _add_task(
        db_engine,
        title="Позвонить клиенту",
        template_type="crm_activity",
        extracted_data={
            "company_name": "ООО Ромашка",
            "next_action": "Позвонить",
        },
    )

    response = await client.get("/portal/tasks/items", headers=headers)
    assert response.status_code == 200
    html = response.text
    assert "CRM-активность" in html
    assert "Дополнительные поля" in html
    assert "company_name" in html
    assert "ООО Ромашка" in html
    assert "Контрагент" not in html


async def test_portal_finance_empty_items_fallback(client, db_engine):
    headers = await _auth_headers(client, "finance-empty@example.com")
    await _add_task(
        db_engine,
        title="Финансы: 0 операций",
        template_type="finance",
        extracted_data={"items": [], "raw_notes": "пока нет операций"},
    )

    response = await client.get("/portal/tasks/items", headers=headers)
    assert response.status_code == 200
    html = response.text
    assert "Финансы: 0 операций" in html
    assert "raw_notes" in html
    assert "пока нет операций" in html
    assert "Контрагент" not in html
