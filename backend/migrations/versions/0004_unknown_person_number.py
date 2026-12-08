"""add unknown_person_number to detections

Revision ID: 0004_unknown_person_number
Revises: 872c138c1f7e
Create Date: 2026-10-15 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0004_unknown_person_number'
down_revision: Union[str, None] = '872c138c1f7e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Column already exists in remote database
    pass


def downgrade() -> None:
    pass
