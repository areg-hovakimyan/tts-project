"""add key_raw and unique constraint on api_keys.name

Revision ID: 002
Revises: 001
Create Date: 2026-03-15 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "002"
down_revision: Union[str, None] = "001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("api_keys", sa.Column("key_raw", sa.String(64), nullable=True))
    op.create_unique_constraint("uq_api_keys_name", "api_keys", ["name"])


def downgrade() -> None:
    op.drop_constraint("uq_api_keys_name", "api_keys", type_="unique")
    op.drop_column("api_keys", "key_raw")
