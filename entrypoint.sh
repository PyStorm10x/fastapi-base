#!/bin/sh
set -e

# api и arq-worker стартуют параллельно и оба выполняли бы
# `alembic upgrade head`. Без блокировки они гонятся за одни и те же
# DDL и падают на «column already exists» или deadlock.
# pg_advisory_lock сериализует миграции: второй контейнер ждёт, пока
# первый освободит блокировку, и видит уже применённую схему.
#
# RUN_MIGRATIONS=0 отключает шаг (например, при ручном прогоне
# миграций отдельным job-ом).
if [ "${RUN_MIGRATIONS:-1}" = "0" ]; then
    echo "RUN_MIGRATIONS=0, skipping migrations."
    exec "$@"
fi

echo "Running migrations under advisory lock..."
python - <<'PY'
import asyncio
import sys

from sqlalchemy import text

from database import engine

# Произвольный, но фиксированный ключ advisory-lock.
MIGRATION_LOCK_KEY = 7272727272727272727


async def _run() -> int:
    async with engine.begin() as conn:
        await conn.execute(
            text("SELECT pg_advisory_lock(:key)"),
            {"key": MIGRATION_LOCK_KEY},
        )
        try:
            proc = await asyncio.create_subprocess_exec(
                "alembic", "upgrade", "head",
                stdout=sys.stdout, stderr=sys.stderr,
            )
            return await proc.wait()
        finally:
            await conn.execute(
                text("SELECT pg_advisory_unlock(:key)"),
                {"key": MIGRATION_LOCK_KEY},
            )


sys.exit(asyncio.run(_run()))
PY

exec "$@"