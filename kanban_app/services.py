from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from kanban_app import repository
from kanban_app.models import (
    DEFAULT_KANBAN_COLUMNS,
    KANBAN_COLUMN_KEYS,
    KanbanCard,
)
from kanban_app.schemas import (
    KanbanCardCreate,
    KanbanCardUpdate,
    KanbanColumnsUpdate,
)
from users_app.models import User


def _check_column(column: str) -> str:
    if column not in KANBAN_COLUMN_KEYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown column: {column}",
        )
    return column


def board_columns(user: User) -> list[dict[str, str]]:
    """Названия колонок: пользовательские из users.kanban_columns или дефолт."""
    saved = user.kanban_columns if isinstance(user.kanban_columns, dict) else {}
    columns: list[dict[str, str]] = []
    for key in KANBAN_COLUMN_KEYS:
        title = saved.get(key)
        if not isinstance(title, str) or not title.strip():
            title = DEFAULT_KANBAN_COLUMNS[key]
        columns.append({"key": key, "title": title.strip()})
    return columns


async def list_cards(session: AsyncSession, user_id: int) -> list[KanbanCard]:
    return await repository.list_cards(session, user_id)


async def create_card(
    session: AsyncSession, user_id: int, payload: KanbanCardCreate
) -> KanbanCard:
    column = _check_column(payload.column or "backlog")
    existing = await repository.list_column_cards(session, user_id, column)
    return await repository.create(
        session,
        user_id,
        title=payload.title,
        description=payload.description,
        column=column,
        position=len(existing),
    )


async def update_card(
    session: AsyncSession,
    user_id: int,
    card_id: int,
    payload: KanbanCardUpdate,
) -> KanbanCard:
    card = await repository.get_card(session, user_id, card_id)
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Kanban card not found",
        )
    values = payload.model_dump(exclude_unset=True)
    if "title" in values and values["title"] is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="title must not be null",
        )
    if "column" in values:
        if values["column"] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="column must not be null",
            )
        _check_column(values["column"])
    column_changed = values.get("column", card.column) != card.column
    position_changed = "position" in values and values["position"] is not None
    moving = column_changed or position_changed
    if not moving:
        if not values:
            return card
        return await repository.update(session, card, values)

    target_column = values.pop("column", card.column)
    target_position = values.pop("position", None)
    for key, value in values.items():
        setattr(card, key, value)
    old_column = card.column

    siblings = await repository.list_column_cards(
        session, user_id, target_column, exclude_id=card.id
    )
    if target_position is None:
        insert_at = len(siblings)
    else:
        insert_at = min(max(target_position, 0), len(siblings))
    siblings.insert(insert_at, card)
    card.column = target_column
    for index, sibling in enumerate(siblings):
        sibling.position = index

    if old_column != target_column:
        old_siblings = await repository.list_column_cards(
            session, user_id, old_column, exclude_id=card.id
        )
        for index, sibling in enumerate(old_siblings):
            sibling.position = index

    await session.commit()
    await session.refresh(card)
    return card


async def delete_card(session: AsyncSession, user_id: int, card_id: int) -> None:
    card = await repository.get_card(session, user_id, card_id)
    if card is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Kanban card not found",
        )
    column = card.column
    await repository.delete(session, card)
    remaining = await repository.list_column_cards(session, user_id, column)
    for index, sibling in enumerate(remaining):
        if sibling.position != index:
            sibling.position = index
    await session.commit()


async def update_columns(
    session: AsyncSession, user: User, payload: KanbanColumnsUpdate
) -> list[dict[str, str]]:
    user.kanban_columns = {
        "backlog": payload.backlog,
        "in_progress": payload.in_progress,
        "review": payload.review,
        "done": payload.done,
    }
    await session.commit()
    await session.refresh(user)
    return board_columns(user)
