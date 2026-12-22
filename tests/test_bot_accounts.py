"""Тесты общего MAX-бота: регистрация, вход по ссылке и удаление."""

import re

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from config import settings
from max_integration import bot as bot_module
from max_integration.client import MaxAPIError, get_max_client
from max_integration.models import VoiceMessage
from tasks_app.models import Task
from users_app.models import User


class FakePool:
    def __init__(self) -> None:
        self.jobs: list[tuple] = []

    async def enqueue_job(self, name: str, *args) -> None:
        self.jobs.append((name, *args))


class FakeMaxClient:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.callbacks: list[tuple[str, str | None]] = []
        self.webhooks: list[dict] = []
        self.commands: list[dict] | None = None
        self.send_error: Exception | None = None

    async def send_message(
        self,
        bot_token: str,
        chat_id: str,
        text: str,
        buttons: list[list[dict]] | None = None,
        text_format: str | None = None,
    ) -> dict:
        self.messages.append(
            {
                "token": bot_token,
                "chat_id": chat_id,
                "text": text,
                "buttons": buttons,
                "format": text_format,
            }
        )
        if self.send_error is not None:
            raise self.send_error
        return {"message": {}}

    async def answer_callback(
        self,
        bot_token: str,
        callback_id: str,
        notification: str | None = None,
    ) -> bool:
        self.callbacks.append((callback_id, notification))
        return True

    async def set_webhook(
        self,
        bot_token: str,
        url: str,
        secret: str,
        update_types: list[str] | None = None,
    ) -> bool:
        self.webhooks.append(
            {
                "token": bot_token,
                "url": url,
                "secret": secret,
                "update_types": update_types,
            }
        )
        return True

    async def set_commands(self, bot_token: str, commands: list[dict]) -> bool:
        self.commands = commands
        return True


@pytest.fixture
def fake_max():
    from main import app

    fake = FakeMaxClient()
    app.dependency_overrides[get_max_client] = lambda: fake
    try:
        yield fake
    finally:
        app.dependency_overrides.pop(get_max_client, None)


@pytest.fixture
def global_bot(monkeypatch):
    monkeypatch.setattr(settings, "max_bot_token", "global-token")
    monkeypatch.setattr(settings, "max_webhook_secret", "global-secret")
    monkeypatch.setattr(settings, "max_webhook_base_url", "https://portal.test")


@pytest.fixture
def pool():
    from main import app

    fake = FakePool()
    app.state.arq_pool = fake
    try:
        yield fake
    finally:
        app.state.arq_pool = None


def _headers(secret: str | None = "global-secret") -> dict[str, str]:
    return {"X-Max-Bot-Api-Secret": secret} if secret is not None else {}


def _message_update(
    text: str | None = None,
    *,
    max_user_id: int = 4242,
    chat_id: int = 4242,
    mid: str = "m-1",
    attachments: list[dict] | None = None,
) -> dict:
    body: dict = {"mid": mid, "seq": 1, "text": text}
    if attachments:
        body["attachments"] = attachments
    return {
        "update_type": "message_created",
        "timestamp": 123,
        "message": {
            "sender": {"user_id": max_user_id, "is_bot": False},
            "recipient": {"chat_id": chat_id, "chat_type": "dialog"},
            "timestamp": 123,
            "body": body,
        },
    }


def _bot_started(
    max_user_id: int = 4242,
    chat_id: int = 4242,
    first_name: str | None = None,
    last_name: str | None = None,
) -> dict:
    user: dict = {"user_id": max_user_id, "is_bot": False}
    if first_name is not None:
        user["first_name"] = first_name
    if last_name is not None:
        user["last_name"] = last_name
    return {
        "update_type": "bot_started",
        "timestamp": 123,
        "chat_id": chat_id,
        "user": user,
    }


