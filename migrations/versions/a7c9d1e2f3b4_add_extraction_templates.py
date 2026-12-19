"""add extraction templates

Revision ID: a7c9d1e2f3b4
Revises: f6b2c5d4e9a3
Create Date: 2026-12-18 01:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7c9d1e2f3b4"
down_revision: Union[str, Sequence[str], None] = "f6b2c5d4e9a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column(
                "extraction_template",
                sa.String(length=64),
                nullable=False,
                server_default="task",
            )
        )
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.add_column(
            sa.Column(
                "template_type",
                sa.String(length=64),
                nullable=False,
                server_default="task",
            )
        )
        batch_op.add_column(
            sa.Column("extracted_data", sa.JSON(), nullable=True)
        )
        batch_op.create_index(
            "ix_tasks_user_id_template_type",
            ["user_id", "template_type"],
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("tasks") as batch_op:
        batch_op.drop_index("ix_tasks_user_id_template_type")
        batch_op.drop_column("extracted_data")
        batch_op.drop_column("template_type")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("extraction_template")
