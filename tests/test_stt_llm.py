import json
import logging

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

import services.retry as retry_module
import worker
from max_integration.client import MaxAPIError, MaxClient
from max_integration.models import VoiceMessage
from services.crypto import encrypt
from services.document import StubDocumentProvider
from services.extraction_templates import TEMPLATES
from services.llm import (
    GigaChatClient,
    LLMInvalidResponse,
    LLMUnavailable,
    StubLLMClient,
    TaskExtraction,
)
from services.retry import is_retryable
from services.stt import (
    STUB_TRANSCRIPT,
    FallbackProvider,
    STTProvider,
    STTUnavailable,
    StubProvider,
)
from services.vision import StubProvider as VisionStubProvider
from settings_app.models import MaxBot
from tasks_app.models import Task
from users_app.models import User


class FakeMaxClient:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {"tok-1": b"audio-bytes"}
        self.sent: list[tuple[str, str, str]] = []
        self.file_calls: list[tuple[str, str]] = []

    async def get_file(
        self, bot_token: str, file_id: str, max_bytes: int | None = None
    ) -> bytes:
        self.file_calls.append((bot_token, file_id))
        return self.files.get(file_id, b"audio")

    async def send_message(
        self, bot_token: str, chat_id: str, text: str, buttons=None
    ) -> dict:
        self.sent.append((bot_token, chat_id, text))
        return {"ok": True}


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.published: list[tuple[str, str]] = []

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.data[key] = value

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def publish(self, channel: str, message: str) -> int:
        self.published.append((channel, message))
        return 1


class FailingSTT(STTProvider):
    async def transcribe(self, file_bytes: bytes, mime: str) -> str:
        raise STTUnavailable("all down")


class FlakyLLM:
    def __init__(self, failures: list[Exception]) -> None:
        self.failures = list(failures)
        self.calls = 0

    async def extract(self, transcript: str, template) -> TaskExtraction:
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return TaskExtraction(
            title="Позвонить Ивану",
            description=None,
            due_at=None,
            assignee="Иван",
        )


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    async def _sleep(_delay):
        return None

    monkeypatch.setattr(retry_module.asyncio, "sleep", _sleep)


@pytest.fixture
async def worker_env(db_engine):
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        user = User(
            id=1,
            email="worker@example.com",
            hashed_password="not-used-in-tests",
        )
        bot = MaxBot(
            user_id=1,
            bot_token_encrypted=encrypt("bot-token"),
            webhook_secret_encrypted=encrypt("hook-secret"),
            max_bot_id="max-bot-1",
            is_active=True,
        )
        voice = VoiceMessage(
            id=1,
            user_id=1,
            max_message_id="msg-1",
            file_id="tok-1",
            chat_id="777",
        )
        session.add(user)
        await session.flush()
        session.add_all([bot, voice])
        await session.commit()
    return factory


def _ctx(
    factory,
    max_client=None,
    stt=None,
    llm=None,
    redis=None,
    vision=None,
    document=None,
):
    return {
        "session_factory": factory,
        "max_client": max_client or FakeMaxClient(),
        "stt_provider": stt or StubProvider(),
        "llm_client": llm or StubLLMClient(),
        "redis": redis if redis is not None else FakeRedis(),
        "vision_provider": vision or VisionStubProvider(),
        "document_provider": document or StubDocumentProvider(),
    }


def test_stub_provider_and_llm_deterministic():
    import asyncio

    stt = StubProvider()
    assert asyncio.run(stt.transcribe(b"x", "audio/ogg")) == STUB_TRANSCRIPT
    llm = StubLLMClient()
    result = asyncio.run(llm.extract("t", TEMPLATES["task"]))
    assert result.title == "Позвонить Ивану"


def test_retry_classification():
    assert is_retryable(httpx.TimeoutException("t"))
    assert is_retryable(LLMUnavailable("5xx", 503))
    assert is_retryable(LLMInvalidResponse("bad json"))
    assert not is_retryable(STTUnavailable("down"))


def test_fallback_provider_uses_secondary():
    import asyncio

    class Bad(STTProvider):
        async def transcribe(self, file_bytes, mime):
            raise RuntimeError("primary down")

    provider = FallbackProvider(Bad(), StubProvider("secondary text"))
    assert asyncio.run(provider.transcribe(b"x", "audio/ogg")) == "secondary text"


async def test_process_voice_creates_task_and_replies(worker_env):
    ctx = _ctx(worker_env)
    await worker.process_voice(ctx, 1)

    async with worker_env() as session:
        tasks = (await session.scalars(select(Task))).all()
        assert len(tasks) == 1
        assert tasks[0].voice_message_id == 1
        assert tasks[0].source.value == "voice"
        voice = await session.get(VoiceMessage, 1)
        assert voice.transcript == STUB_TRANSCRIPT

    assert len(ctx["max_client"].sent) == 1
    _, chat_id, text = ctx["max_client"].sent[0]
    assert chat_id == "777"
    assert "Задача создана" in text
    assert ctx["redis"].data["voice:msg-1"]


