# ADR-0010: PostgreSQL + asyncpg в проде, SQLite в быстрых тестах

- **Статус:** Accepted
- **Дата:** 2026-12-17
- **Связанные:** [ADR-0002](0002-sqlalchemy-2-async.md), [ADR-0008](0008-idempotency-voice-message-id.md), [../development/testing.md](../development/testing.md)

## Контекст

Продовое развёртывание — VPS с Docker Compose, несколько процессов
(FastAPI и ARQ-воркер) обращаются к одной БД. Тесты должны запускаться
быстро локально (без поднятого PostgreSQL), но при этом диалект-специфичные
баги нужно ловить до прода.

## Решение

- **Прод и CI (job `test-postgres`)** — PostgreSQL 16 (`postgres:16-alpine` в
  `deploy/docker-compose.yml` и `.github/workflows/ci.yml`), DSN
  `postgresql+asyncpg://...` (`DB_URL`).
- **Локальные тесты по умолчанию** — SQLite in-memory через
  `sqlite+aiosqlite://` с `StaticPool` (`tests/conftest.py:62–66`): схема
  создаётся и удаляется на каждый тест.
- **Тесты против PostgreSQL** — если задан `TEST_DB_URL` с `postgresql`
  (`tests/conftest.py:20–21`), схема создаётся один раз, а между тестами
  таблицы очищаются `TRUNCATE ... RESTART IDENTITY CASCADE`
  (`tests/conftest.py:45–60`).
- **CI** (`.github/workflows/ci.yml`): job `test-sqlite` (ruff + pytest) и
  job `test-postgres` (сервисы postgres и redis, `TEST_DB_URL`,
  `REDIS_URL`).
- В `deploy/docker-compose.yml` `api` и `arq-worker` получают `DB_URL` с хостом
  `postgres`; `depends_on: condition: service_healthy` ждёт `pg_isready`.

## Последствия

### Положительные

- Локально `pytest tests -v` работает без Docker и внешних сервисов.
- PostgreSQL-job в CI ловит диалект-специфичные проблемы:
  `TRUNCATE ... CASCADE`, `batch_alter_table`, ограничения UNIQUE/FK.
- Прод использует ту же СУБД, что и CI, — меньше сюрпризов при деплое.

### Отрицательные

- Два диалекта — нужно писать переносимый код (например,
  `op.batch_alter_table` в миграции `f6b2c5d4e9a3`; `IntegrityError` вместо
  `ON CONFLICT` в webhook).
- SQLite-тесты могут быть зелёными при сломанной PostgreSQL-миграции — это
  компенсируется отдельным CI-job, но локально не видно, если не запускать
  `TEST_DB_URL`.

### Нейтральные

- `aiosqlite` и `asyncpg` оба в `requirements.txt`.
- `alembic upgrade head` в `entrypoint.sh` работает с любым `DB_URL`, но
  миграции пишутся под PostgreSQL.

## Рассмотренные альтернативы

### Альтернатива A: Только SQLite и в проде
- Плюсы: один диалект, файл БД, минимум инфраструктуры.
- Минусы: нет нормальной конкурентной записи (несколько процессов воркера),
  слабая поддержка `ALTER TABLE`, не подходит для прод-нагрузки.
- Почему отклонена: прод требует надёжной конкурентной БД.

### Альтернатива B: Только PostgreSQL, в том числе в тестах
- Плюсы: один диалект, тесты максимально близки к проду.
- Минусы: локальный запуск требует Docker/PostgreSQL; тесты медленнее.
- Почему отклонена: порог входа для junior-разработчика выше; SQLite-job
  в CI оставлен как быстрый.

### Альтернатива C: PostgreSQL + `psycopg` (sync) с обёртками
- Плюсы: синхронный драйвер, проще отладка.
- Минусы: блокирует event loop или требует threadpool.
- Почему отклонена: см. [ADR-0002](0002-sqlalchemy-2-async.md).

## Ссылки и связанные документы

- Код: [`database.py`](../../database.py), [`tests/conftest.py`](../../tests/conftest.py), [`deploy/docker-compose.yml`](../../deploy/docker-compose.yml), [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml), [`migrations/versions/f6b2c5d4e9a3_add_chat_id_and_voice_message_id.py`](../../migrations/versions/f6b2c5d4e9a3_add_chat_id_and_voice_message_id.py)
- Документация: SQLAlchemy — [SQLite dialect / StaticPool](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html), [asyncpg dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#module-sqlalchemy.dialects.postgresql.asyncpg)
- Связанные ADR: [ADR-0002](0002-sqlalchemy-2-async.md), [ADR-0008](0008-idempotency-voice-message-id.md)
