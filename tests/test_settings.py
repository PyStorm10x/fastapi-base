import pytest

from max_integration.client import (
    MaxAPIUnavailable,
    MaxAuthError,
    get_max_client,
)
from services.crypto import decrypt, encrypt
from settings_app.models import MaxBot


class FakeMaxClient:
    def __init__(self) -> None:
        self.get_me_calls: list[str] = []
        self.set_webhook_calls: list[tuple[str, str, str]] = []
        self.me_result: dict = {"user_id": "max-bot-42"}
        self.me_error: Exception | None = None
        self.webhook_error: Exception | None = None

    async def get_me(self, bot_token: str) -> dict:
        self.get_me_calls.append(bot_token)
        if self.me_error is not None:
            raise self.me_error
        return self.me_result

    async def set_webhook(self, bot_token: str, url: str, secret: str) -> bool:
        self.set_webhook_calls.append((bot_token, url, secret))
        if self.webhook_error is not None:
            raise self.webhook_error
        return True


@pytest.fixture
def fake_max():
    fake = FakeMaxClient()
    app_override = {get_max_client: lambda: fake}
    from main import app

    app.dependency_overrides.update(app_override)
    try:
        yield fake
    finally:
        for key in app_override:
            app.dependency_overrides.pop(key, None)


async def _auth_headers(client, email: str) -> dict[str, str]:
    await client.post("/auth/register", json={"email": email, "password": "secret123"})
    login = await client.post(
        "/auth/login", data={"username": email, "password": "secret123"}
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def test_save_valid_settings(client, fake_max):
    headers = await _auth_headers(client, "bot@example.com")
    response = await client.put(
        "/settings/max",
        json={"bot_token": "token-123", "webhook_secret": "secret-xyz"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}

    assert fake_max.get_me_calls == ["token-123"]
    assert len(fake_max.set_webhook_calls) == 1
    token, url, secret = fake_max.set_webhook_calls[0]
    assert token == "token-123"
    assert url.endswith("/webhooks/max/1")
    assert secret == "secret-xyz"

    read = await client.get("/settings/max", headers=headers)
    assert read.status_code == 200
    data = read.json()
    assert data["max_bot_id"] == "max-bot-42"
    assert data["is_active"] is True
    assert data["has_token"] is True
    assert "bot_token" not in data
    assert "webhook_secret" not in data


async def test_invalid_token_returns_400(client, fake_max):
    fake_max.me_error = MaxAuthError("rejected")
    headers = await _auth_headers(client, "badtoken@example.com")
    response = await client.put(
        "/settings/max",
        json={"bot_token": "bad", "webhook_secret": "secret"},
        headers=headers,
    )
    assert response.status_code == 400
    assert fake_max.set_webhook_calls == []


async def test_max_api_unavailable_returns_503(client, fake_max):
    fake_max.me_error = MaxAPIUnavailable("timeout")
    headers = await _auth_headers(client, "unavail@example.com")
    response = await client.put(
        "/settings/max",
        json={"bot_token": "token", "webhook_secret": "secret"},
        headers=headers,
    )
    assert response.status_code == 503
    read = await client.get("/settings/max", headers=headers)
    assert read.json()["has_token"] is False


async def test_set_webhook_failure_returns_503_and_deactivates(client, fake_max):
    """Сбой set_webhook после commit → 503 и is_active=False.

    Бот сохраняется (иначе пользователь не увидел бы, что ввёл токен),
    но деактивируется, чтобы воркер не принимал от него события.
    """
    fake_max.webhook_error = MaxAPIUnavailable("webhook failed")
    headers = await _auth_headers(client, "webhookfail@example.com")
    response = await client.put(
        "/settings/max",
        json={"bot_token": "token", "webhook_secret": "secret"},
        headers=headers,
    )
    assert response.status_code == 503
    read = await client.get("/settings/max", headers=headers)
    assert read.json() == {
        # getMe отработал до set_webhook, а commit — до set_webhook,
        # поэтому max_bot_id уже сохранён.
        "max_bot_id": "max-bot-42",
        "is_active": False,
        "has_token": True,
    }


async def test_read_settings_hides_secrets(client, fake_max):
    headers = await _auth_headers(client, "hide@example.com")
    await client.put(
        "/settings/max",
        json={"bot_token": "super-token", "webhook_secret": "super-secret"},
        headers=headers,
    )
    read = await client.get("/settings/max", headers=headers)
    body = read.text
    assert "super-token" not in body
    assert "super-secret" not in body


async def test_repeat_put_updates_existing_row(client, fake_max, db_engine):
    headers = await _auth_headers(client, "repeat@example.com")
    payload = {"bot_token": "t1", "webhook_secret": "secret-1"}
    first = await client.put("/settings/max", json=payload, headers=headers)
    assert first.status_code == 200
    fake_max.me_result = {"user_id": "max-bot-99"}
    second = await client.put(
        "/settings/max",
        json={"bot_token": "t2", "webhook_secret": "secret-2"},
        headers=headers,
    )
    assert second.status_code == 200

    from sqlalchemy import func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        count = await session.scalar(select(func.count()).select_from(MaxBot))
        assert count == 1
        bot = await session.scalar(select(MaxBot))
        assert bot.max_bot_id == "max-bot-99"
        assert decrypt(bot.bot_token_encrypted) == "t2"
        assert decrypt(bot.webhook_secret_encrypted) == "secret-2"


async def test_user_a_cannot_change_user_b_settings(client, fake_max, db_engine):
    headers_a = await _auth_headers(client, "set-a@example.com")
    headers_b = await _auth_headers(client, "set-b@example.com")

    await client.put(
        "/settings/max",
        json={"bot_token": "token-b", "webhook_secret": "secret-b"},
        headers=headers_b,
    )
    fake_max.me_result = {"user_id": "max-bot-a"}
    await client.put(
        "/settings/max",
        json={"bot_token": "token-a", "webhook_secret": "secret-a"},
        headers=headers_a,
    )

    read_b = await client.get("/settings/max", headers=headers_b)
    assert read_b.json()["max_bot_id"] == "max-bot-42"

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        bots = (await session.scalars(select(MaxBot))).all()
        assert len(bots) == 2
        bot_b = next(b for b in bots if b.max_bot_id == "max-bot-42")
        assert decrypt(bot_b.bot_token_encrypted) == "token-b"
        assert decrypt(bot_b.webhook_secret_encrypted) == "secret-b"


def test_crypto_roundtrip():
    ciphertext = encrypt("my-secret-value")
    assert ciphertext != "my-secret-value"
    assert decrypt(ciphertext) == "my-secret-value"


async def test_get_template_settings_returns_current_and_available(client):
    headers = await _auth_headers(client, "tpl-read@example.com")
    response = await client.get("/settings/template", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["current"] == "task_finance"
    names = {item["name"] for item in data["available"]}
    assert names == {
        "task_finance",
        "crm_activity",
        "field_report",
        "shift_handover",
    }
    for item in data["available"]:
        assert item["title_ru"]
        assert "properties" in item["json_schema"]


async def test_get_template_settings_requires_auth(client):
    response = await client.get("/settings/template")
    assert response.status_code == 401


async def test_put_template_settings_updates_current(client):
    headers = await _auth_headers(client, "tpl-put@example.com")
    response = await client.put(
        "/settings/template",
        json={"template": "crm_activity"},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}

    read = await client.get("/settings/template", headers=headers)
    assert read.json()["current"] == "crm_activity"


async def test_put_template_settings_unknown_returns_422(client):
    headers = await _auth_headers(client, "tpl-bad@example.com")
    response = await client.put(
        "/settings/template",
        json={"template": "does_not_exist"},
        headers=headers,
    )
    assert response.status_code == 422

    read = await client.get("/settings/template", headers=headers)
    assert read.json()["current"] == "task_finance"


async def test_put_hidden_template_returns_422(client):
    headers = await _auth_headers(client, "tpl-hidden@example.com")
    for hidden in ("task", "finance"):
        response = await client.put(
            "/settings/template",
            json={"template": hidden},
            headers=headers,
        )
        assert response.status_code == 422
    read = await client.get("/settings/template", headers=headers)
    assert read.json()["current"] == "task_finance"


async def test_put_template_settings_requires_auth(client):
    response = await client.put("/settings/template", json={"template": "crm_activity"})
    assert response.status_code == 401


async def test_template_settings_isolated_between_users(client):
    headers_a = await _auth_headers(client, "tpl-a@example.com")
    headers_b = await _auth_headers(client, "tpl-b@example.com")

    put_a = await client.put(
        "/settings/template",
        json={"template": "field_report"},
        headers=headers_a,
    )
    assert put_a.status_code == 200

    read_a = await client.get("/settings/template", headers=headers_a)
    read_b = await client.get("/settings/template", headers=headers_b)
    assert read_a.json()["current"] == "field_report"
    assert read_b.json()["current"] == "task_finance"


async def test_get_prompt_settings_returns_defaults(client):
    headers = await _auth_headers(client, "prompts-read@example.com")
    response = await client.get("/settings/prompts", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert "дворецк" in data["stimul_prompt"]
    assert "коуч-тренер" in data["advice_prompt"]
    assert data["stimul_prompt"] == data["stimul_default_prompt"]
    assert data["advice_prompt"] == data["advice_default_prompt"]
    assert data["stimul_max_chars"] == 1200
    assert data["advice_max_chars"] == 2000


async def test_get_prompt_settings_requires_auth(client):
    response = await client.get("/settings/prompts")
    assert response.status_code == 401


async def test_put_prompt_settings_updates_and_isolated(client):
    headers_a = await _auth_headers(client, "prompts-a@example.com")
    headers_b = await _auth_headers(client, "prompts-b@example.com")
    payload = {
        "stimul_prompt": "Мой промпт для пинка",
        "advice_prompt": "Мой промпт для совета",
        "stimul_max_chars": 500,
        "advice_max_chars": 900,
    }
    response = await client.put("/settings/prompts", json=payload, headers=headers_a)
    assert response.status_code == 200
    assert response.json() == {"ok": True}

    read_a = (await client.get("/settings/prompts", headers=headers_a)).json()
    assert read_a["stimul_prompt"] == "Мой промпт для пинка"
    assert read_a["advice_prompt"] == "Мой промпт для совета"
    assert read_a["stimul_max_chars"] == 500
    assert read_a["advice_max_chars"] == 900

    read_b = (await client.get("/settings/prompts", headers=headers_b)).json()
    assert read_b["stimul_prompt"] == read_b["stimul_default_prompt"]
    assert read_b["advice_prompt"] == read_b["advice_default_prompt"]
    assert read_b["stimul_max_chars"] == 1200
    assert read_b["advice_max_chars"] == 2000


async def test_put_prompt_settings_validates_limits(client):
    headers = await _auth_headers(client, "prompts-bad@example.com")
    response = await client.put(
        "/settings/prompts",
        json={
            "stimul_prompt": "x",
            "advice_prompt": "y",
            "stimul_max_chars": 10,
            "advice_max_chars": 99999,
        },
        headers=headers,
    )
    assert response.status_code == 422


async def test_put_prompt_settings_requires_auth(client):
    response = await client.put(
        "/settings/prompts",
        json={
            "stimul_prompt": "x",
            "advice_prompt": "y",
            "stimul_max_chars": 500,
            "advice_max_chars": 500,
        },
    )
    assert response.status_code == 401


async def test_portal_items_renders_badge_and_payload(client, db_engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from tasks_app.models import Task

    headers = await _auth_headers(client, "portal-tpl@example.com")
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            Task(
                user_id=1,
                title="Позвонить клиенту",
                template_type="crm_activity",
                extracted_data={
                    "company_name": "ООО Ромашка",
                    "next_action": "Позвонить",
                },
                source="voice",
            )
        )
        await session.commit()

    response = await client.get("/portal/tasks/items", headers=headers)
    assert response.status_code == 200
    html = response.text
    assert "CRM-активность" in html
    assert "Дополнительные поля" in html
    assert "company_name" in html
    assert "ООО Ромашка" in html
    assert "Позвонить клиенту" in html