async def test_process_voice_second_call_is_idempotent(worker_env):
    ctx = _ctx(worker_env)
    await worker.process_voice(ctx, 1)
    await worker.process_voice(ctx, 1)

    async with worker_env() as session:
        count = await session.scalar(select(func.count()).select_from(Task))
        assert count == 1
    assert len(ctx["max_client"].sent) == 1


async def test_process_voice_stt_failure_sends_error(worker_env):
    ctx = _ctx(worker_env, stt=FailingSTT())
    await worker.process_voice(ctx, 1)

    async with worker_env() as session:
        count = await session.scalar(select(func.count()).select_from(Task))
        assert count == 0
    assert len(ctx["max_client"].sent) == 1
    assert "Не смог обработать" in ctx["max_client"].sent[0][2]
    assert "failed" in ctx["redis"].data["voice:msg-1"]


async def test_process_voice_llm_5xx_retries_then_fails(worker_env):
    llm = FlakyLLM(
        [
            LLMUnavailable("5xx", 503),
            LLMUnavailable("5xx", 503),
            LLMUnavailable("5xx", 503),
        ]
    )
    ctx = _ctx(worker_env, llm=llm)
    await worker.process_voice(ctx, 1)

    assert llm.calls == 3
    async with worker_env() as session:
        count = await session.scalar(select(func.count()).select_from(Task))
        assert count == 0
    assert "failed" in ctx["redis"].data["voice:msg-1"]
    assert len(ctx["max_client"].sent) == 1


async def test_process_voice_llm_invalid_json_retries_then_succeeds(worker_env):
    llm = FlakyLLM([LLMInvalidResponse("bad json")])
    ctx = _ctx(worker_env, llm=llm)
    await worker.process_voice(ctx, 1)

    assert llm.calls == 2
    async with worker_env() as session:
        count = await session.scalar(select(func.count()).select_from(Task))
        assert count == 1
    assert "done" in ctx["redis"].data["voice:msg-1"]


async def test_secrets_not_logged(worker_env, caplog):
    caplog.set_level(logging.DEBUG)
    ctx = _ctx(worker_env)
    await worker.process_voice(ctx, 1)
    joined = " ".join(
        rec.getMessage()
        for rec in caplog.records
        if rec.name.startswith(("worker", "services", "max_integration"))
    )
    assert "bot-token" not in joined
    assert "hook-secret" not in joined
    assert STUB_TRANSCRIPT not in joined


_GIGACHAT_PAYLOADS = {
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
}


