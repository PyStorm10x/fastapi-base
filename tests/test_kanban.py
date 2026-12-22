"""Тесты канбан-доски: карточки, колонки, перемещение и изоляция."""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from kanban_app.models import KanbanCard
from users_app.models import User


async def _auth_headers(client, email: str) -> dict[str, str]:
    await client.post("/auth/register", json={"email": email, "password": "secret123"})
    login = await client.post(
        "/auth/login", data={"username": email, "password": "secret123"}
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def test_kanban_requires_auth(client):
    assert (await client.get("/kanban")).status_code == 401
    assert (
        await client.post("/kanban/cards", json={"title": "Карточка"})
    ).status_code == 401


async def test_kanban_board_default_columns_and_card_crud(client):
    headers = await _auth_headers(client, "kanban-crud@example.com")

    board = await client.get("/kanban", headers=headers)
    assert board.status_code == 200
    data = board.json()
    assert [col["key"] for col in data["columns"]] == [
        "backlog",
        "in_progress",
        "review",
        "done",
    ]
    assert data["columns"][0]["title"] == "Бэклог"
    assert data["cards"] == []

    created = await client.post(
        "/kanban/cards",
        headers=headers,
        json={"title": "Первая карточка", "description": "Детали"},
    )
    assert created.status_code == 201
    first = created.json()
    assert first["column"] == "backlog"
    assert first["position"] == 0
    assert first["title"] == "Первая карточка"

    second = await client.post(
        "/kanban/cards",
        headers=headers,
        json={"title": "Вторая карточка"},
    )
    assert second.status_code == 201
    assert second.json()["position"] == 1

    # Редактирование заголовка не переставляет карточку в конец колонки.
    renamed = await client.patch(
        f"/kanban/cards/{first['id']}",
        headers=headers,
        json={"title": "Первая (обновлено)", "description": "Новое описание"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Первая (обновлено)"
    assert renamed.json()["position"] == 0

    # Перемещение во вторую колонку.
    moved = await client.patch(
        f"/kanban/cards/{first['id']}",
        headers=headers,
        json={"column": "in_progress"},
    )
    assert moved.status_code == 200
    assert moved.json()["column"] == "in_progress"
    assert moved.json()["position"] == 0

    # Вставка в начало колонки перед существующей карточкой.
    third = await client.post(
        "/kanban/cards",
        headers=headers,
        json={"title": "Третья", "column": "in_progress"},
    )
    assert third.status_code == 201
    assert third.json()["position"] == 1
    reordered = await client.patch(
        f"/kanban/cards/{third.json()['id']}",
        headers=headers,
        json={"position": 0},
    )
    assert reordered.status_code == 200
    assert reordered.json()["position"] == 0

    listed = await client.get("/kanban", headers=headers)
    cards = listed.json()["cards"]
    in_progress = sorted(
        [card for card in cards if card["column"] == "in_progress"],
        key=lambda card: card["position"],
    )
    assert [card["title"] for card in in_progress] == [
        "Третья",
        "Первая (обновлено)",
    ]

    deleted = await client.delete(
        f"/kanban/cards/{second.json()['id']}", headers=headers
    )
    assert deleted.status_code == 204
    listed_after = await client.get("/kanban", headers=headers)
    assert len(listed_after.json()["cards"]) == 2


async def test_kanban_columns_are_renamable(client):
    headers = await _auth_headers(client, "kanban-cols@example.com")

    updated = await client.put(
        "/kanban/columns",
        headers=headers,
        json={
            "backlog": "Идеи",
            "in_progress": "Делаю",
            "review": "Проверка",
            "done": "Готово!",
        },
    )
    assert updated.status_code == 200
    assert [col["title"] for col in updated.json()["columns"]] == [
        "Идеи",
        "Делаю",
        "Проверка",
        "Готово!",
    ]

    board = await client.get("/kanban", headers=headers)
    assert board.json()["columns"][0]["title"] == "Идеи"

    empty = await client.put(
        "/kanban/columns",
        headers=headers,
        json={
            "backlog": "   ",
            "in_progress": "Делаю",
            "review": "Проверка",
            "done": "Готово",
        },
    )
    assert empty.status_code == 422


async def test_kanban_validation_and_isolation(client):
    headers_a = await _auth_headers(client, "kanban-a@example.com")
    headers_b = await _auth_headers(client, "kanban-b@example.com")

    bad_column = await client.post(
        "/kanban/cards",
        headers=headers_a,
        json={"title": "Карточка", "column": "nowhere"},
    )
    assert bad_column.status_code == 422

    created = await client.post(
        "/kanban/cards",
        headers=headers_a,
        json={"title": "Только A"},
    )
    card_id = created.json()["id"]

    board_b = await client.get("/kanban", headers=headers_b)
    assert board_b.json()["cards"] == []

    foreign_patch = await client.patch(
        f"/kanban/cards/{card_id}",
        headers=headers_b,
        json={"title": "Взлом"},
    )
    assert foreign_patch.status_code == 404
    foreign_delete = await client.delete(f"/kanban/cards/{card_id}", headers=headers_b)
    assert foreign_delete.status_code == 404

    bad_move = await client.patch(
        f"/kanban/cards/{card_id}",
        headers=headers_a,
        json={"column": "nowhere"},
    )
    assert bad_move.status_code == 422

    null_title = await client.patch(
        f"/kanban/cards/{card_id}",
        headers=headers_a,
        json={"title": None},
    )
    assert null_title.status_code == 422


async def test_delete_account_removes_kanban_cards(client, db_engine):
    from max_integration.accounts import delete_account

    headers = await _auth_headers(client, "kanban-delete@example.com")
    created = await client.post(
        "/kanban/cards", headers=headers, json={"title": "Удалится"}
    )
    assert created.status_code == 201

    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        user = await session.scalar(
            select(User).where(User.email == "kanban-delete@example.com")
        )
        assert user is not None
        await delete_account(session, user)

    async with factory() as session:
        count = await session.scalar(select(func.count()).select_from(KanbanCard))
        assert count == 0
