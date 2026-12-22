import os

# JWT_SECRET и FERNET_KEY задаются до импорта config: валидаторы
# отклоняют дефолтный/пустой ключ, а settings создаётся на этапе импорта
# модуля. Значения тестовые и в production не используются.
os.environ.setdefault("JWT_SECRET", "test-only-jwt-secret-not-used-in-production")
os.environ.setdefault("FERNET_KEY", "mmnEInoYHxqDFkM2Nqo8rDy-gYsqTvuMIEIDlWuNkxE=")

import pytest
from cryptography.fernet import Fernet
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool, StaticPool

import kanban_app.models  # noqa: F401
import max_integration.models  # noqa: F401
import settings_app.models  # noqa: F401
import tasks_app.models  # noqa: F401
import users_app.models  # noqa: F401
from config import settings
from database import get_async_session
from main import app
from shared import Base

# TEST_DB_URL задаётся в CI (PostgreSQL); локально — SQLite in-memory.
TEST_DB_URL = os.getenv("TEST_DB_URL")
IS_POSTGRES = bool(TEST_DB_URL and TEST_DB_URL.startswith("postgresql"))

_pg_engine = None


async def _get_pg_engine():
    """Один engine на сессию тестов: схема создаётся один раз,
    между тестами таблицы очищаются через TRUNCATE ... CASCADE."""
    global _pg_engine
    if _pg_engine is None:
        engine = create_async_engine(TEST_DB_URL, poolclass=NullPool)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        _pg_engine = engine
    return _pg_engine


@pytest.fixture(autouse=True)
def test_fernet_key(monkeypatch):
    """Тесты не полагаются на .env: подставляем свежий валидный ключ."""
    monkeypatch.setattr(settings, "fernet_key", Fernet.generate_key().decode())


@pytest.fixture(autouse=True)
def reset_rate_limits():
    """Счётчики rate-limit чистятся между тестами.

    Иначе REGISTER_RULE (5/час по IP) срабатывает на 6-м тесте и
    ломает регистрацию — все тесты приходят с одного IP.
    """
    from services import ratelimit

    ratelimit._local_counters.clear()
    yield
    ratelimit._local_counters.clear()


@pytest.fixture
async def db_engine():
    if IS_POSTGRES:
        engine = await _get_pg_engine()
        yield engine
        table_names = ", ".join(
            f'"{table.name}"' for table in Base.metadata.sorted_tables
        )
        async with engine.begin() as conn:
            await conn.execute(
                text(f"TRUNCATE TABLE {table_names} RESTART IDENTITY CASCADE")
            )
        return

    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield engine
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()


@pytest.fixture
async def client(db_engine):
    session_factory = async_sessionmaker(db_engine, expire_on_commit=False)

    async def override_get_async_session():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_async_session] = override_get_async_session
    transport = ASGITransport(app=app)
    try:
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
    finally:
        app.dependency_overrides.clear()
