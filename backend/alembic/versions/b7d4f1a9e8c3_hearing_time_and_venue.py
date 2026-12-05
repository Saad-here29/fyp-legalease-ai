"""hearing time and venue on cases

Adds two nullable columns: next_hearing_time (time of day) and
hearing_venue (text, up to 200 chars). Existing rows are unchanged —
both are nullable and default to NULL, same approach as the other
optional case fields added in e7b3c9d14a02.

Revision ID: b7d4f1a9e8c3
Revises: f2c8a4d6b913
Create Date: 2026-12-05 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b7d4f1a9e8c3'
down_revision: Union[str, None] = 'f2c8a4d6b913'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('cases', sa.Column('next_hearing_time', sa.Time(), nullable=True))
    op.add_column('cases', sa.Column('hearing_venue', sa.String(length=200), nullable=True))


def downgrade() -> None:
    op.drop_column('cases', 'hearing_venue')
    op.drop_column('cases', 'next_hearing_time')
