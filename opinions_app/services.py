from fastapi import HTTPException

from sqlalchemy.ext.asyncio import AsyncSession

from . import repository
from .models import Opinion


async def get_opinion_or_404(session: AsyncSession, opinion_id: int) -> Opinion:
    opinion = await repository.get_by_id(session, opinion_id)
    if opinion is None:
        raise HTTPException(status_code=404, detail="Мнение не найдено")
    return opinion


async def create_opinion(session: AsyncSession, title: str, text: str, source: str | None, added_by: str | None) -> Opinion:
    opinion = await repository.create(
        session, title=title, text=text, source=source, added_by=added_by,
    )
    return opinion


async def update_opinion(session: AsyncSession, opinion_id: int, fields: dict) -> Opinion:
    opinion = await get_opinion_or_404(session, opinion_id)
    return await repository.update(session, opinion, **fields)


async def delete_opinion(session: AsyncSession, opinion_id: int) -> None:
    opinion = await get_opinion_or_404(session, opinion_id)
    await repository.delete(session, opinion)


async def publish_event(event: str, data: dict) -> None:
    import json
    from redis_db import redis_client
    from config import settings
    
    EVENT_CHANNEL = "opinions:events"
    redis_client = Redis.from_url(
        settings.redis_url,
        decode_responses=True,
    )
    await redis_client.publish(EVENT_CHANNEL, json.dumps({"event": event, "data": data}, default=str))