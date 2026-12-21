"""Тесты «Дать пинка»: API /tasks/stimul и генератор текста."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from services.motivation import UserStats, build_stimul_text
from tasks_app.models import Task
from users_app.models import User


async def _auth_headers(client, email: str) -> dict[str, str]:
    await client.post("/auth/register", json={"email": email, "password": "secret123"})
    login = await client.post(
        "/auth/login", data={"username": email, "password": "secret123"}
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def test_stimul_requires_auth(client):
    response = await client.get("/tasks/stimul")
    assert response.status_code == 401


async def test_stimul_empty_account(client):
    headers = await _auth_headers(client, "stimul-empty@example.com")

    response = await client.get("/tasks/stimul", headers=headers)
    assert response.status_code == 200
    text = response.json()["text"]
    assert "пустота" in text
    assert "Задач — ноль" in text
    assert "финансам — тишина" in text


async def test_stimul_uses_tasks_and_finance(client, db_engine):
    headers = await _auth_headers(client, "stimul-data@example.com")
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        user = await session.scalar(
            select(User).where(User.email == "stimul-data@example.com")
        )
        session.add_all(
            [
                Task(
                    user_id=user.id,
                    title="Сдать отчёт",
                    status="open",
                    source="text",
                    due_at=datetime(2020, 1, 1, tzinfo=UTC),
                ),
                Task(
                    user_id=user.id,
                    title="Купить материалы",
                    status="open",
                    source="text",
                ),
                Task(
                    user_id=user.id,
                    title="Расход: 3500 RUB",
                    status="open",
                    source="text",
                    template_type="finance",
                    extracted_data={
                        "items": [
                            {
                                "entry_type": "expense",
                                "amount": 3500,
                                "currency": "RUB",
                            }
                        ]
                    },
                ),
            ]
        )
        await session.commit()

    response = await client.get("/tasks/stimul", headers=headers)
    assert response.status_code == 200
    text = response.json()["text"]
    assert "Просроченное" in text
    assert "Сдать отчёт" in text
    assert "в минусе" in text
    assert "3 500 ₽" in text


def test_build_stimul_text_positive_balance():
    stats = UserStats(
        total=2,
        open=1,
        done=1,
        finance_count=1,
        income=50000,
        expense=3500,
        income_count=1,
        expense_count=1,
    )
    text = build_stimul_text(stats, "Иван")
    assert "Иван" in text
    assert "баланс 46 500 ₽" in text
    assert "Баланс положительный" in text


def test_build_stimul_text_many_open_tasks():
    stats = UserStats(
        total=6,
        open=6,
        open_titles=[f"Задача {i}" for i in range(6)],
    )
    text = build_stimul_text(stats)
    assert "Открытых задач — 6" in text
    assert "разгреби хотя бы три" in text
