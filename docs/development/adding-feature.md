# Как добавить фичу: walkthrough `PATCH /tasks/{id}/complete`

## TL;DR

Пошаговый пример: добавляем эндпоинт `PATCH /tasks/{task_id}/complete`,
который переводит задачу в статус `done` и возвращает `TaskRead`. Миграция
не нужна (поле `status` уже есть). Шаги: решить, нужен ли ADR → `services.py`
→ `router.py` → тест → документация `api/tasks.md`. В конце — проверка
`pytest` и `ruff`.

## Шаг 0: нужен ли ADR?

ADR фиксирует архитектурное решение (выбор технологии, модели данных,
trade-off), а не каждый новый эндпоинт. `complete` — расширение
существующего ресурса `/tasks`, использующее уже принятые решения
(`TaskStatus.done` уже есть в модели, см.
[ADR-0015](../adr/0015-soft-delete-tasks.md) про статусы). **Новый ADR не
нужен.** Если бы мы, например, вводили новый статус или меняли схему
хранения — ADR потребовался бы.

## Шаг 1: проверить модель и схемы

`tasks_app/models.py` уже содержит:

```python
class TaskStatus(str, Enum):
    open = "open"
    done = "done"
    cancelled = "cancelled"
```

`tasks_app/schemas.py::TaskRead` уже возвращает `status` и `updated_at`.
**Миграция не нужна.**

## Шаг 2: сервис (`tasks_app/services.py`)

Сейчас (строки 31–32):

```python
async def soft_delete_task(session: AsyncSession, task: Task) -> Task:
    return await repository.update(session, task, {"status": TaskStatus.cancelled})
```

Добавляем рядом:

```python
async def complete_task(session: AsyncSession, task: Task) -> Task:
    return await repository.update(session, task, {"status": TaskStatus.done})
```

Почему в `services.py`, а не в `router.py`: бизнес-логика перехода в статус
не должна зависеть от HTTP; `repository.update` уже обновляет `updated_at`
через `onupdate=lambda: datetime.now(UTC)` (`tasks_app/models.py:67–72`).

## Шаг 3: роутер (`tasks_app/router.py`)

Сейчас есть `PATCH /tasks/{task_id}` (строки 66–80):

```python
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
```

Добавляем новый маршрут **после** него:

```python
@router.patch("/{task_id}/complete", response_model=TaskRead)
async def complete_task(
    task_id: int,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> Task:
    task = await get_task_or_404(session, current_user.id, task_id)
    task = await services.complete_task(session, task)
    await ws_manager.publish_local(
        current_user.id,
        "task_updated",
        TaskRead.model_validate(task).model_dump(mode="json"),
    )
    return task
```

Что важно:
- `get_task_or_404` — фильтрация по `current_user.id` и `404` для чужой
  задачи (изоляция, см. [how-multitenancy-works.md](../guides/how-multitenancy-works.md));
- `response_model=TaskRead` — формат ответа как у остальных эндпоинтов;
- `ws_manager.publish_local` — портал обновится по событию `task_updated`
  (см. [how-websocket-works.md](../guides/how-websocket-works.md));
- путь `/{task_id}/complete` не конфликтует с `/{task_id}` (разные шаблоны).

## Шаг 4: тест (`tests/test_tasks.py`)

Рядом с `test_soft_delete_marks_cancelled` (строки 95–105):

```python
async def test_complete_task_marks_done(client):
    headers = await _auth_headers(client, "complete@example.com")
    created = await _create_task(client, headers, "Завершаемая")
    task_id = created.json()["id"]

    response = await client.patch(
        f"/tasks/{task_id}/complete", headers=headers
    )
    assert response.status_code == 200
    assert response.json()["status"] == "done"

    fetched = await client.get(f"/tasks/{task_id}", headers=headers)
    assert fetched.json()["status"] == "done"
```

И тест изоляции (по образцу `test_user_a_cannot_modify_user_b_task`,
строки 79–92):

```python
async def test_user_a_cannot_complete_user_b_task(client):
    headers_a = await _auth_headers(client, "comp-a@example.com")
    headers_b = await _auth_headers(client, "comp-b@example.com")
    created = await _create_task(client, headers_b, "Чужая")
    task_id = created.json()["id"]

    response = await client.patch(
        f"/tasks/{task_id}/complete", headers=headers_a
    )
    assert response.status_code == 404
```

Запуск:

```bash
pytest tests/test_tasks.py -k complete -v
pytest tests -v
ruff check . --exclude migrations
```

## Шаг 5: обновить документацию

В `docs/api/tasks.md` добавить раздел по шаблону 4.2 (метод, путь,
аутентификация, тело — не требуется, ответ 200 `TaskRead`, ошибки 401/404/422,
пример curl):

```bash
curl -X PATCH http://localhost:8000/tasks/42/complete \
  -H "Authorization: Bearer <access_token>"
```

Если эндпоинт меняет поведение, зафиксированное в guides/ADR (например,
новый статус), обновить и их.

## Шаг 6: чек-лист перед PR

- [ ] Код: `services.py` + `router.py`, без изменений в других слоях, если
      они не нужны.
- [ ] Миграция: не нужна; если бы менялась схема — `alembic revision
      --autogenerate -m "..."` + `alembic upgrade head`.
- [ ] Тесты: новый тест + тест изоляции; `pytest tests -v` зелёный.
- [ ] `ruff check . --exclude migrations` без ошибок.
- [ ] Документация: `api/tasks.md` обновлён.
- [ ] ADR: не нужен (расширение существующего решения).

## Где в коде

| Файл | Изменение |
|---|---|
| `tasks_app/services.py` | `complete_task` |
| `tasks_app/router.py` | `PATCH /tasks/{task_id}/complete` |
| `tests/test_tasks.py` | тесты `complete` и изоляции |
| `docs/api/tasks.md` | раздел эндпоинта |

## Связанные документы

- [code-style.md](code-style.md) — конвенции и слои
- [testing.md](testing.md) — фикстуры и моки
- [../api/tasks.md](../api/tasks.md) — контракт `/tasks`
- [../guides/how-multitenancy-works.md](../guides/how-multitenancy-works.md)
- [../guides/how-websocket-works.md](../guides/how-websocket-works.md)
- [../adr/0015-soft-delete-tasks.md](../adr/0015-soft-delete-tasks.md)
- [../contributing.md](../contributing.md)