def _callback_update(
    payload: str,
    *,
    max_user_id: int = 4242,
    chat_id: int = 4242,
    callback_id: str = "cb-1",
) -> dict:
    return {
        "update_type": "message_callback",
        "timestamp": 123,
        "callback": {
            "timestamp": 123,
            "callback_id": callback_id,
            "payload": payload,
            "user": {"user_id": max_user_id, "is_bot": False},
        },
        "message": {
            "sender": {"user_id": 1, "is_bot": True},
            "recipient": {"chat_id": chat_id, "chat_type": "dialog"},
        },
    }


def _extract_link(text_buttons: list[list[dict]] | None) -> str:
    assert text_buttons, "кнопка-ссылка отсутствует"
    button = text_buttons[0][0]
    assert button["type"] == "link"
    return button["url"]


async def _count(db_engine, model) -> int:
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        return await session.scalar(select(func.count()).select_from(model))


async def test_global_webhook_requires_secret(client, fake_max, global_bot):
    response = await client.post("/webhooks/max", json=_bot_started())
    assert response.status_code == 403

    response = await client.post(
        "/webhooks/max", json=_bot_started(), headers=_headers("wrong")
    )
    assert response.status_code == 403
    assert fake_max.messages == []


async def test_global_webhook_404_when_not_configured(client, fake_max, monkeypatch):
    monkeypatch.setattr(settings, "max_bot_token", "")
    monkeypatch.setattr(settings, "max_webhook_secret", "")
    response = await client.post(
        "/webhooks/max", json=_bot_started(), headers=_headers("any")
    )
    assert response.status_code == 404


async def test_bot_started_creates_account_and_shows_credentials(
    client, fake_max, global_bot, db_engine
):
    response = await client.post(
        "/webhooks/max", json=_bot_started(), headers=_headers()
    )
    assert response.status_code == 200

    assert await _count(db_engine, User) == 1
    assert len(fake_max.messages) == 1
    message = fake_max.messages[0]
    assert message["token"] == "global-token"
    assert message["chat_id"] == "4242"
    assert "Логин: max4242" in message["text"]

    password_match = re.search(r"Пароль: (\S+)", message["text"])
    assert password_match is not None
    password = password_match.group(1)

    link = _extract_link(message["buttons"])
    assert link.startswith("https://portal.test/portal/enter?token=")
    assert "token=" in link

    # На каждом сообщении — полное меню, а не одна кнопка.
    flat = [button for row in message["buttons"] for button in row]
    texts = [button["text"] for button in flat]
    assert texts == [
        "Открыть портал",
        "Задачи",
        "Сбросить пароль",
        "Удалить аккаунт",
        "Дать пинка",
        "Дать совет",
        "О проекте",
        "Помощь",
    ]
    callbacks = {button["payload"] for button in flat if button["type"] == "callback"}
    assert callbacks == {
        "tasks",
        "reset_password",
        "delete",
        "stimul",
        "advice",
        "about",
        "help",
    }

    # Логин и пароль из чата работают для обычного входа.
    login = await client.post(
        "/auth/login",
        data={"username": "max4242", "password": password},
    )
    assert login.status_code == 200


async def test_bot_started_stores_display_name(client, fake_max, global_bot, db_engine):
    response = await client.post(
        "/webhooks/max",
        json=_bot_started(first_name="Станислав", last_name="Иванов"),
        headers=_headers(),
    )
    assert response.status_code == 200

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        user = await session.scalar(select(User))
        assert user.display_name == "Станислав Иванов"

    link = _extract_link(fake_max.messages[0]["buttons"])
    link_token = link.split("token=", 1)[1]
    exchanged = await client.post("/auth/portal-link", json={"token": link_token})
    access_token = exchanged.json()["access_token"]
    me = await client.get(
        "/auth/me", headers={"Authorization": f"Bearer {access_token}"}
    )
    assert me.json()["display_name"] == "Станислав Иванов"


async def test_repeat_start_does_not_create_second_account(
    client, fake_max, global_bot, db_engine
):
    await client.post(
        "/webhooks/max", json=_message_update("/start"), headers=_headers()
    )
    await client.post(
        "/webhooks/max",
        json=_message_update("/start", mid="m-2"),
        headers=_headers(),
    )

    assert await _count(db_engine, User) == 1
    second_text = fake_max.messages[1]["text"]
    assert "уже зарегистрированы" in second_text
    assert "Пароль:" not in second_text


