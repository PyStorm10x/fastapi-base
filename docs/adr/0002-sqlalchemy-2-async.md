# ADR-0002: SQLAlchemy 2.0 async

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0010](0010-postgresql-vs-sqlite.md), [ADR-0008](0008-idempotency-voice-message-id.md), [../development/code-style.md](../development/code-style.md)

## Контекст

Приложение асинхронное (FastAPI + httpx + ARQ). Синхронная ORM внутри
async-обработчика блокировала бы event loop, поэтому нужен асинхронный доступ
к БД. Схема менялась по ходу разработки (таблицы `users`, `tasks`, `max_bots`,
`voice_messages`, затем колонка `chat_id` и `tasks.voice_message_id`), значит
нужны управляемые миграции.

## Решение

Используется SQLAlchemy 2.0 в async-режиме:

- движок и фабрика сессий — `database.py`: `create_async_engine(settings.db_url)`,
  `async_sessionmaker(engine, expire_on_commit=False)`;
- зависимость `get_async_session` (`database.py:16–18`) отдаёт сессию в
  обработчики и в `Depends`;
- модели объявляют базовый класс `Base(DeclarativeBase)` в `shared.py` и
  используют типизированный стиль `Mapped[...]` / `mapped_column(...)`
  (`users_app/models.py`, `tasks_app/models.py`, `settings_app/models.py`,
  `max_integration/models.py`);
- в воркере своя фабрика сессий создаётся в `startup` (`worker.py:245–247`),
  потому что воркер — отдельный процесс;
- миграции — Alembic (`migrations/env.py` берёт `settings.db_url` и
  `Base.metadata`, подключается через `async_engine_from_config`).

Цепочка миграций (6 файлов в `migrations/versions/`):
`998e3fc67216_initial` → `b7f3a1c2d4e5_create_users_table` →
`c3a8e2f1b6d0_create_tasks_table` → `d4e9f3a2c7b1_create_max_bots_table` →
`e5a1b4c3d8f2_create_voice_messages_table` →
`f6b2c5d4e9a3_add_chat_id_and_voice_message_id`.

## Последствия

### Положительные

- Event loop не блокируется: запросы к БД не мешают обработке других запросов.
- `expire_on_commit=False` позволяет читать поля объекта после `commit()` без
  дополнительного SELECT (нужно для сериализации `TaskRead`).
- Типизированные `Mapped` дают проверку типов и читаемый код.
- Alembic-миграции накатываются автоматически в `entrypoint.sh`
  (`alembic upgrade head`).

### Отрицательные

- Нельзя использовать синхронные библиотеки/драйверы — нужен async-драйвер
  (`asyncpg` / `aiosqlite`).
- Alembic требует async-обвязку (`run_async_migrations` в `migrations/env.py`).
- Изменение схемы в SQLite ограничено — приходится использовать
  `op.batch_alter_table` (`f6b2c5d4e9a3_add_chat_id_and_voice_message_id.py:31`).

### Нейтральные

- В тестах `Base.metadata.create_all` создаёт схему напрямую, без Alembic
  (`tests/conftest.py:67–68`), поэтому миграции проверяются отдельно
  (`alembic upgrade head`).

## Рассмотренные альтернативы

### Альтернатива A: SQLAlchemy 1.4 sync + `run_in_threadpool`
- Плюсы: больше примеров, проще отладка.
- Минусы: потокобезопасность сессий, ручной обход event loop, «полуасинхронный»
  код.
- Почему отклонена: Stack уже полностью async; смешивать sync и async хуже.

### Альтернатива B: Tortoise ORM / SQLModel
- Плюсы: лаконичный синтаксис.
- Минусы: SQLModel по сути — обёртка над SQLAlchemy; Tortoise — менее зрелый
  экосистемой и хуже знаком разработчику.
- Почему отклонена: SQLAlchemy 2.0 — стандарт де-факто, больше документации.

### Альтернатива C: Создавать таблицы через `create_all` без миграций
- Плюсы: ноль файлов.
- Минусы: нет воспроизводимого обновления схемы в проде, нельзя изменить
  существующую таблицу.
- Почему отклонена: прод на PostgreSQL требует контролируемых миграций.

## Ссылки и связанные документы

- Код: [`database.py`](../../database.py), [`shared.py`](../../shared.py), [`migrations/env.py`](../../migrations/env.py), [`users_app/models.py`](../../users_app/models.py), [`tasks_app/models.py`](../../tasks_app/models.py), [`settings_app/models.py`](../../settings_app/models.py), [`max_integration/models.py`](../../max_integration/models.py), [`worker.py`](../../worker.py)
- Документация: SQLAlchemy 2.0 — [ORM Quick Start](https://docs.sqlalchemy.org/en/20/orm/quickstart.html), [Async IO](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html); Alembic — [Tutorial](https://alembic.sqlalchemy.org/en/latest/tutorial.html)
- Связанные ADR: [ADR-0010](0010-postgresql-vs-sqlite.md), [ADR-0008](0008-idempotency-voice-message-id.md)
