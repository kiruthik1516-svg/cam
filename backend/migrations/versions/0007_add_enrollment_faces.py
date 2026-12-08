"""add encrypted enrolment face crops

Revision ID: 0007_enrollment_faces
Revises: 0006_ppe_safety
Create Date: 2026-11-20 10:00:00.000000

One encrypted face crop per enrolment photo (backend/enrollment_faces.py), so a face-model upgrade can
re-compute fingerprints without re-photographing people. The backend also creates this table at startup
(Base.metadata.create_all), so this migration skips it when it already exists.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0007_enrollment_faces'
down_revision: Union[str, None] = '0006_ppe_safety'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table('enrollment_faces'):
        return
    op.create_table(
        'enrollment_faces',
        sa.Column('id', sa.String(), primary_key=True),
        sa.Column('profile_id', sa.String(), sa.ForeignKey('profiles.id', ondelete='CASCADE'), nullable=False),
        sa.Column('embedding_id', sa.String(), nullable=True),
        sa.Column('source', sa.String(), nullable=False, server_default='upload'),
        sa.Column('image_encrypted', sa.LargeBinary(), nullable=False),
        sa.Column('key_id', sa.String(), nullable=False),
        sa.Column('width', sa.Integer(), nullable=True),
        sa.Column('height', sa.Integer(), nullable=True),
        sa.Column('landmarks', sa.Text(), nullable=True),
        sa.Column('detection_model_version', sa.String(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_enrollment_faces_id', 'enrollment_faces', ['id'])
    op.create_index('ix_enrollment_faces_profile_id', 'enrollment_faces', ['profile_id'])


def downgrade() -> None:
    op.drop_index('ix_enrollment_faces_profile_id', table_name='enrollment_faces')
    op.drop_index('ix_enrollment_faces_id', table_name='enrollment_faces')
    op.drop_table('enrollment_faces')
