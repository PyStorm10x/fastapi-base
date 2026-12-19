import asyncio
import json
import logging

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

import main
import worker
from max_integration.events import WS_CHANNEL, subscriber_loop
from max_integration.models import VoiceMessage
from services.crypto import encrypt
from services.document import StubDocumentProvider
from services.llm import StubLLMClient
from services.logging import JsonFormatter, request_id_var
from services.stt import StubProvider
from services.vision import StubProvider as VisionStubProvider
from settings_app.models import MaxBot
from tasks_app.models import Task
from tasks_app.websocket import ws_manager
from users_app.models import User


class FakePubSub:
    def __init__(self, messages, fail_first=False):
        self.messages = list(messages)
        self.fail_first = fail_first
        self.closed = False
        self.channel = None

    async def subscribe(self, channel):
        self.channel = channel

    async def get_message(self, ignore_subscribe_messages=True, timeout=1.0):
        if self.fail_first:
            self.fail_first = False
            raise ConnectionError("redis dropped")
        if self.messages:
            return self.messages.pop(0)
        await asyncio.sleep(0.01)
        return None

    async def aclose(self):
        self.closed = True


class FakeSubscriberRedis:
    def __init__(self, pubsub):
        self._pubsub = pubsub

    def pubsub(self):
        return self._pubsub

    async def aclose(self):
        return None


class FakePublisherRedis:
    def __init__(self):
        self.data = {}
        self.published = []

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def publish(self, channel, message):
        self.published.append((channel, message))
        return 1


class FakeWS:
    def __init__(self):
        self.messages = []

    async def accept(self):
        return None

    async def send_json(self, message):
        self.messages.append(message)


class BrokenRedis:
    async def set(self, key, value, ex=None):
        raise ConnectionError("redis down")


@pytest.fixture
async def worker_env(db_engine):
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            User(
                id=1,
                email="worker@example.com",
                hashed_password="not-used-in-tests",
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
    return factory


class FakeMaxClient:
    async def get_file(self, bot_token, file_id):
        return b"audio"

    async def send_message(self, bot_token, chat_id, text):
        return {"ok": True}


async def test_worker_publishes_to_redis_and_subscriber_calls_publish_local(
    worker_env,
):
    redis = FakePublisherRedis()
    ctx = {
        "session_factory": worker_env,
        "max_client": FakeMaxClient(),
        "stt_provider": StubProvider(),
        "llm_client": StubLLMClient(),
        "redis": redis,
        "vision_provider": VisionStubProvider(),
        "document_provider": StubDocumentProvider(),
    }
    await worker.process_voice(ctx, 1)
    assert len(redis.published) == 1
    channel, payload = redis.published[0]
    assert channel == WS_CHANNEL

    ws = FakeWS()
    await ws_manager.connect(1, ws)
    pubsub = FakePubSub([{"type": "message", "data": payload}])
    sub_redis = FakeSubscriberRedis(pubsub)
    task = asyncio.create_task(
        subscriber_loop(
            sub_redis, main._ws_event_handler, backoff_base=0.01
        )
    )
    try:
        for _ in range(200):
            if ws.messages:
                break
            await asyncio.sleep(0.01)
        assert ws.messages
        assert ws.messages[0]["event"] == "task_created"
        assert ws.messages[0]["data"]["title"] == "Позвонить Ивану"
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        ws_manager.disconnect(1, ws)


async def test_subscriber_survives_redis_error():
    received = asyncio.Event()
    calls = []

    async def handler(user_id, event, data):
        calls.append((user_id, event, data))
        received.set()

    payload = json.dumps(
        {"user_id": 5, "event": "voice_status", "data": {"status": "done"}}
    )
    pubsub = FakePubSub(
        [{"type": "message", "data": payload}], fail_first=True
    )
    task = asyncio.create_task(
        subscriber_loop(
            FakeSubscriberRedis(pubsub), handler, backoff_base=0.01
        )
    )
    try:
        await asyncio.wait_for(received.wait(), timeout=2.0)
        assert calls == [(5, "voice_status", {"status": "done"})]
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def _setup_webhook_user(client, db_engine):
    from test_webhook import FakePool, _headers, _voice_update

    await client.post(
        "/auth/register",
        json={"email": "events@example.com", "password": "secret123"},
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
    pool = FakePool()
    main.app.state.arq_pool = pool
    return factory, pool, _headers, _voice_update


async def test_webhook_duplicate_with_existing_task_does_not_enqueue(
    client, db_engine
):
    factory, pool, headers, update = await _setup_webhook_user(
        client, db_engine
    )
    try:
        first = await client.post(
            "/webhooks/max/1", json=update(), headers=headers("hook-secret")
        )
        assert first.status_code == 200
        assert len(pool.jobs) == 1

        async with factory() as session:
            voice = await session.scalar(select(VoiceMessage))
            session.add(
                Task(
                    user_id=1,
                    voice_message_id=voice.id,
                    title="Уже создана",
                    source="voice",
                )
            )
            await session.commit()

        pool.jobs.clear()
        second = await client.post(
            "/webhooks/max/1", json=update(), headers=headers("hook-secret")
        )
        assert second.status_code == 200
        assert pool.jobs == []
    finally:
        main.app.state.arq_pool = None


async def test_webhook_redis_unavailable_falls_back_to_db(
    client, db_engine
):
    _factory, pool, headers, update = await _setup_webhook_user(
        client, db_engine
    )
    main.app.state.redis = BrokenRedis()
    try:
        response = await client.post(
            "/webhooks/max/1", json=update(), headers=headers("hook-secret")
        )
        assert response.status_code == 200
        assert len(pool.jobs) == 1
    finally:
        main.app.state.redis = None
        main.app.state.arq_pool = None


class _ClosingPool:
    def __init__(self):
        self.closed = False

    async def close(self):
        self.closed = True


async def test_graceful_shutdown_no_errors(monkeypatch, caplog):
    pool = _ClosingPool()
    pubsub = FakePubSub([])
    redis = FakeSubscriberRedis(pubsub)

    async def fake_create_pool(*args, **kwargs):
        return pool

    monkeypatch.setattr(main, "create_pool", fake_create_pool)
    monkeypatch.setattr(main, "_create_redis", lambda: redis)

    caplog.set_level(logging.ERROR)
    async with main.lifespan(main.app):
        await asyncio.sleep(0.05)
    assert pool.closed
    assert pubsub.closed
    app_errors = [
        rec
        for rec in caplog.records
        if rec.levelno >= logging.ERROR
        and rec.name.startswith(("main", "max_integration", "tasks_app"))
    ]
    assert app_errors == []


def test_json_formatter_fields_and_request_id():
    record = logging.LogRecord(
        "worker", logging.INFO, __file__, 1, "stage done", None, None
    )
    record.user_id = 7
    record.voice_message_id = 11
    record.task_id = 22
    record.stage = "stt_done"
    record.duration_ms = 120
    token = request_id_var.set("req-123")
    try:
        data = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)
    assert data["level"] == "INFO"
    assert data["logger"] == "worker"
    assert data["event"] == "stage done"
    assert data["user_id"] == 7
    assert data["voice_message_id"] == 11
    assert data["task_id"] == 22
    assert data["stage"] == "stt_done"
    assert data["duration_ms"] == 120
    assert data["request_id"] == "req-123"
    assert "timestamp" in data
