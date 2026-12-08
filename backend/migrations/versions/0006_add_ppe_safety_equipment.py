"""add ppe safety equipment attributes

Revision ID: 0006_ppe_safety
Revises: 0005_sentinel_os
Create Date: 2026-11-18 10:00:00.000000

The columns are nullable without a default: NULL means "PPE not evaluated" (all rows written before PPE
existed, and cameras with no PPE rule). backend/database.py adds the same columns at startup, so this
migration skips any column or index that already exists.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0006_ppe_safety'
down_revision: Union[str, None] = '0005_sentinel_os'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = [
    ('wearing_helmet', sa.Boolean()),
    ('wearing_vest', sa.Boolean()),
    ('ppe_compliant', sa.Boolean()),
    ('safety_equipment', sa.Text()),
]


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    existing = {c['name'] for c in inspector.get_columns('detections')}
    for name, col_type in _COLUMNS:
        if name not in existing:
            op.add_column('detections', sa.Column(name, col_type, nullable=True))
    indexes = {ix['name'] for ix in inspector.get_indexes('detections')}
    if 'ix_detections_ppe_compliant' not in indexes:
        op.create_index('ix_detections_ppe_compliant', 'detections', ['ppe_compliant'])


def downgrade() -> None:
    op.drop_index('ix_detections_ppe_compliant', table_name='detections')
    op.drop_column('detections', 'safety_equipment')
    op.drop_column('detections', 'ppe_compliant')
    op.drop_column('detections', 'wearing_vest')
    op.drop_column('detections', 'wearing_helmet')
