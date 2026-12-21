"""prompts and task_finance template

Revision ID: c9f1a2b3d4e5
Revises: b2c4d6e8f0a1
Create Date: 2026-12-22 00:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c9f1a2b3d4e5"
down_revision: str | Sequence[str] | None = "b2c4d6e8f0a1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("stimul_prompt", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("advice_prompt", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "stimul_max_chars",
                sa.Integer(),
                nullable=False,
                server_default="1200",
            )
        )
        batch_op.add_column(
            sa.Column(
                "advice_max_chars",
                sa.Integer(),
                nullable=False,
                server_default="2000",
            )
        )
    # Объединяем раздельные шаблоны «Задача» и «Финансы» в один.
    op.execute(
        "UPDATE users SET extraction_template = 'task_finance' "
        "WHERE extraction_template IN ('task', 'finance')"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(
        "UPDATE users SET extraction_template = 'task' "
        "WHERE extraction_template = 'task_finance'"
    )
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("advice_max_chars")
        batch_op.drop_column("stimul_max_chars")
        batch_op.drop_column("advice_prompt")
        batch_op.drop_column("stimul_prompt")
