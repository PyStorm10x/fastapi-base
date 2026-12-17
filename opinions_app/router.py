from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, WebSocket, WebSocketDisconnect, status

from sqlalchemy import select, func

from sqlalchemy.ext.asyncio import AsyncSession

from redis.asyncio import Redis

from .schemas import Opinion, OpinionCreate, OpinionUpdate

from .services import create_opinion, delete_opinion, get_opinion_or_404, update_opinion, publish_event

from .dependencies import get_current_user

from database import get_async_session

from redis_db import get_redis

from models import Opinion as OpinionORM

router = APIRouter(prefix="/api", tags=["opinions"])

CACHE_KEY = "opinions:all"
EVENT_CHANNEL = "opinions:events"


@router.get("/opinions", response_model=list[Opinion])
async def list_opinions(
    session: AsyncSession = Depends(get_async_session),
    redis: Redis = Depends(get_redis),
):
    cached = await redis.get(CACHE_KEY)
    if cached is not None:
        import json
        return json.loads(cached)
    result = await session.execute(select(OpinionORM))
    opinions = result.scalars().all()
    import json as json2
    await redis.set(
        CACHE_KEY,
        json2.dumps([op.model_dump(mode="json") for op in opinions]),
        ex=60,
    )
    return opinions


@router.post("/opinions", response_model=Opinion, status_code=status.HTTP_201_CREATED)
async def add_opinion(
    payload: OpinionCreate,
    background_tasks: BackgroundTasks,
    user=Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
    redis: Redis = Depends(get_redis),
):
    opinion = await create_opinion(
        session, title=payload.title, text=payload.text, source=payload.source, added_by=user.username,
    )
    await redis.delete(CACHE_KEY)
    await publish_event("opinion_created", opinion.model_dump(mode="json"))
    background_tasks.add_task(send_thank_you_email.delay, user.username, opinion.title)
    return opinion


@router.get("/opinions/{opinion_id}", response_model=Opinion)
async def get_opinion(opinion_id: int, session: AsyncSession = Depends(get_async_session)):
    return await get_opinion_or_404(session, opinion_id)


@router.patch("/opinions/{opinion_id}", response_model=Opinion)
async def patch_opinion(
    opinion_id: int,
    payload: OpinionUpdate,
    session: AsyncSession = Depends(get_async_session),
):
    return await update_opinion(session, opinion_id, payload.model_dump(exclude_unset=True))


@router.delete("/opinions/{opinion_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_opinion(
    opinion_id: int,
    session: AsyncSession = Depends(get_async_session),
):
    await delete_opinion(session, opinion_id)


@router.websocket("/ws/opinions")
async def websocket_opinions(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass