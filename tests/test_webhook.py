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
                "attachments": [{"type": attachment_type, "payload": payload}],
            },
        },
    }


def _text_update(mid: str = "msg-text", text: str | None = "привет") -> dict:
    return {
        "update_type": "message_created",
        "timestamp": 123,
        "message": {
            "sender": {"user_id": 555, "first_name": "U", "is_bot": False},
            "recipient": {
                "chat_id": 777,
                "chat_type": "dialog",
            },
            "timestamp": 123,
            "body": {"mid": mid, "seq": 1, "text": text},
        },
    }


def _attachment_update(
    mid: str,
    attachment_type: str,
    payload: dict,
    **attachment_fields,
) -> dict:
    return {
        "update_type": "message_created",
        "timestamp": 123,
        "message": {
            "sender": {"user_id": 555, "first_name": "U", "is_bot": False},
            "recipient": {
                "chat_id": 777,
                "chat_type": "dialog",
            },
            "timestamp": 123,
            "body": {
                "mid": mid,
                "seq": 1,
                "text": None,
                "attachments": [
                    {
                        "type": attachment_type,
                        "payload": payload,
                        **attachment_fields,
                    }
                ],
            },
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
        assert voice.file_url == "https://files.max/1"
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
        count = await session.scalar(select(func.count()).select_from(VoiceMessage))
        assert count == 1


async def test_arq_unavailable_returns_503_and_retry_enqueues(client, bot_user, pool):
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
        count = await session.scalar(select(func.count()).select_from(VoiceMessage))
        assert count == 0


async def test_text_message_accepted(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_text_update(),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}

    async with bot_user["factory"]() as session:
        voice = await session.scalar(select(VoiceMessage))
        assert voice is not None
        assert voice.message_type == "text"
        assert voice.text_content == "привет"
        assert voice.file_id is None

    assert len(pool.jobs) == 1
    assert pool.jobs[0][0] == "process_voice"


async def test_empty_text_returns_400(client, bot_user, pool):
    for text in ("", "   "):
        response = await client.post(
            "/webhooks/max/1",
            json=_text_update(mid=f"msg-empty-{text!r}", text=text),
            headers=_headers("hook-secret"),
        )
        assert response.status_code == 400
    assert pool.jobs == []


async def test_too_long_text_returns_400(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_text_update(mid="msg-long", text="a" * 4097),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 400
    assert pool.jobs == []


async def test_image_message_accepted(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_attachment_update(
            "msg-image",
            "image",
            {"token": "tok-image", "url": "https://files.max/i.png"},
        ),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200

    async with bot_user["factory"]() as session:
        voice = await session.scalar(select(VoiceMessage))
        assert voice is not None
        assert voice.message_type == "image"
        assert voice.file_id == "tok-image"
        assert voice.file_url == "https://files.max/i.png"

    assert len(pool.jobs) == 1


async def test_photo_alias_accepted_as_image(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_attachment_update("msg-photo", "photo", {"token": "tok-photo"}),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200

    async with bot_user["factory"]() as session:
        voice = await session.scalar(select(VoiceMessage))
        assert voice is not None
        assert voice.message_type == "image"
        assert voice.file_id == "tok-photo"

    assert len(pool.jobs) == 1


@pytest.mark.parametrize(
    "filename",
    ["receipt.pdf", "report.xlsx", "legacy.xls", "notes.txt", "data.csv"],
)
async def test_document_accepted(client, bot_user, pool, filename):
    response = await client.post(
        "/webhooks/max/1",
        json=_attachment_update(
            f"msg-doc-{filename}",
            "file",
            {"token": f"tok-{filename}", "filename": filename},
        ),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200

    async with bot_user["factory"]() as session:
        voice = await session.scalar(
            select(VoiceMessage).where(
                VoiceMessage.max_message_id == f"msg-doc-{filename}"
            )
        )
        assert voice is not None
        assert voice.message_type == "document"
        assert voice.file_id == f"tok-{filename}"
        assert voice.original_filename == filename

    assert len(pool.jobs) == 1


async def test_unsupported_document_ignored(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_attachment_update(
            "msg-exe",
            "file",
            {"token": "tok-exe", "filename": "malware.exe"},
        ),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert pool.jobs == []
    async with bot_user["factory"]() as session:
        count = await session.scalar(select(func.count()).select_from(VoiceMessage))
        assert count == 0


async def test_document_without_filename_accepted(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_attachment_update("msg-doc-nofn", "document", {"token": "tok-nofn"}),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200

    async with bot_user["factory"]() as session:
        voice = await session.scalar(select(VoiceMessage))
        assert voice is not None
        assert voice.message_type == "document"
        assert voice.original_filename is None

    assert len(pool.jobs) == 1


async def test_large_image_ignored(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_attachment_update(
            "msg-big-img",
            "image",
            {"token": "tok-big", "size": 11 * 1024 * 1024},
        ),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200
    assert pool.jobs == []
    async with bot_user["factory"]() as session:
        count = await session.scalar(select(func.count()).select_from(VoiceMessage))
        assert count == 0


async def test_large_document_ignored(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_attachment_update(
            "msg-big-doc",
            "file",
            {"token": "tok-big-doc", "size": 21 * 1024 * 1024},
        ),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200
    assert pool.jobs == []
    async with bot_user["factory"]() as session:
        count = await session.scalar(select(func.count()).select_from(VoiceMessage))
        assert count == 0


async def test_document_within_20mb_accepted(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_attachment_update(
            "msg-doc-20mb",
            "file",
            {"token": "tok-20mb", "filename": "big.pdf", "size": 20 * 1024 * 1024},
        ),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200
    assert len(pool.jobs) == 1


async def test_real_max_document_shape(client, bot_user, pool):
    """В актуальном MAX filename и size лежат на уровне вложения."""
    response = await client.post(
        "/webhooks/max/1",
        json=_attachment_update(
            "msg-real-doc",
            "file",
            {"token": "tok-real", "url": "https://cdn.max.ru/f/1"},
            filename="report.pdf",
            size=1024,
        ),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200

    async with bot_user["factory"]() as session:
        voice = await session.scalar(
            select(VoiceMessage).where(VoiceMessage.max_message_id == "msg-real-doc")
        )
        assert voice is not None
        assert voice.message_type == "document"
        assert voice.original_filename == "report.pdf"
        assert voice.file_url == "https://cdn.max.ru/f/1"

    assert len(pool.jobs) == 1


async def test_real_max_large_document_ignored(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_attachment_update(
            "msg-real-big",
            "file",
            {"token": "tok-real-big", "url": "https://cdn.max.ru/f/2"},
            filename="big.pdf",
            size=21 * 1024 * 1024,
        ),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200
    assert pool.jobs == []


async def test_attachment_without_file_id_returns_400(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_attachment_update("msg-nofile", "image", {}),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 400


async def test_unsupported_media_ignored(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json=_attachment_update("msg-sticker", "sticker", {"sticker_id": "1"}),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert pool.jobs == []
    async with bot_user["factory"]() as session:
        count = await session.scalar(select(func.count()).select_from(VoiceMessage))
        assert count == 0


async def test_attachment_priority_over_text(client, bot_user, pool):
    update = _attachment_update("msg-mixed", "image", {"token": "tok-mixed"})
    update["message"]["body"]["text"] = "подпись к картинке"
    response = await client.post(
        "/webhooks/max/1",
        json=update,
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200

    async with bot_user["factory"]() as session:
        voice = await session.scalar(select(VoiceMessage))
        assert voice is not None
        assert voice.message_type == "image"


async def test_arq_unavailable_text_returns_503(client, bot_user, pool):
    from main import app

    app.state.arq_pool = None
    response = await client.post(
        "/webhooks/max/1",
        json=_text_update(mid="msg-503"),
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 503


async def test_unknown_update_type_ignored(client, bot_user, pool):
    response = await client.post(
        "/webhooks/max/1",
        json={"update_type": "bot_started", "timestamp": 1},
        headers=_headers("hook-secret"),
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert pool.jobs == []
