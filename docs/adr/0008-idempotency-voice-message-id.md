# ADR-0008: Идемпотентность через `voice_message_id`

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0003](0003-arq-vs-celery.md), [ADR-0004](0004-redis-single-instance.md), [../guides/how-idempotency-works.md](../guides/how-idempotency-works.md)

## Контекст

MAX доставляет webhook «at least once»: при таймауте/ошибке ответа он может
прислать то же событие повторно. Кроме того, ARQ может перезапустить задачу
(например, после рестарта воркера). Без защиты это создало бы дубликаты
голосовых сообщений и задач.

## Решение

Три уровня идемпотентности, каждый закрывает свой класс повторов:

1. **`voice_messages.max_message_id` UNIQUE** (`max_integration/models.py:16–18`).
   В webhook (`max_integration/webhook.py:146–173`) запись ищется по
   `max_message_id`; если нет — вставляется с `try/except IntegrityError`
   (кросс-диалектный приём: INSERT + rollback при конфликте работает и на
   SQLite, и на PostgreSQL). Дубликат webhook не создаёт вторую запись.
2. **`tasks.voice_message_id` UNIQUE** (`tasks_app/models.py:33–35`,
   FK на `voice_messages.id`). В webhook перед постановкой в очередь
   проверяется `tasks_repository.get_by_voice_message_id` (строки 177–186);
   в воркере — в начале `_process_voice` (`worker.py:84–93`), плюс на
   `INSERT tasks` обрабатывается `IntegrityError` (`worker.py:189–198`).
3. **`voice:{max_message_id}` в Redis** (`services/voice_status.py`) — статус
   для портала (`processing` / `done` / `failed`, TTL 1 час). Best-effort:
   не участвует в защите от дублей, только отображает состояние.

Тесты: `tests/test_webhook.py::test_duplicate_creates_single_voice_message`,
`tests/test_stt_llm.py::test_process_voice_second_call_is_idempotent`,
`tests/test_worker_events.py::test_webhook_duplicate_with_existing_task_does_not_enqueue`,
`tests/test_stt_llm.py::test_duplicate_max_message_id_webhook_and_worker`.

## Последствия

### Положительные

- Повтор webhook не создаёт вторую задачу и не ставит задачу в очередь
  повторно (если задача уже есть).
- Повторный запуск `process_voice` безопасен: ранний выход по
  `get_by_voice_message_id`, а гонка двух воркеров разрешается UNIQUE на
  уровне БД.
- Кросс-диалектность: одна и та же схема и один приём работают на SQLite и
  PostgreSQL (важно для тестов и CI).

### Отрицательные

- `max_message_id` UNIQUE глобальный, а не в паре с `user_id`. В MAX `mid`
  уникален глобально (строка до 128 символов), поэтому конфликт между
  пользователями маловероятен; но если MAX изменит формат — ограничение
  придётся пересматривать.
- `IntegrityError` в webhook после `rollback()` требует повторного SELECT —
  два запроса в редком случае дубликата.

### Нейтральные

- Статус в Redis может потеряться (TTL/рестарт) — на идемпотентность не
  влияет, БД — источник правды.

## Рассмотренные альтернативы

### Альтернатива A: Идемпотентность только в памяти (set последних `mid`)
- Плюсы: просто.
- Минусы: теряется при рестарте, не работает между процессами API/воркера.
- Почему отклонена: рестарт — штатная ситуация при деплое.

### Альтернатива B: Идемпотентность только через Redis (`SETNX`)
- Плюсы: быстро.
- Минусы: Redis может быть недоступен (webhook тогда всё равно 503, но
  статус-ключи best-effort); TTL и потеря данных Redis ломают защиту.
- Почему отклонена: БД-ограничения надёжнее и переживают рестарт Redis.

### Альтернатива C: `INSERT ... ON CONFLICT DO NOTHING` (диалект-специфичный)
- Плюсы: один запрос, без rollback.
- Минусы: синтаксис различается в SQLite/PostgreSQL; нужны ветвления по
  диалекту.
- Почему отклонена: INSERT + `IntegrityError`/rollback переносим между
  диалектами и проще для junior-аудитории.

## Ссылки и связанные документы

- Код: [`max_integration/models.py`](../../max_integration/models.py), [`max_integration/webhook.py`](../../max_integration/webhook.py), [`tasks_app/models.py`](../../tasks_app/models.py), [`worker.py`](../../worker.py), [`services/voice_status.py`](../../services/voice_status.py), [`tasks_app/repository.py`](../../tasks_app/repository.py)
- Документация: SQLAlchemy — [Handling IntegrityError / Session rollback](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html#commit-as-you-go); PostgreSQL — [Unique Constraints](https://www.postgresql.org/docs/current/ddl-constraints.html#DDL-CONSTRAINTS-UNIQUE-CONSTRAINTS)
- Связанные ADR: [ADR-0003](0003-arq-vs-celery.md), [ADR-0004](0004-redis-single-instance.md)
