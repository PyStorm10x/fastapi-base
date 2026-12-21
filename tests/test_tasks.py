import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import tasks_app.models  # noqa: F401
import users_app.models  # noqa: F401
from auth import create_access_token
from database import get_async_session
from main import app
from shared import Base


async def _register(client, email: str, password: str = "secret123"):
    return await client.post(
        "/auth/register", json={"email": email, "password": password}
    )


async def _auth_headers(client, email: str) -> dict[str, str]:
    await _register(client, email)
    login = await client.post(
        "/auth/login", data={"username": email, "password": "secret123"}
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def _create_task(client, headers, title: str = "Задача"):
    return await client.post(
        "/tasks", json={"title": title, "source": "text"}, headers=headers
    )


async def test_crud_task(client):
    headers = await _auth_headers(client, "crud@example.com")

    created = await _create_task(client, headers, "Позвонить Ивану")
    assert created.status_code == 201
    task = created.json()
    task_id = task["id"]
    assert task["title"] == "Позвонить Ивану"
    assert task["status"] == "open"

    listed = await client.get("/tasks", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert listed.json()["items"][0]["id"] == task_id

    fetched = await client.get(f"/tasks/{task_id}", headers=headers)
    assert fetched.status_code == 200

    patched = await client.patch(
        f"/tasks/{task_id}", json={"title": "Новое имя"}, headers=headers
    )
    assert patched.status_code == 200
    assert patched.json()["title"] == "Новое имя"

    deleted = await client.delete(f"/tasks/{task_id}", headers=headers)
    assert deleted.status_code == 204

    # Удаление физическое: задачи больше нет ни в списке, ни по id.
    fetched_after = await client.get(f"/tasks/{task_id}", headers=headers)
    assert fetched_after.status_code == 404
    listed_after = await client.get("/tasks", headers=headers)
    assert listed_after.json()["total"] == 0


async def test_user_a_cannot_see_user_b_tasks(client):
    headers_a = await _auth_headers(client, "a@example.com")
    headers_b = await _auth_headers(client, "b@example.com")

    created = await _create_task(client, headers_b, "Задача B")
    task_id = created.json()["id"]

    listed = await client.get("/tasks", headers=headers_a)
    assert listed.json()["total"] == 0

    fetched = await client.get(f"/tasks/{task_id}", headers=headers_a)
    assert fetched.status_code == 404


async def test_user_a_cannot_modify_user_b_task(client):
    headers_a = await _auth_headers(client, "a2@example.com")
    headers_b = await _auth_headers(client, "b2@example.com")

    created = await _create_task(client, headers_b, "Чужая задача")
    task_id = created.json()["id"]

    patched = await client.patch(
        f"/tasks/{task_id}", json={"title": "Хак"}, headers=headers_a
    )
    assert patched.status_code == 404

    deleted = await client.delete(f"/tasks/{task_id}", headers=headers_a)
    assert deleted.status_code == 404


async def test_delete_removes_task_physically(client):
    headers = await _auth_headers(client, "delete@example.com")
    created = await _create_task(client, headers, "Удаляемая")
    task_id = created.json()["id"]

    deleted = await client.delete(f"/tasks/{task_id}", headers=headers)
    assert deleted.status_code == 204

    fetched = await client.get(f"/tasks/{task_id}", headers=headers)
    assert fetched.status_code == 404
    listed = await client.get("/tasks", headers=headers)
    assert listed.json()["total"] == 0
    # В архиве/статусе cancelled задача не остаётся.
    cancelled = await client.get("/tasks?status=cancelled", headers=headers)
    assert cancelled.json()["total"] == 0


@pytest.fixture
def ws_env(tmp_path):
    db_file = tmp_path / "ws_test.db"
    url = f"sqlite+aiosqlite:///{db_file}"

    async def _setup():
        engine = create_async_engine(url, poolclass=NullPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(_setup())

    engine = create_async_engine(url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async def override_get_async_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_async_session] = override_get_async_session
    test_client = TestClient(app)
    try:
        yield test_client
    finally:
        app.dependency_overrides.clear()


def test_websocket_receives_task_created(ws_env):
    client = ws_env
    token = create_access_token("1", 60)
    client.post(
        "/auth/register",
        json={"email": "ws@example.com", "password": "secret123"},
    )
    with client.websocket_connect(f"/ws/tasks?token={token}") as ws:
        create_resp = client.post(
            "/tasks",
            json={"title": "Голосовая задача", "source": "text"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert create_resp.status_code == 201
        message = ws.receive_json()
        assert message["event"] == "task_created"
        assert message["data"]["title"] == "Голосовая задача"


class _FakeWebSocket:
    def __init__(self) -> None:
        self.messages: list[dict] = []

    async def accept(self) -> None:
        return None

    async def send_json(self, message: dict) -> None:
        self.messages.append(message)


async def test_websocket_isolated_between_users():
    from tasks_app.websocket import ConnectionManager

    manager = ConnectionManager()
    ws_a = _FakeWebSocket()
    ws_b = _FakeWebSocket()
    await manager.connect(1, ws_a)
    await manager.connect(2, ws_b)

    await manager.publish_local(1, "task_created", {"id": 10})

    assert len(ws_a.messages) == 1
    assert ws_a.messages[0]["event"] == "task_created"
    assert ws_b.messages == []
