from fastapi import HTTPException, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from services.extraction_mapping import map_to_task_fields
from services.extraction_templates import FinanceExtraction, FinanceItem
from tasks_app import repository
from tasks_app.models import Task
from tasks_app.schemas import FinanceItemUpdate, TaskCreate, TaskUpdate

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


async def delete_task(session: AsyncSession, task: Task) -> None:
    await repository.delete(session, task)


async def delete_finance_item(
    session: AsyncSession, task: Task, item_index: int
) -> Task | None:
    """Удаляет одну финансовую операцию из extracted_data.items.

    Если операций больше не осталось — удаляет задачу целиком и
    возвращает None. Для чисто финансовых записей пересчитывает
    заголовок и описание под оставшиеся операции.
    """
    data = dict(task.extracted_data or {})
    items = list(data.get("items") or [])
    if item_index < 0 or item_index >= len(items):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Finance item not found",
        )
    del items[item_index]
    if not items:
        if task.template_type == "task_finance":
            # Объединённая запись остаётся задачей — просто без операций.
            data["items"] = []
            return await repository.update(session, task, {"extracted_data": data})
        await repository.delete(session, task)
        return None

    data["items"] = items
    values: dict = {"extracted_data": data}
    if task.template_type == "finance":
        try:
            fields = map_to_task_fields(FinanceExtraction(items=items), "finance")
            values["title"] = fields["title"]
            values["description"] = fields["description"]
        except ValidationError:
            pass
    return await repository.update(session, task, values)


async def update_finance_item(
    session: AsyncSession,
    task: Task,
    item_index: int,
    payload: FinanceItemUpdate,
) -> Task:
    """Меняет одну финансовую операцию из extracted_data.items."""
    data = dict(task.extracted_data or {})
    items = list(data.get("items") or [])
    if item_index < 0 or item_index >= len(items):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Finance item not found",
        )
    merged = dict(items[item_index] or {})
    merged.update(payload.model_dump(exclude_unset=True))
    try:
        item = FinanceItem.model_validate(merged)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid finance item",
        ) from exc
    items[item_index] = item.model_dump(mode="json")
    data["items"] = items
    values: dict = {"extracted_data": data}
    if task.template_type == "finance":
        try:
            fields = map_to_task_fields(FinanceExtraction(items=items), "finance")
            values["title"] = fields["title"]
            values["description"] = fields["description"]
        except ValidationError:
            pass
    return await repository.update(session, task, values)