async def test_portal_link_logs_into_account_and_is_not_api_token(
    client, fake_max, global_bot
):
    await client.post("/webhooks/max", json=_bot_started(), headers=_headers())
    link = _extract_link(fake_max.messages[0]["buttons"])
    link_token = link.split("token=", 1)[1]

    # Ссылка-токен не принимается как обычный Bearer.
    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {link_token}"})
    assert me.status_code == 401

    exchanged = await client.post("/auth/portal-link", json={"token": link_token})
    assert exchanged.status_code == 200
    access_token = exchanged.json()["access_token"]

    me = await client.get(
        "/auth/me", headers={"Authorization": f"Bearer {access_token}"}
    )
    assert me.status_code == 200
    assert me.json()["email"] == "max4242"


async def test_portal_link_rejects_invalid_token(client, fake_max):
    response = await client.post("/auth/portal-link", json={"token": "not-a-jwt"})
    assert response.status_code == 401


async def test_portal_link_exchange_is_not_blocked_by_register_limit(
    client, fake_max, global_bot
):
    """Ссылку можно открывать несколько раз: обмен не упирается в 5/час."""
    await client.post("/webhooks/max", json=_bot_started(), headers=_headers())
    link = _extract_link(fake_max.messages[0]["buttons"])
    link_token = link.split("token=", 1)[1]
    for _ in range(7):
        response = await client.post("/auth/portal-link", json={"token": link_token})
        assert response.status_code == 200


async def test_rate_limit_uses_real_ip_from_proxy(client, monkeypatch):
    """За Traefik все запросы идут с IP прокси — лимит должен быть по клиенту."""
    from main import _RATE_LIMITED_PATHS
    from services.ratelimit import RateRule

    monkeypatch.setitem(
        _RATE_LIMITED_PATHS,
        "/auth/portal-link",
        RateRule(prefix="rl:test_proxy", limit=2, window=60),
    )
    headers_a = {"X-Real-Ip": "203.0.113.10"}
    for _ in range(2):
        response = await client.post(
            "/auth/portal-link", json={"token": "bad"}, headers=headers_a
        )
        assert response.status_code == 401
    blocked = await client.post(
        "/auth/portal-link", json={"token": "bad"}, headers=headers_a
    )
    assert blocked.status_code == 429
    other = await client.post(
        "/auth/portal-link",
        json={"token": "bad"},
        headers={"X-Real-Ip": "203.0.113.11"},
    )
    assert other.status_code == 401


async def test_portal_enter_page_served(client, fake_max):
    response = await client.get("/portal/enter?token=abc")
    assert response.status_code == 200
    assert "/auth/portal-link" in response.text


async def test_root_redirects_to_login(client, fake_max):
    response = await client.get("/", follow_redirects=False)
    assert response.status_code in (302, 307)
    assert response.headers["location"] == "/login"


async def test_real_get_max_client_dependency_not_422(client, global_bot, monkeypatch):
    """Без override get_max_client не должен давать 422 из-за
    неаннотированного request (было в проде: MAX получал 422)."""
    import httpx

    from main import app

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {}})

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(app.state, "http_client", http_client, raising=False)
    try:
        response = await client.post(
            "/webhooks/max", json=_bot_started(), headers=_headers()
        )
    finally:
        await http_client.aclose()
    assert response.status_code == 200
    assert response.json() == {"ok": True}


