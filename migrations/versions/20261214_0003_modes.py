"""Два независимых диалога в одном аккаунте."""

import sqlalchemy as sa
from alembic import op

revision = "20261214_0003"
down_revision = "20261214_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("mode", sa.String(12), nullable=False, server_default="ai"))
    # Ранее созданную переписку относим к режиму, в котором был последний ответ.
    op.execute("""UPDATE sessions SET mode = 'template' WHERE
        (SELECT source FROM messages WHERE session_id = sessions.id
         AND sender = 'bot' ORDER BY id DESC LIMIT 1) = 'template'""")


def downgrade() -> None:
    with op.batch_alter_table("sessions") as batch:
        batch.drop_column("mode")
