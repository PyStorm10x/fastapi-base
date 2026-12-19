"""add message_type and document fields

Revision ID: b8d4c6e2a1f3
Revises: a7c9d1e2f3b4
Create Date: 2026-12-18 02:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b8d4c6e2a1f3"
down_revision: Union[str, Sequence[str], None] = "a7c9d1e2f3b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("voice_messages") as batch_op:
        batch_op.add_column(
            sa.Column(
                "message_type",
                sa.String(length=16),
                nullable=False,
                server_default="voice",
            )
        )
        batch_op.add_column(
            sa.Column("text_content", sa.Text(), nullable=True)
        )
        batch_op.add_column(
            sa.Column(
                "original_filename",
                sa.String(length=255),
                nullable=True,
            )
        )
        batch_op.alter_column(
            "file_id",
            existing_type=sa.String(length=255),
            nullable=True,
        )


def downgrade() -> None:
    """Downgrade schema.

    ВНИМАНИЕ: file_id возвращается в NOT NULL. Если в БД уже есть
    text-сообщения (file_id IS NULL), downgrade упадёт — перед
    откатом такие строки нужно удалить или заполнить file_id вручную.
    """
    with op.batch_alter_table("voice_messages") as batch_op:
        batch_op.alter_column(
            "file_id",
            existing_type=sa.String(length=255),
            nullable=False,
        )
        batch_op.drop_column("original_filename")
        batch_op.drop_column("text_content")
        batch_op.drop_column("message_type")
