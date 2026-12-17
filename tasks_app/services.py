from sqlalchemy.ext.asyncio import AsyncSession

from tasks_app import repository
from tasks_app.models import Task, TaskStatus
from tasks_app.schemas import TaskCreate, TaskUpdate


async def create_task(
    session: AsyncSession, user_id: int, payload: TaskCreate
) -> Task:
    return await repository.create(
        session,
        user_id,
        title=payload.title,
        description=payload.description,
        due_at=payload.due_at,
        assignee=payload.assignee,
        source=payload.source,
    )


async def update_task(
    session: AsyncSession, task: Task, payload: TaskUpdate
) -> Task:
    values = payload.model_dump(exclude_unset=True)
    if not values:
        return task
    return await repository.update(session, task, values)


async def soft_delete_task(session: AsyncSession, task: Task) -> Task:
    return await repository.update(session, task, {"status": TaskStatus.cancelled})
