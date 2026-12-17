from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from tasks_app import repository
from tasks_app.models import Task


async def get_task_or_404(
    session: AsyncSession, user_id: int, task_id: int
) -> Task:
    task = await repository.get_by_id(session, user_id, task_id)
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Task not found"
        )
    return task
