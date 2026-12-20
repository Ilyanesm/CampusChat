"""Режим ответа и ссылки для сохранённой переписки."""

import sqlalchemy as sa
from alembic import op

revision = "20261214_0002"
down_revision = "20261203_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("source", sa.String(16), nullable=True))
    op.add_column("messages", sa.Column("sources", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("messages") as batch:
        batch.drop_column("sources")
        batch.drop_column("source")
