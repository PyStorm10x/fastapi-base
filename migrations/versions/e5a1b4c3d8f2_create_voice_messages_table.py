"""create voice_messages table

Revision ID: e5a1b4c3d8f2
Revises: d4e9f3a2c7b1
Create Date: 2026-12-18 00:20:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e5a1b4c3d8f2"
down_revision: Union[str, Sequence[str], None] = "d4e9f3a2c7b1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    (
        op.create_table(
            "voice_messages",
            sa.Column("id", sa.Integer(), nullable=False),
            sa.Column("user_id", sa.Integer(), nullable=False),
            sa.Column("max_message_id", sa.String(length=128), nullable=False),
            sa.Column("file_id", sa.String(length=255), nullable=False),
            sa.Column("transcript", sa.Text(), nullable=True),
            sa.Column("stt_provider", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
            sa.PrimaryKeyConstraint("id"),
            # Имя задано явно: ревизия c4d7e9a1b2f5 удаляет его по
            # имени, а PostgreSQL иначе генерирует его сам.
            sa.UniqueConstraint(
                "max_message_id",
                name="uq_voice_messages_max_message_id",
            ),
        ),
    )
    op.create_index(
        "ix_voice_messages_user_id",
        "voice_messages",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_voice_messages_user_id", table_name="voice_messages")
    op.drop_table("voice_messages")