def _gigachat_client(content, captured):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth"):
            return httpx.Response(200, json={"access_token": "tok"})
        captured.append(request)
        return httpx.Response(
            200,
            json={"messages": [{"role": "assistant", "content": [{"text": content}]}]},
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = GigaChatClient(http_client=http, credentials="c")
    return client, http


@pytest.mark.parametrize("name", sorted(_GIGACHAT_PAYLOADS))
async def test_gigachat_extract_for_each_template(name):
    import json as _json

    template = TEMPLATES[name]
    captured: list[httpx.Request] = []
    client, http = _gigachat_client(_json.dumps(_GIGACHAT_PAYLOADS[name]), captured)
    try:
        result = await client.extract("транскрипт", template)
    finally:
        await http.aclose()

    assert isinstance(result, template.model_class)
    assert captured
    body = _json.loads(captured[0].content)
    options = body["model_options"]
    assert options["temperature"] == 0
    assert options["response_format"]["type"] == "json_schema"
    assert options["response_format"]["schema"] == template.json_schema
    assert options["response_format"]["strict"] is True
    assert template.name in body["messages"][1]["content"][0]["text"]


async def test_gigachat_extract_invalid_json_raises():
    captured: list[httpx.Request] = []
    client, http = _gigachat_client("not a json", captured)
    try:
        with pytest.raises(LLMInvalidResponse):
            await client.extract("t", TEMPLATES["task"])
    finally:
        await http.aclose()


async def test_gigachat_extract_extra_field_raises():
    import json as _json

    captured: list[httpx.Request] = []
    content = _json.dumps({"title": "x", "extra": "y"})
    client, http = _gigachat_client(content, captured)
    try:
        with pytest.raises(LLMInvalidResponse):
            await client.extract("t", TEMPLATES["task"])
    finally:
        await http.aclose()


async def test_gigachat_generate_sends_prompts_and_temperature():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth"):
            return httpx.Response(200, json={"access_token": "tok"})
        captured.append(request)
        return httpx.Response(
            200,
            json={"messages": [{"role": "assistant", "content": [{"text": "Готово"}]}]},
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = GigaChatClient(http_client=http, credentials="c")
    try:
        text = await client.generate("Система", "Пользователь", temperature=0.95)
    finally:
        await http.aclose()

    assert text == "Готово"
    body = json.loads(captured[0].content)
    assert body["messages"][0]["content"][0]["text"] == "Система"
    assert body["messages"][1]["content"][0]["text"] == "Пользователь"
    assert body["model_options"]["temperature"] == 0.95
    assert "response_format" not in body["model_options"]


async def test_max_client_uses_authorization_header():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.path == "/me":
            return httpx.Response(200, json={"user_id": 1})
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http:
        client = MaxClient(http, base_url="https://platform-api2.max.ru")
        await client.get_me("secret-token")
        await client.send_message("secret-token", "777", "hi")

    assert captured
    for request in captured:
        assert request.url.host == "platform-api2.max.ru"
        assert request.headers["Authorization"] == "secret-token"
        assert "access_token" not in request.url.params


async def test_max_client_send_message_uses_chat_id_and_falls_back_to_user_id():
    """Диалог отправляется по chat_id; при 404 — fallback на user_id."""
    captured: list[httpx.Request] = []
    fail_chat_id = {"value": True}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.params.get("chat_id") and fail_chat_id["value"]:
            return httpx.Response(404, json={"code": "not.found"})
        return httpx.Response(200, json={"message": {}})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http:
        client = MaxClient(http, base_url="https://platform-api2.max.ru")
        await client.send_message("secret-token", "688256407", "hi")
        fail_chat_id["value"] = False
        await client.send_message("secret-token", "688256407", "hi")

    first, second, third = captured
    assert dict(first.url.params) == {"chat_id": "688256407"}
    assert dict(second.url.params) == {"user_id": "688256407"}
    assert dict(third.url.params) == {"chat_id": "688256407"}


async def test_max_client_set_webhook_payload():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"success": True})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http:
        client = MaxClient(http, base_url="https://platform-api2.max.ru")
        await client.set_webhook(
            "secret-token",
            "https://example.com/webhooks/max/1",
            "secret-1",
        )

    assert len(captured) == 1
    request = captured[0]
    assert request.method == "POST"
    assert request.url.path == "/subscriptions"
    assert request.headers["Authorization"] == "secret-token"
    assert json.loads(request.content) == {
        "url": "https://example.com/webhooks/max/1",
        "update_types": ["message_created"],
        "secret": "secret-1",
    }


async def test_max_client_success_false_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "success": False,
                "code": "access.denied",
                "message": "denied",
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http:
        client = MaxClient(http, base_url="https://platform-api2.max.ru")
        with pytest.raises(MaxAPIError, match="access.denied"):
            await client.set_webhook(
                "secret-token",
                "https://example.com/webhooks/max/1",
                "secret-1",
            )


async def test_max_client_get_file_by_url_without_auth():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, content=b"media-bytes")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http:
        client = MaxClient(http, base_url="https://platform-api2.max.ru")
        data = await client.get_file("secret-token", "https://cdn.max.ru/f/1")

    assert data == b"media-bytes"
    assert str(captured[0].url) == "https://cdn.max.ru/f/1"
    assert "Authorization" not in captured[0].headers


async def test_duplicate_max_message_id_webhook_and_worker(client, db_engine):
    from test_webhook import FakePool, _headers, _voice_update

    from main import app

    await client.post(
        "/auth/register",
        json={"email": "flow@example.com", "password": "secret123"},
    )
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            MaxBot(
                user_id=1,
                bot_token_encrypted=encrypt("bot-token"),
                webhook_secret_encrypted=encrypt("hook-secret"),
                is_active=True,
            )
        )
        await session.commit()

    fake_pool = FakePool()
    app.state.arq_pool = fake_pool
    try:
        first = await client.post(
            "/webhooks/max/1",
            json=_voice_update(),
            headers=_headers("hook-secret"),
        )
        second = await client.post(
            "/webhooks/max/1",
            json=_voice_update(),
            headers=_headers("hook-secret"),
        )
        assert first.status_code == 200
        assert second.status_code == 200
        assert len(fake_pool.jobs) >= 1
    finally:
        app.state.arq_pool = None

    async with factory() as session:
        voice = await session.scalar(select(VoiceMessage))
        assert voice.chat_id == "777"

    ctx = _ctx(factory)
    await worker.process_voice(ctx, voice.id)
    await worker.process_voice(ctx, voice.id)
    async with factory() as session:
        count = await session.scalar(select(func.count()).select_from(Task))
        assert count == 1
