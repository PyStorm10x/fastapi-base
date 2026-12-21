"""Тесты «Дать пинка» и «Дать совет»: API, LLM-промпты и fallback."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from main import app
from services.llm import LLMError, get_llm_client
from services.motivation import (
    UserStats,
    build_advice_text,
    build_stimul_text,
)
from tasks_app.models import Task
from users_app.models import User


class FakeGeneratingLLM:
    def __init__(self, text: str = "", error: Exception | None = None) -> None:
        self.text = text
        self.error = error
        self.prompts: list[tuple[str, str, float]] = []

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        temperature: float = 0.9,
    ) -> str:
        self.prompts.append((system_prompt, user_prompt, temperature))
        if self.error is not None:
            raise self.error
        return self.text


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
    assert "просрочено" in text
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
    assert "закрыть хотя бы три" in text


def test_build_stimul_text_has_max_three_paragraphs():
    text = build_stimul_text(UserStats(total=1, open=1))
    paragraphs = [p for p in text.split("\n\n") if p.strip()]
    assert len(paragraphs) == 3


def test_build_advice_text_empty_account():
    text = build_advice_text(UserStats(), "Иван")
    assert "Иван" in text
    assert "3–5 конкретных дел" in text
    assert "Начните фиксировать" in text


async def test_advice_requires_auth(client):
    response = await client.get("/tasks/advice")
    assert response.status_code == 401


async def test_advice_empty_account(client):
    headers = await _auth_headers(client, "advice-empty@example.com")
    response = await client.get("/tasks/advice", headers=headers)
    assert response.status_code == 200
    text = response.json()["text"]
    assert "точка старта" in text
    assert "3–5 конкретных дел" in text
    assert "Финансы" in text


async def test_advice_uses_tasks_and_finance(client, db_engine):
    headers = await _auth_headers(client, "advice-data@example.com")
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        user = await session.scalar(
            select(User).where(User.email == "advice-data@example.com")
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

    response = await client.get("/tasks/advice", headers=headers)
    assert response.status_code == 200
    text = response.json()["text"]
    assert "просрочку" in text
    assert "Баланс отрицательный" in text
    assert "3 500 ₽" in text


async def test_stimul_uses_llm_butler_prompt_and_limits_paragraphs(client, db_engine):
    headers = await _auth_headers(client, "stimul-llm@example.com")
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        user = await session.scalar(
            select(User).where(User.email == "stimul-llm@example.com")
        )
        user.display_name = "Станислав"
        await session.commit()

    fake = FakeGeneratingLLM(
        "Первый абзац.\n\nВторой абзац про задачи и финансы.\n\n"
        "Третий абзац.\n\nЧетвёртый лишний.\n\nПятый лишний."
    )
    app.dependency_overrides[get_llm_client] = lambda: fake
    try:
        response = await client.get("/tasks/stimul", headers=headers)
    finally:
        app.dependency_overrides.pop(get_llm_client, None)

    assert response.status_code == 200
    text = response.json()["text"]
    assert text == (
        "Первый абзац.\n\nВторой абзац про задачи и финансы.\n\nТретий абзац."
    )
    assert len(fake.prompts) == 1
    system_prompt, user_prompt, temperature = fake.prompts[0]
    assert "дворецк" in system_prompt
    assert "принц" in system_prompt
    assert "1–3 абзаца" in system_prompt
    assert "Станислав" in user_prompt
    assert "Задач" in user_prompt
    assert temperature >= 0.9


async def test_advice_uses_llm_coach_prompt(client):
    headers = await _auth_headers(client, "advice-llm@example.com")
    fake = FakeGeneratingLLM("Разбор.\n\nСовет.")
    app.dependency_overrides[get_llm_client] = lambda: fake
    try:
        response = await client.get("/tasks/advice", headers=headers)
    finally:
        app.dependency_overrides.pop(get_llm_client, None)

    assert response.status_code == 200
    assert response.json()["text"] == "Разбор.\n\nСовет."
    system_prompt, user_prompt, _ = fake.prompts[0]
    assert "коуч-тренер" in system_prompt
    assert "советы" in user_prompt


async def test_custom_prompts_and_max_chars_are_applied(client):
    headers = await _auth_headers(client, "stimul-custom@example.com")
    response = await client.put(
        "/settings/prompts",
        json={
            "stimul_prompt": "Говори как строгий тренер",
            "advice_prompt": "Советуй кратко и по делу",
            "stimul_max_chars": 100,
            "advice_max_chars": 120,
        },
        headers=headers,
    )
    assert response.status_code == 200

    fake = FakeGeneratingLLM("А" * 500)
    app.dependency_overrides[get_llm_client] = lambda: fake
    try:
        stimul = await client.get("/tasks/stimul", headers=headers)
        advice = await client.get("/tasks/advice", headers=headers)
    finally:
        app.dependency_overrides.pop(get_llm_client, None)

    assert stimul.status_code == 200
    assert len(stimul.json()["text"]) <= 100
    assert advice.status_code == 200
    assert len(advice.json()["text"]) <= 120

    stimul_prompt = fake.prompts[0]
    advice_prompt = fake.prompts[1]
    assert stimul_prompt[0] == "Говори как строгий тренер"
    assert "100 символов" in stimul_prompt[1]
    assert advice_prompt[0] == "Советуй кратко и по делу"
    assert "120 символов" in advice_prompt[1]


async def test_stimul_falls_back_when_llm_fails(client):
    headers = await _auth_headers(client, "stimul-fail@example.com")
    fake = FakeGeneratingLLM(error=LLMError("boom"))
    app.dependency_overrides[get_llm_client] = lambda: fake
    try:
        response = await client.get("/tasks/stimul", headers=headers)
    finally:
        app.dependency_overrides.pop(get_llm_client, None)

    assert response.status_code == 200
    assert "Ваше Высочество" in response.json()["text"]
