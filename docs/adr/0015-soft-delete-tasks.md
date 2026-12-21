# ADR-0015: Физическое удаление задач (пересмотр soft-delete)

- **Статус:** Accepted (пересмотрено 2026-12-21; ранее — soft-delete)
- **Дата:** 2026-12-17, пересмотр — 2026-12-21
- **Связанные:** [ADR-0002](0002-sqlalchemy-2-async.md), [../api/tasks.md](../api/tasks.md), [../guides/how-idempotency-works.md](../guides/how-idempotency-works.md)

## Контекст

Изначально `DELETE /tasks/{task_id}` делал soft-delete: переводил задачу в
статус `cancelled`, чтобы не ломать идемпотентность голосовых
(`tasks.voice_message_id` UNIQUE) и сохранять историю.

На практике пользователю не нужен архив: удалённая задача должна исчезать
из портала и не занимать место в списках. Статус `cancelled` путал
интерфейс (отдельная вкладка «Отменённые»), а после удаления задача
оставалась в текущей вкладке.

## Решение

`DELETE /tasks/{task_id}` удаляет запись физически:

- `tasks_app/repository.py::delete` — `await session.delete(task)` +
  `commit()`;
- `tasks_app/services.py::delete_task` вызывает `repository.delete`;
- `tasks_app/router.py::delete_task` возвращает `204 No Content` и
  публикует WS-событие `task_deleted` с `{"id": task_id}`;
- `TaskStatus.cancelled` остаётся в enum для совместимости со старыми
  записями в БД, но в UI (фильтры, форма редактирования) больше не
  предлагается;
- портал после `DELETE` сразу убирает задачу из `state.tasks` и
  перерисовывает текущую вкладку, не дожидаясь перезагрузки по WebSocket.

## Последствия

### Положительные

- Удалённые задачи не хранятся в архиве и не показываются в списках.
- Простая семантика `DELETE`: запись действительно удаляется.
- UI не содержит лишнего статуса «Отменена».

### Отрицательные

- Защита от повторного создания задачи из того же голосового через
  `tasks.voice_message_id` UNIQUE перестаёт действовать после удаления
  задачи. На практике это безопасно: ARQ-джоб `process_voice` имеет
  `max_tries = 1`, а `voice_messages.max_message_id` остаётся UNIQUE, так
  что повторная доставка webhook не создаёт второе голосовое. Повторная
  обработка того же `voice_message_id` возможна только при ручном
  перезапуске джоба.
- История удалённых задач не сохраняется.

### Нейтральные

- `task_deleted` — новое WS-событие; клиенты, которые перезагружают данные
  по любому событию (как `static/js/portal.js`), работают без изменений.

## Рассмотренные альтернативы

### Альтернатива A: Soft-delete через `cancelled` (прежнее решение)
- Плюсы: история сохраняется, UNIQUE `voice_message_id` продолжает
  защищать от дублей.
- Минусы: удалённые задачи остаются в БД и в списке по умолчанию,
  требуется отдельный фильтр «Отменённые», семантика `DELETE` обманывает
  ожидания.
- Почему отклонена: пользователь явно попросил удалять без архива.

### Альтернатива B: Отдельный флаг `is_deleted` / `deleted_at`
- Плюсы: явное отделение от бизнес-статусов.
- Минусы: дополнительная колонка и условие в каждом запросе, запись всё
  равно хранится.
- Почему отклонена: по сути тот же архив.

## Ссылки и связанные документы

- Код: [`tasks_app/models.py`](../../tasks_app/models.py), [`tasks_app/services.py`](../../tasks_app/services.py), [`tasks_app/repository.py`](../../tasks_app/repository.py), [`tasks_app/router.py`](../../tasks_app/router.py)
- Документация: FastAPI — [Response Status Code](https://fastapi.tiangolo.com/tutorial/response-status-code/); SQLAlchemy — [DELETE / session.delete](https://docs.sqlalchemy.org/en/20/orm/session_basics.html)
- Связанные ADR: [ADR-0002](0002-sqlalchemy-2-async.md), [ADR-0008](0008-idempotency-voice-message-id.md)
