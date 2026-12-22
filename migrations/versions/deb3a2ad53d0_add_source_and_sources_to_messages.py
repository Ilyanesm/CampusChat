"""add_source_and_sources_to_messages

Revision ID: deb3a2ad53d0
Revises: b1d9e2c88203
Create Date: 2026-12-14
"""

import sqlalchemy as sa
from alembic import op

revision: str = "deb3a2ad53d0"
down_revision: str | None = "b1d9e2c88203"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("source", sa.String(16), nullable=True))
    op.add_column("messages", sa.Column("sources", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("messages") as batch:
        batch.drop_column("sources")
        batch.drop_column("source")