async def test_delete_account_requires_confirmation_and_removes_data(
    client, fake_max, global_bot, db_engine
):
    await client.post("/webhooks/max", json=_bot_started(), headers=_headers())
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        user = await session.scalar(select(User))
        session.add(
            Task(
                user_id=user.id,
                title="Задача",
                source="text",
                status="open",
            )
        )
        session.add(
            VoiceMessage(
                user_id=user.id,
                max_message_id="vm-1",
                message_type="text",
                text_content="привет",
                chat_id="4242",
            )
        )
        await session.commit()

    # Команда /delete только спрашивает подтверждение.
    await client.post(
        "/webhooks/max", json=_message_update("/delete"), headers=_headers()
    )
    confirm_buttons = fake_max.messages[-1]["buttons"]
    payloads = [row[0]["payload"] for row in confirm_buttons]
    assert payloads == ["delete_confirm", "delete_cancel"]
    assert await _count(db_engine, User) == 1

    # Отмена ничего не удаляет.
    await client.post(
        "/webhooks/max",
        json=_callback_update("delete_cancel"),
        headers=_headers(),
    )
    assert await _count(db_engine, User) == 1

    # Подтверждение удаляет аккаунт, задачи и сообщения.
    await client.post(
        "/webhooks/max",
        json=_callback_update("delete_confirm", callback_id="cb-2"),
        headers=_headers(),
    )
    assert await _count(db_engine, User) == 0
    assert await _count(db_engine, Task) == 0
    assert await _count(db_engine, VoiceMessage) == 0
    assert fake_max.callbacks == [("cb-1", "Готово"), ("cb-2", "Готово")]
    assert "удалены" in fake_max.messages[-1]["text"]

    # После удаления можно зарегистрироваться заново.
    await client.post(
        "/webhooks/max",
        json=_message_update("/start", mid="m-after-delete"),
        headers=_headers(),
    )
    assert await _count(db_engine, User) == 1
    assert "Аккаунт создан" in fake_max.messages[-1]["text"]


async def test_text_without_registration_asks_for_start(
    client, fake_max, global_bot, db_engine, pool
):
    await client.post(
        "/webhooks/max",
        json=_message_update("сделай задачу"),
        headers=_headers(),
    )
    assert await _count(db_engine, User) == 0
    assert "напишите /start" in fake_max.messages[-1]["text"]
    assert pool.jobs == []


async def test_voice_from_registered_user_enqueued(
    client, fake_max, global_bot, db_engine, pool
):
    await client.post("/webhooks/max", json=_bot_started(), headers=_headers())
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        user = await session.scalar(select(User))

    update = _message_update(
        attachments=[
            {
                "type": "audio",
                "payload": {"token": "tok-1", "url": "https://files.max/1"},
            }
        ],
        mid="voice-1",
    )
    response = await client.post("/webhooks/max", json=update, headers=_headers())
    assert response.status_code == 200
    assert len(pool.jobs) == 1
    assert pool.jobs[0][0] == "process_voice"
    assert pool.jobs[0][1] == 1

    async with factory() as session:
        voice = await session.scalar(select(VoiceMessage))
    assert voice is not None
    assert voice.user_id == user.id
    assert voice.file_url == "https://files.max/1"


async def test_send_error_does_not_fail_webhook(
    client, fake_max, global_bot, db_engine
):
    fake_max.send_error = MaxAPIError("boom")
    response = await client.post(
        "/webhooks/max", json=_bot_started(), headers=_headers()
    )
    assert response.status_code == 200
    assert await _count(db_engine, User) == 1


async def test_group_chat_message_ignored(client, fake_max, global_bot, db_engine):
    update = _message_update("/start", chat_id=-100)
    update["message"]["recipient"]["chat_type"] = "chat"
    await client.post("/webhooks/max", json=update, headers=_headers())
    assert await _count(db_engine, User) == 0
    assert fake_max.messages == []


async def test_reset_password_changes_login_password(client, fake_max, global_bot):
    await client.post("/webhooks/max", json=_bot_started(), headers=_headers())
    old_password = re.search(r"Пароль: (\S+)", fake_max.messages[0]["text"]).group(1)

    await client.post(
        "/webhooks/max",
        json=_message_update("/reset_password", mid="m-reset"),
        headers=_headers(),
    )
    new_password = re.search(
        r"Новый пароль: (\S+)", fake_max.messages[-1]["text"]
    ).group(1)
    assert new_password != old_password
    # Меню кнопок остаётся только у /start, у ответа на сброс пароля кнопок нет.
    assert fake_max.messages[-1]["buttons"] is None

    old_login = await client.post(
        "/auth/login",
        data={"username": "max4242", "password": old_password},
    )
    assert old_login.status_code == 401

    new_login = await client.post(
        "/auth/login",
        data={"username": "max4242", "password": new_password},
    )
    assert new_login.status_code == 200


