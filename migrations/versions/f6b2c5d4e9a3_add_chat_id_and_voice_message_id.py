"""add chat_id and voice_message_id

Revision ID: f6b2c5d4e9a3
Revises: e5a1b4c3d8f2
Create Date: 2026-12-18 00:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f6b2c5d4e9a3"
down_revision: Union[str, Sequence[str], None] = "e5a1b4c3d8f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "voice_messages",
        sa.Column("chat_id", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "tasks",
        sa.Column("voice_message_id", sa.Integer(), nullable=True),
    )
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.create_foreign_key(
            "fk_tasks_voice_message_id",
            "voice_messages",
            ["voice_message_id"],
            ["id"],
        )
        batch_op.create_unique_constraint(
            "uq_tasks_voice_message_id", ["voice_message_id"]
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_constraint(
            "uq_tasks_voice_message_id", type_="unique"
        )
        batch_op.drop_constraint(
            "fk_tasks_voice_message_id", type_="foreignkey"
        )
        batch_op.drop_column("voice_message_id")
    op.drop_column("voice_messages", "chat_id")
