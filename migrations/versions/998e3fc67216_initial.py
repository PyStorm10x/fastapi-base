"""initial

Revision ID: 998e3fc67216
Revises:
Create Date: 2026-12-17 23:15:09.816916

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "998e3fc67216"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""


def downgrade() -> None:
    """Downgrade schema."""
