# ADR-0015: Soft-delete для задач

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0002](0002-sqlalchemy-2-async.md), [../api/tasks.md](../api/tasks.md), [../guides/how-idempotency-works.md](../guides/how-idempotency-works.md)

## Контекст

`DELETE /tasks/{task_id}` должен убирать задачу из активного списка. При этом:
- `tasks.voice_message_id` UNIQUE — если физически удалить задачу, созданную
  из голосового, повторная обработка того же `voice_message_id` могла бы
  создать новую (в webhook проверка `get_by_voice_message_id` перестанет
  находить запись);
- пользователь может захотеть понять, куда делась задача (история).

## Решение

Soft-delete через статус `cancelled`:

- `TaskStatus` в `tasks_app/models.py:11–14` содержит `open`, `done`,
  `cancelled`;
- `tasks_app/services.py::soft_delete_task` (строки 31–32) вызывает
  `repository.update(session, task, {"status": TaskStatus.cancelled})`;
- `tasks_app/router.py::delete_task` (`строки 83–96`) возвращает
  `204 No Content` и публикует WS-событие `task_updated` с обновлённой
  задачей;
- `GET /tasks` по умолчанию возвращает все статусы (включая `cancelled`),
  фильтр — опциональный query-параметр `status` (`tasks_app/router.py:21–39`,
  `tasks_app/repository.py:7–28`); задачи сортируются по `id desc`;
- запись физически остаётся в БД, поэтому `tasks.voice_message_id` UNIQUE и
  проверка дублей продолжают работать.

## Последствия

### Положительные

- Идемпотентность голосовых не ломается: запись `tasks` с
  `voice_message_id` существует, повторная обработка видит её и выходит.
- История не теряется: отменённая задача доступна через `GET /tasks` или
  `GET /tasks?status=cancelled`.
- Не нужно каскадно удалять связанные данные.

### Отрицательные

- «Удалённые» задачи продолжают занимать место и показываются в списке по
  умолчанию (статус `cancelled` виден).
- Нет отдельного эндпоинта «очистить отменённые» — физическое удаление не
  предусмотрено.
- `DELETE` семантически не удаляет, что может удивить интегратора —
  отражено в [../api/tasks.md](../api/tasks.md).

### Нейтральные

- `updated_at` обновляется при смене статуса (`onupdate=lambda:
  datetime.now(UTC)` в `tasks_app/models.py:67–72`).

## Рассмотренные альтернативы

### Альтернатива A: Физическое `DELETE FROM tasks`
- Плюсы: просто, не занимает место.
- Минусы: ломает защиту от повторного создания задачи из того же голосового
  (`voice_message_id` UNIQUE перестаёт срабатывать), теряется история.
- Почему отклонена: риск дублей и потеря истории.

### Альтернатива B: Отдельный флаг `is_deleted` / `deleted_at`
- Плюсы: явное отделение от бизнес-статусов.
- Минусы: ещё одна колонка и условие `is_deleted == False` в каждом
  запросе (легко забыть); для MVP статус `cancelled` уже покрывает смысл.
- Почему отклонена: проще переиспользовать статус.

### Альтернатива C: Отдельная таблица `archived_tasks`
- Плюсы: чистая таблица активных задач.
- Минусы: перенос строк, сложность с FK/уникальностью, лишний код.
- Почему отклонена: оверинжиниринг.

## Ссылки и связанные документы

- Код: [`tasks_app/models.py`](../../tasks_app/models.py), [`tasks_app/services.py`](../../tasks_app/services.py), [`tasks_app/repository.py`](../../tasks_app/repository.py), [`tasks_app/router.py`](../../tasks_app/router.py)
- Документация: FastAPI — [Response Status Code](https://fastapi.tiangolo.com/tutorial/response-status-code/); SQLAlchemy — [UPDATE / onupdate](https://docs.sqlalchemy.org/en/20/orm/session_basics.html)
- Связанные ADR: [ADR-0002](0002-sqlalchemy-2-async.md), [ADR-0008](0008-idempotency-voice-message-id.md)
