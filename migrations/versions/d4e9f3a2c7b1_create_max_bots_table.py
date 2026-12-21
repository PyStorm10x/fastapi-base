"""create max_bots table

Revision ID: d4e9f3a2c7b1
Revises: c3a8e2f1b6d0
Create Date: 2026-12-18 00:05:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "d4e9f3a2c7b1"
down_revision: Union[str, Sequence[str], None] = "c3a8e2f1b6d0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "max_bots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("bot_token_encrypted", sa.Text(), nullable=False),
        sa.Column("webhook_secret_encrypted", sa.Text(), nullable=False),
        sa.Column("max_bot_id", sa.String(length=64), nullable=True),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    # Модель объявляет user_id как unique=True, index=True — это ОДИН
    # уникальный индекс ix_max_bots_user_id. Отдельный безымянный
    # UniqueConstraint здесь давал второй дублирующий индекс
    # (max_bots_user_id_key) и расхождение с метаданными в alembic check.
    op.create_index("ix_max_bots_user_id", "max_bots", ["user_id"], unique=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_max_bots_user_id", table_name="max_bots")
    op.drop_table("max_bots")
