"""add file_url to voice_messages

Revision ID: 9c1e7f2a4b6d
Revises: c4d7e9a1b2f5
Create Date: 2026-12-21 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9c1e7f2a4b6d"
down_revision: str | Sequence[str] | None = "c4d7e9a1b2f5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "voice_messages",
        sa.Column("file_url", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("voice_messages", "file_url")
