from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from tasks_app.models import Task, TaskStatus


async def list_tasks(
    session: AsyncSession,
    user_id: int,
    status: TaskStatus | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Task], int]:
    conditions = [Task.user_id == user_id]
    if status is not None:
        conditions.append(Task.status == status)

    total = await session.scalar(
        select(func.count()).select_from(Task).where(*conditions)
    )
    result = await session.execute(
        select(Task)
        .where(*conditions)
        .order_by(Task.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), int(total or 0)


async def list_open_tasks_for_bot(
    session: AsyncSession,
    user_id: int,
    limit: int = 200,
) -> list[Task]:
    """Открытые задачи пользователя от старых к новым (для чата MAX).

    Чисто финансовые записи (template_type='finance') не являются
    задачами и в список не попадают. Задачи без срока идут в конце.
    """
    result = await session.execute(
        select(Task)
        .where(
            Task.user_id == user_id,
            Task.status == TaskStatus.open,
            Task.template_type != "finance",
        )
        .order_by(
            Task.due_at.is_(None),
            Task.due_at.asc(),
            Task.created_at.asc(),
        )
        .limit(limit)
    )
    return list(result.scalars().all())


async def get_by_id(session: AsyncSession, user_id: int, task_id: int) -> Task | None:
    result = await session.execute(
        select(Task).where(Task.id == task_id, Task.user_id == user_id)
    )
    return result.scalar_one_or_none()


async def get_by_voice_message_id(
    session: AsyncSession, voice_message_id: int, user_id: int | None = None
) -> Task | None:
    """Задача по voice_message_id.

    user_id необязателен (воркер знает его заранее), но если передан —
    добавляется к условию как защита от утечки между пользователями.
    """
    conditions = [Task.voice_message_id == voice_message_id]
    if user_id is not None:
        conditions.append(Task.user_id == user_id)
    result = await session.execute(select(Task).where(*conditions))
    return result.scalar_one_or_none()


async def create(
    session: AsyncSession,
    user_id: int,
    *,
    title: str,
    description: str | None,
    due_at,
    assignee: str | None,
    source,
    voice_message_id: int | None = None,
) -> Task:
    task = Task(
        user_id=user_id,
        voice_message_id=voice_message_id,
        title=title,
        description=description,
        due_at=due_at,
        assignee=assignee,
        source=source,
        status=TaskStatus.open,
    )
    session.add(task)
    await session.commit()
    await session.refresh(task)
    return task


async def update(session: AsyncSession, task: Task, values: dict) -> Task:
    for key, value in values.items():
        setattr(task, key, value)
    await session.commit()
    await session.refresh(task)
    return task


async def delete(session: AsyncSession, task: Task) -> None:
    """Физическое удаление задачи (без архива)."""
    await session.delete(task)
    await session.commit()
