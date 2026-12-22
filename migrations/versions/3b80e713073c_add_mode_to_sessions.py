"""add_mode_to_sessions

Revision ID: 3b80e713073c
Revises: deb3a2ad53d0
Create Date: 2026-12-14
"""

import sqlalchemy as sa
from alembic import op

revision: str = "3b80e713073c"
down_revision: str | None = "deb3a2ad53d0"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("sessions", sa.Column("mode", sa.String(12), nullable=False, server_default="ai"))
    # Ранее созданную переписку относим к режиму, в котором был последний ответ.
    op.execute("""UPDATE sessions SET mode = 'template' WHERE
        (SELECT source FROM messages WHERE session_id = sessions.id
         AND sender = 'bot' ORDER BY id DESC LIMIT 1) = 'template'""")


def downgrade() -> None:
    # Пересоздание sessions в SQLite удалило бы сообщения через ON DELETE CASCADE.
    op.drop_column("sessions", "mode")
