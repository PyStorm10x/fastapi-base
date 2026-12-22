from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from kanban_app.models import KanbanCard


async def list_cards(session: AsyncSession, user_id: int) -> list[KanbanCard]:
    result = await session.execute(
        select(KanbanCard)
        .where(KanbanCard.user_id == user_id)
        .order_by(KanbanCard.position.asc(), KanbanCard.id.asc())
    )
    return list(result.scalars().all())


async def list_column_cards(
    session: AsyncSession,
    user_id: int,
    column: str,
    exclude_id: int | None = None,
) -> list[KanbanCard]:
    conditions = [KanbanCard.user_id == user_id, KanbanCard.column == column]
    if exclude_id is not None:
        conditions.append(KanbanCard.id != exclude_id)
    result = await session.execute(
        select(KanbanCard)
        .where(*conditions)
        .order_by(KanbanCard.position.asc(), KanbanCard.id.asc())
    )
    return list(result.scalars().all())


async def get_card(
    session: AsyncSession, user_id: int, card_id: int
) -> KanbanCard | None:
    result = await session.execute(
        select(KanbanCard).where(
            KanbanCard.id == card_id,
            KanbanCard.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def create(
    session: AsyncSession,
    user_id: int,
    *,
    title: str,
    description: str | None,
    column: str,
    position: int,
) -> KanbanCard:
    card = KanbanCard(
        user_id=user_id,
        title=title,
        description=description,
        column=column,
        position=position,
    )
    session.add(card)
    await session.commit()
    await session.refresh(card)
    return card


async def update(session: AsyncSession, card: KanbanCard, values: dict) -> KanbanCard:
    for key, value in values.items():
        setattr(card, key, value)
    await session.commit()
    await session.refresh(card)
    return card


async def delete(session: AsyncSession, card: KanbanCard) -> None:
    await session.delete(card)
    await session.commit()
