from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from database import get_async_session
from services.llm import LLMClient, get_llm_client
from services.motivation import generate_advice, generate_stimul
from tasks_app import services
from tasks_app.dependencies import get_task_or_404
from tasks_app.models import Task, TaskStatus
from tasks_app.schemas import (
    AdviceRead,
    FinanceItemUpdate,
    StimulRead,
    TaskCreate,
    TaskList,
    TaskRead,
    TaskUpdate,
)
from tasks_app.websocket import ws_manager
from users_app.dependencies import get_current_user
from users_app.models import User

router = APIRouter(prefix="/tasks", tags=["tasks"])

SessionDep = Annotated[AsyncSession, Depends(get_async_session)]
CurrentUserDep = Annotated[User, Depends(get_current_user)]
LLMDep = Annotated[LLMClient, Depends(get_llm_client)]


@router.get("", response_model=TaskList)
async def list_tasks(
    current_user: CurrentUserDep,
    session: SessionDep,
    status: TaskStatus | None = None,
    limit: int = 50,
    offset: int = 0,
) -> TaskList:
    items, total = await services.repository.list_tasks(
        session,
        current_user.id,
        status=status,
        limit=min(max(limit, 1), 200),
        offset=max(offset, 0),
    )
    return TaskList(
        items=[TaskRead.model_validate(item) for item in items],
        total=total,
    )


@router.post("", response_model=TaskRead, status_code=status.HTTP_201_CREATED)
async def create_task(
    payload: TaskCreate,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> Task:
    task = await services.create_task(session, current_user.id, payload)
    await ws_manager.publish_local(
        current_user.id,
        "task_created",
        TaskRead.model_validate(task).model_dump(mode="json"),
    )
    return task


@router.get("/stimul", response_model=StimulRead)
async def get_stimul(
    current_user: CurrentUserDep,
    session: SessionDep,
    llm: LLMDep,
) -> StimulRead:
    """«Дать пинка»: дворецкий отчитывает принца (LLM + fallback)."""
    return StimulRead(text=await generate_stimul(session, current_user, llm))


@router.get("/advice", response_model=AdviceRead)
async def get_advice(
    current_user: CurrentUserDep,
    session: SessionDep,
    llm: LLMDep,
) -> AdviceRead:
    """«Дать совет»: разбор планов и финансов от коуча-тренера (LLM)."""
    return AdviceRead(text=await generate_advice(session, current_user, llm))


@router.get("/{task_id}", response_model=TaskRead)
async def get_task(
    task_id: int,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> Task:
    return await get_task_or_404(session, current_user.id, task_id)


@router.patch("/{task_id}", response_model=TaskRead)
async def update_task(
    task_id: int,
    payload: TaskUpdate,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> Task:
    task = await get_task_or_404(session, current_user.id, task_id)
    task = await services.update_task(session, task, payload)
    await ws_manager.publish_local(
        current_user.id,
        "task_updated",
        TaskRead.model_validate(task).model_dump(mode="json"),
    )
    return task


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(
    task_id: int,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> Response:
    task = await get_task_or_404(session, current_user.id, task_id)
    await services.delete_task(session, task)
    await ws_manager.publish_local(
        current_user.id,
        "task_deleted",
        {"id": task_id},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/{task_id}/finance/{item_index}", response_model=TaskRead)
async def update_finance_item(
    task_id: int,
    item_index: int,
    payload: FinanceItemUpdate,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> Task:
    task = await get_task_or_404(session, current_user.id, task_id)
    task = await services.update_finance_item(session, task, item_index, payload)
    await ws_manager.publish_local(
        current_user.id,
        "task_updated",
        TaskRead.model_validate(task).model_dump(mode="json"),
    )
    return task


@router.delete("/{task_id}/finance/{item_index}", response_model=TaskRead | None)
async def delete_finance_item(
    task_id: int,
    item_index: int,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> Task | None:
    task = await get_task_or_404(session, current_user.id, task_id)
    updated = await services.delete_finance_item(session, task, item_index)
    if updated is None:
        await ws_manager.publish_local(
            current_user.id,
            "task_deleted",
            {"id": task_id},
        )
    else:
        await ws_manager.publish_local(
            current_user.id,
            "task_updated",
            TaskRead.model_validate(updated).model_dump(mode="json"),
        )
    return updated
