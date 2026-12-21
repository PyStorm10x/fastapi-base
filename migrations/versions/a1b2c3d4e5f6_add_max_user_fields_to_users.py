"""add max_user_id and max_chat_id to users

Revision ID: a1b2c3d4e5f6
Revises: 9c1e7f2a4b6d
Create Date: 2026-12-21 01:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f6"
down_revision: str | Sequence[str] | None = "9c1e7f2a4b6d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column("max_user_id", sa.String(length=64), nullable=True)
        )
        batch_op.add_column(
            sa.Column("max_chat_id", sa.String(length=64), nullable=True)
        )
    op.create_index(
        "ix_users_max_user_id",
        "users",
        ["max_user_id"],
        unique=True,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_users_max_user_id", table_name="users")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("max_chat_id")
        batch_op.drop_column("max_user_id")
