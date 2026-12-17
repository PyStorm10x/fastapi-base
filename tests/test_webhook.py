import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from max_integration.models import VoiceMessage
from services.crypto import encrypt
from settings_app.models import MaxBot


class FakePool:
    def __init__(self) -> None:
        self.jobs: list[tuple] = []

    async def enqueue_job(self, name: str, *args) -> None:
        self.jobs.append((name, *args))


def _voice_update(
    mid: str = "msg-1",
    token: str = "tok-1",
    size: int | None = None,
    attachment_type: str = "audio",
) -> dict:
    payload: dict = {"token": token, "url": "https://files.max/1"}
    if size is not None:
        payload["size"] = size
    return {
        "update_type": "message_created",
        "timestamp": 123,
        "message": {
            "sender": {"user_id": 555, "first_name": "U", "is_bot": False},
            "recipient": {
                "chat_id": 777,
                "chat_type": "dialog",
                "user_id": 1,
            },
            "timestamp": 123,
            "body": {
                "mid": mid,
                "seq": 1,
                "text": None,
                "attachments": [
                    {"type": attachment_type, "payload": payload}
                ],
            },
        },
    }


def _text_update(mid: str = "msg-text") -> dict:
    return {
        "update_type": "message_created",
        "timestamp": 123,
        "message": {
            "sender": {"user_id": 555, "first_name": "U", "is_bot": False},
            "recipient": {"chat_id": 777, "chat_type": "dialog"},
            "timestamp": 123,
            "body": {"mid": mid, "seq": 1, "text": "привет"},
        },
    }


@pytest.fixture
async def bot_user(client, db_engine):
    await client.post(
        "/auth/register",
        json={"email": "hook@example.com", "password": "secret123"},
    )
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        bot = MaxBot(
            user_id=1,
            bot_token_encrypted=encrypt("bot-token"),
            webhook_secret_encrypted=encrypt("hook-secret"),
            max_bot_id="max-bot-1",
            is_active=True,
        )
        session.add(bot)
        await session.commit()
    return {"user_id": 1, "secret": "hook-secret", "factory": factory}


@pytest.fixture
def pool():
    from main import app

    fake = FakePool()
    app.state.arq_pool = fake
    try:
        yield fake
    finally:
        app.state.arq_pool = None


def _headers(secret: str | None) -> dict[str, str]:
    if secret is None:
        return {}
    return {"X-Max-Bot-Api-Secret": secret}


async def test_missing_secret_returns_403(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1", json=_voice_update(), headers=_headers(None)
    )
    assert response.status_code == 403


async def test_wrong_secret_returns_403(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1", json=_voice_update(), headers=_headers("wrong")
    )
    assert response.status_code == 403


async def test_inactive_bot_returns_403(client, bot_user, pool, db_engine):
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        bot = await session.scalar(select(MaxBot))
        bot.is_active = False
        await session.commit()
    response = await client.post(
        "/webhooks/max/1",
        json=_voice_update(),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 403


async def test_unknown_user_returns_404(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/999",
        json=_voice_update(),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 404


async def test_invalid_json_returns_400(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        content=b"{not-json",
        headers={
            **_headers("hook-secret"),
            "Content-Type": "application/json",
        },
    )
    assert response.status_code == 400


async def test_valid_voice_creates_message_and_enqueues(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_voice_update(),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}

    async with bot_user["factory"]() as session:
        voice = await session.scalar(select(VoiceMessage))
        assert voice is not None
        assert voice.max_message_id == "msg-1"
        assert voice.file_id == "tok-1"
        assert voice.user_id == 1
        assert voice.transcript is None

    assert len(pool.jobs) == 1
    assert pool.jobs[0][0] == "process_voice"
    assert pool.jobs[0][1] == voice.id


async def test_duplicate_creates_single_voice_message(client, bot_user, pool):
    first = await client.post(
        "/webhooks/max/1",
        json=_voice_update(),
        headers=_headers("hook-secret"),
    )
    assert first.status_code == 200

    # Источник правды — tasks.voice_message_id. Пока задачи нет,
    # повторная доставка снова ставит задачу (воркер дедуплицирует).
    second = await client.post(
        "/webhooks/max/1",
        json=_voice_update(),
        headers=_headers("hook-secret"),
    )
    assert second.status_code == 200

    async with bot_user["factory"]() as session:
        count = await session.scalar(
            select(func.count()).select_from(VoiceMessage)
        )
        assert count == 1


async def test_arq_unavailable_returns_503_and_retry_enqueues(
    client, bot_user, pool
):
    from main import app

    app.state.arq_pool = None
    first = await client.post(
        "/webhooks/max/1",
        json=_voice_update(),
        headers=_headers("hook-secret"),
    )
    assert first.status_code == 503

    async with bot_user["factory"]() as session:
        voice = await session.scalar(select(VoiceMessage))
        assert voice is not None

    app.state.arq_pool = pool
    retry = await client.post(
        "/webhooks/max/1",
        json=_voice_update(),
        headers=_headers("hook-secret"),
    )
    assert retry.status_code == 200
    assert len(pool.jobs) == 1
    assert pool.jobs[0][1] == voice.id


async def test_large_file_ignored(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_voice_update(size=11 * 1024 * 1024),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert pool.jobs == []
    async with bot_user["factory"]() as session:
        count = await session.scalar(
            select(func.count()).select_from(VoiceMessage)
        )
        assert count == 0


async def test_text_message_ignored(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_text_update(),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert pool.jobs == []
    async with bot_user["factory"]() as session:
        count = await session.scalar(
            select(func.count()).select_from(VoiceMessage)
        )
        assert count == 0


async def test_unknown_update_type_ignored(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json={"update_type": "bot_started", "timestamp": 1},
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert pool.jobs == []
