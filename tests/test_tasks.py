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


async def test_delete_finance_item_updates_and_removes_task(client, db_engine):
    from tasks_app.models import Task

    headers = await _auth_headers(client, "finance-del@example.com")
    me = await client.get("/auth/me", headers=headers)
    user_id = me.json()["id"]

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            Task(
                user_id=user_id,
                title="Финансы: 2 операции",
                template_type="finance",
                source="voice",
                extracted_data={
                    "items": [
                        {
                            "entry_type": "expense",
                            "amount": 3500,
                            "currency": "RUB",
                        },
                        {
                            "entry_type": "income",
                            "amount": 50000,
                            "currency": "RUB",
                        },
                    ]
                },
            )
        )
        await session.commit()

    listed = await client.get("/tasks", headers=headers)
    task_id = listed.json()["items"][0]["id"]

    first = await client.delete(f"/tasks/{task_id}/finance/0", headers=headers)
    assert first.status_code == 200
    data = first.json()
    assert data["title"] == "Доход: 50000 RUB"
    assert len(data["extracted_data"]["items"]) == 1
    assert data["extracted_data"]["items"][0]["entry_type"] == "income"

    # Удаление последней операции удаляет задачу целиком.
    second = await client.delete(f"/tasks/{task_id}/finance/0", headers=headers)
    assert second.status_code == 200
    assert second.json() is None
    fetched = await client.get(f"/tasks/{task_id}", headers=headers)
    assert fetched.status_code == 404


async def test_delete_finance_item_validation_and_isolation(client, db_engine):
    from tasks_app.models import Task

    headers_a = await _auth_headers(client, "finance-a@example.com")
    headers_b = await _auth_headers(client, "finance-b@example.com")
    me = await client.get("/auth/me", headers=headers_a)
    user_id = me.json()["id"]

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            Task(
                user_id=user_id,
                title="Финансы: 1 операция",
                template_type="finance",
                source="voice",
                extracted_data={
                    "items": [
                        {
                            "entry_type": "expense",
                            "amount": 100,
                            "currency": "RUB",
                        }
                    ]
                },
            )
        )
        await session.commit()

    listed = await client.get("/tasks", headers=headers_a)
    task_id = listed.json()["items"][0]["id"]

    bad_index = await client.delete(f"/tasks/{task_id}/finance/5", headers=headers_a)
    assert bad_index.status_code == 404

    foreign = await client.delete(f"/tasks/{task_id}/finance/0", headers=headers_b)
    assert foreign.status_code == 404

    still_there = await client.get(f"/tasks/{task_id}", headers=headers_a)
    assert still_there.status_code == 200


async def test_delete_finance_item_keeps_task_with_task_finance(client, db_engine):
    from tasks_app.models import Task

    headers = await _auth_headers(client, "finance-mixed@example.com")
    me = await client.get("/auth/me", headers=headers)
    user_id = me.json()["id"]

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            Task(
                user_id=user_id,
                title="Оплатить материалы",
                description="Съездить в Леруа",
                template_type="task_finance",
                source="voice",
                extracted_data={
                    "title": "Оплатить материалы",
                    "items": [
                        {
                            "entry_type": "expense",
                            "amount": 3500,
                            "currency": "RUB",
                        }
                    ],
                },
            )
        )
        await session.commit()

    listed = await client.get("/tasks", headers=headers)
    task_id = listed.json()["items"][0]["id"]

    response = await client.delete(f"/tasks/{task_id}/finance/0", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == task_id
    assert data["title"] == "Оплатить материалы"
    assert data["extracted_data"]["items"] == []

    fetched = await client.get(f"/tasks/{task_id}", headers=headers)
    assert fetched.status_code == 200


async def test_update_finance_item_updates_fields_and_title(client, db_engine):
    from tasks_app.models import Task

    headers = await _auth_headers(client, "finance-edit@example.com")
    me = await client.get("/auth/me", headers=headers)
    user_id = me.json()["id"]

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            Task(
                user_id=user_id,
                title="Расход: 3500 RUB",
                template_type="finance",
                source="voice",
                extracted_data={
                    "items": [
                        {
                            "entry_type": "expense",
                            "amount": 3500,
                            "currency": "RUB",
                            "category": "Материалы",
                            "vendor": "Леруа",
                        }
                    ],
                    "raw_notes": "чек",
                },
            )
        )
        await session.commit()

    listed = await client.get("/tasks", headers=headers)
    task_id = listed.json()["items"][0]["id"]

    response = await client.patch(
        f"/tasks/{task_id}/finance/0",
        headers=headers,
        json={
            "amount": 4200.5,
            "category": "Инструменты",
            "vendor": "Петрович",
            "payment_method": "card",
            "description": "Шурупы и дюбели",
            "occurred_at": "2026-12-20T10:00:00Z",
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["title"] == "Расход: 4200.5 RUB"
    assert "Петрович" in data["description"]
    assert "Инструменты" in data["description"]
    item = data["extracted_data"]["items"][0]
    assert item["amount"] == 4200.5
    assert item["category"] == "Инструменты"
    assert item["vendor"] == "Петрович"
    assert item["payment_method"] == "card"
    assert item["description"] == "Шурупы и дюбели"
    assert item["occurred_at"].startswith("2026-12-20T10:00:00")
    assert data["extracted_data"]["raw_notes"] == "чек"


async def test_update_finance_item_validation_and_isolation(client, db_engine):
    from tasks_app.models import Task

    headers_a = await _auth_headers(client, "finance-edit-a@example.com")
    headers_b = await _auth_headers(client, "finance-edit-b@example.com")
    me = await client.get("/auth/me", headers=headers_a)
    user_id = me.json()["id"]

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            Task(
                user_id=user_id,
                title="Оплатить материалы",
                template_type="task_finance",
                source="voice",
                extracted_data={
                    "title": "Оплатить материалы",
                    "items": [
                        {
                            "entry_type": "expense",
                            "amount": 3500,
                            "currency": "RUB",
                        }
                    ],
                },
            )
        )
        await session.commit()

    listed = await client.get("/tasks", headers=headers_a)
    task_id = listed.json()["items"][0]["id"]

    updated = await client.patch(
        f"/tasks/{task_id}/finance/0",
        headers=headers_a,
        json={"amount": 100, "entry_type": "income"},
    )
    assert updated.status_code == 200
    data = updated.json()
    # Объединённая задача сохраняет свой заголовок.
    assert data["title"] == "Оплатить материалы"
    assert data["extracted_data"]["items"][0]["entry_type"] == "income"

    bad_amount = await client.patch(
        f"/tasks/{task_id}/finance/0",
        headers=headers_a,
        json={"amount": -5},
    )
    assert bad_amount.status_code == 422

    bad_type = await client.patch(
        f"/tasks/{task_id}/finance/0",
        headers=headers_a,
        json={"entry_type": "other"},
    )
    assert bad_type.status_code == 422

    bad_index = await client.patch(
        f"/tasks/{task_id}/finance/5",
        headers=headers_a,
        json={"amount": 10},
    )
    assert bad_index.status_code == 404

    foreign = await client.patch(
        f"/tasks/{task_id}/finance/0",
        headers=headers_b,
        json={"amount": 10},
    )
    assert foreign.status_code == 404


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
