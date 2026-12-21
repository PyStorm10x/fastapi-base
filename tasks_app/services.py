from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from tasks_app import repository
from tasks_app.models import Task, TaskStatus
from tasks_app.schemas import TaskCreate, TaskUpdate

# Поля tasks.title / tasks.status — NOT NULL в БД. Явный null в PATCH
# проходит валидацию схемы, но падает на commit (IntegrityError → 500),
# поэтому отсекаем до записи.
_NON_NULLABLE_FIELDS = ("title", "status")


async def create_task(session: AsyncSession, user_id: int, payload: TaskCreate) -> Task:
    return await repository.create(
        session,
        user_id,
        title=payload.title,
        description=payload.description,
        due_at=payload.due_at,
        assignee=payload.assignee,
        source=payload.source,
    )


async def update_task(session: AsyncSession, task: Task, payload: TaskUpdate) -> Task:
    values = payload.model_dump(exclude_unset=True)
    for field in _NON_NULLABLE_FIELDS:
        if values.get(field, None) is None and field in values:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"{field} must not be null",
            )
    if not values:
        return task
    return await repository.update(session, task, values)


async def soft_delete_task(session: AsyncSession, task: Task) -> Task:
    return await repository.update(session, task, {"status": TaskStatus.cancelled})
