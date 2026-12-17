from sqlalchemy import select, func

from sqlalchemy.ext.asyncio import AsyncSession

from .models import Opinion


async def get_all(session: AsyncSession) -> list[Opinion]:
    result = await session.execute(select(Opinion))
    return list(result.scalars().all())


async def get_by_id(session: AsyncSession, opinion_id: int) -> Opinion | None:
    result = await session.execute(select(Opinion).where(Opinion.id == opinion_id))
    return result.scalars().first()


async def get_random(session: AsyncSession) -> Opinion | None:
    result = await session.execute(select(Opinion).order_by(func.random()).limit(1))
    return result.scalars().first()


async def create(session: AsyncSession, **fields) -> Opinion:
    opinion = Opinion(**fields)
    session.add(opinion)
    await session.commit()
    return opinion


async def update(session: AsyncSession, opinion: Opinion, **fields) -> Opinion:
    for name, value in fields.items():
        setattr(opinion, name, value)
    await session.commit()
    return opinion


async def delete(session: AsyncSession, opinion: Opinion) -> None:
    await session.delete(opinion)
    await session.commit()