async def test_callback_help_has_no_buttons_and_portal_shows_link(
    client, fake_max, global_bot
):
    await client.post("/webhooks/max", json=_bot_started(), headers=_headers())
    await client.post(
        "/webhooks/max",
        json=_callback_update("help", callback_id="cb-help"),
        headers=_headers(),
    )
    help_message = fake_max.messages[-1]
    assert "Что я умею" in help_message["text"]
    # Меню не дублируется под каждым сообщением — только у /start.
    assert help_message["buttons"] is None

    await client.post(
        "/webhooks/max",
        json=_callback_update("portal", callback_id="cb-portal"),
        headers=_headers(),
    )
    portal_message = fake_max.messages[-1]
    link = _extract_link(portal_message["buttons"])
    assert link.startswith("https://portal.test/portal/enter?token=")
    flat = [button for row in portal_message["buttons"] for button in row]
    assert [button["text"] for button in flat] == ["Открыть портал"]


async def test_account_and_portal_commands_show_single_link_button(
    client, fake_max, global_bot
):
    await client.post("/webhooks/max", json=_bot_started(), headers=_headers())
    await client.post(
        "/webhooks/max",
        json=_message_update("/account", mid="m-account"),
        headers=_headers(),
    )
    account_message = fake_max.messages[-1]
    link = _extract_link(account_message["buttons"])
    assert link.startswith("https://portal.test/portal/enter?token=")
    flat = [button for row in account_message["buttons"] for button in row]
    assert [button["text"] for button in flat] == ["Открыть портал"]

    await client.post(
        "/webhooks/max",
        json=_message_update("/portal", mid="m-portal"),
        headers=_headers(),
    )
    portal_message = fake_max.messages[-1]
    link = _extract_link(portal_message["buttons"])
    assert link.startswith("https://portal.test/portal/enter?token=")


async def test_stimul_command_and_callback_send_motivation(
    client, fake_max, global_bot, db_engine
):
    await client.post(
        "/webhooks/max",
        json=_bot_started(first_name="Станислав"),
        headers=_headers(),
    )
    await client.post(
        "/webhooks/max",
        json=_message_update("/stimul", mid="m-stimul"),
        headers=_headers(),
    )
    message = fake_max.messages[-1]
    assert message["buttons"] is None
    assert "Станислав" in message["text"]
    assert "пустота" in message["text"]
    assert "Задач — ноль" in message["text"]

    await client.post(
        "/webhooks/max",
        json=_callback_update("stimul", callback_id="cb-stimul"),
        headers=_headers(),
    )
    callback_message = fake_max.messages[-1]
    assert callback_message["buttons"] is None
    assert "Задач — ноль" in callback_message["text"]


async def test_advice_command_and_callback_send_advice(
    client, fake_max, global_bot, db_engine
):
    await client.post(
        "/webhooks/max",
        json=_bot_started(first_name="Станислав"),
        headers=_headers(),
    )
    await client.post(
        "/webhooks/max",
        json=_message_update("/advice", mid="m-advice"),
        headers=_headers(),
    )
    message = fake_max.messages[-1]
    assert message["buttons"] is None
    assert "Станислав" in message["text"]
    assert "3–5 конкретных дел" in message["text"]

    await client.post(
        "/webhooks/max",
        json=_callback_update("advice", callback_id="cb-advice"),
        headers=_headers(),
    )
    callback_message = fake_max.messages[-1]
    assert callback_message["buttons"] is None
    assert "3–5 конкретных дел" in callback_message["text"]


