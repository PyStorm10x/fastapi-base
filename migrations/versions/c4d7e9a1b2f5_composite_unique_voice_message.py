"""composite unique voice_message_id per user

Замена глобального UNIQUE(voice_messages.max_message_id) на составной
UNIQUE(user_id, max_message_id).

Глобальный UNIQUE был причиной кросс-тенантной коллизии: max_message_id
уникален в рамках бота MAX, но не глобально, поэтому два пользователя
могли получить сообщения с одинаковым mid. Второй webhook находил запись
первого (select без фильтра по user_id) и терял своё сообщение.

Составное ограничение слабее прежнего, поэтому миграция данных не
требует разрешения конфликтов — существующие строки остаются валидными.

Revision ID: c4d7e9a1b2f5
Revises: b8d4c6e2a1f3
Create Date: 2026-12-21 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "c4d7e9a1b2f5"
down_revision: Union[str, Sequence[str], None] = "b8d4c6e2a1f3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("voice_messages") as batch_op:
        batch_op.drop_constraint("uq_voice_messages_max_message_id", type_="unique")
        batch_op.create_unique_constraint(
            "uq_voice_messages_user_max_message_id",
            ["user_id", "max_message_id"],
        )


def downgrade() -> None:
    """Downgrade schema.

    Возврат к глобальному UNIQUE возможен только если в данных нет
    одинаковых max_message_id у разных пользователей.
    """
    with op.batch_alter_table("voice_messages") as batch_op:
        batch_op.drop_constraint(
            "uq_voice_messages_user_max_message_id", type_="unique"
        )
        batch_op.create_unique_constraint(
            "uq_voice_messages_max_message_id", ["max_message_id"]
        )
