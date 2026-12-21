from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from config import settings

engine = create_async_engine(
    settings.db_url,
    # После рестарта PostgreSQL пул остаётся с мёртвыми сокетами, и
    # первое же обращение даёт «connection is closed». pre_ping
    # проверяет соединение перед выдачей, reconnect пересоздаёт его.
    pool_pre_ping=True,
    pool_recycle=1800,
)

session_factory = async_sessionmaker(engine, expire_on_commit=False)


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    async with session_factory() as session:
        yield session