async def test_tasks_command_and_callback_send_open_tasks_sorted(
    client, fake_max, global_bot, db_engine
):
    from datetime import UTC, datetime

    await client.post("/webhooks/max", json=_bot_started(), headers=_headers())
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        user = await session.scalar(select(User))
        session.add_all(
            [
                Task(
                    user_id=user.id,
                    title="Поздняя задача",
                    description="Описание поздней",
                    status="open",
                    source="text",
                    due_at=datetime(2026, 12, 20, 15, 30, tzinfo=UTC),
                ),
                Task(
                    user_id=user.id,
                    title="Ранняя задача",
                    description="Описание ранней",
                    status="open",
                    source="text",
                    due_at=datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
                ),
                Task(
                    user_id=user.id,
                    title="Без срока",
                    status="open",
                    source="text",
                ),
                Task(
                    user_id=user.id,
                    title="Выполненная",
                    status="done",
                    source="text",
                ),
                Task(
                    user_id=user.id,
                    title="Расход: 3500 RUB",
                    status="open",
                    source="voice",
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

    await client.post(
        "/webhooks/max",
        json=_message_update("/tasks", mid="m-tasks"),
        headers=_headers(),
    )
    message = fake_max.messages[-1]
    assert message["buttons"] is None
    text = message["text"]
    assert "Актуальные задачи (3)" in text
    assert "10.12.2026 09:00 — Ранняя задача: Описание ранней" in text
    assert "20.12.2026 15:30 — Поздняя задача: Описание поздней" in text
    assert "без срока — Без срока" in text
    assert text.index("Ранняя задача") < text.index("Поздняя задача")
    assert "Выполненная" not in text
    assert "Расход: 3500 RUB" not in text

    await client.post(
        "/webhooks/max",
        json=_callback_update("tasks", callback_id="cb-tasks"),
        headers=_headers(),
    )
    callback_message = fake_max.messages[-1]
    assert callback_message["buttons"] is None
    assert "Ранняя задача" in callback_message["text"]


async def test_about_command_and_callback_tell_about_project(
    client, fake_max, global_bot
):
    await client.post("/webhooks/max", json=_bot_started(), headers=_headers())
    await client.post(
        "/webhooks/max",
        json=_message_update("/about", mid="m-about"),
        headers=_headers(),
    )
    message = fake_max.messages[-1]
    assert message["buttons"] is None
    assert message["format"] == "markdown"
    text = message["text"]
    assert "Задачи" in text
    assert "Финансы" in text
    assert "чек" in text
    assert "перевод" in text
    assert "CRM" in text
    assert "https://t.me/pysupport_bot" in text

    await client.post(
        "/webhooks/max",
        json=_callback_update("about", callback_id="cb-about"),
        headers=_headers(),
    )
    callback_message = fake_max.messages[-1]
    assert callback_message["buttons"] is None
    assert "Слово в дело" in callback_message["text"]


async def test_setup_global_bot_registers_webhook_and_menu(fake_max, global_bot):
    await bot_module.setup_global_bot(fake_max)

    assert len(fake_max.webhooks) == 1
    webhook = fake_max.webhooks[0]
    assert webhook["token"] == "global-token"
    assert webhook["url"] == "https://portal.test/webhooks/max"
    assert webhook["secret"] == "global-secret"
    assert set(webhook["update_types"]) == {
        "message_created",
        "bot_started",
        "message_callback",
    }

    assert fake_max.commands is not None
    names = [command["name"] for command in fake_max.commands]
    assert {
        "start",
        "portal",
        "tasks",
        "about",
        "delete",
        "stimul",
        "advice",
    } <= set(names)
    assert "account" not in names
    assert len(names) <= 32


async def test_setup_global_bot_disabled_without_token(fake_max, monkeypatch):
    monkeypatch.setattr(settings, "max_bot_token", "")
    await bot_module.setup_global_bot(fake_max)
    assert fake_max.webhooks == []
    assert fake_max.commands is None


async def test_worker_uses_global_token_for_max_account(db_engine):
    from worker import _resolve_bot_token

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        user = User(
            email="max777",
            hashed_password="hash",
            max_user_id="777",
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        settings.max_bot_token = "global-token"
        try:
            token = await _resolve_bot_token(session, user.id)
        finally:
            settings.max_bot_token = ""
    assert token == "global-token"
