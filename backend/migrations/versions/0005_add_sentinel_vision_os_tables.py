"""add sentinel vision os polymorphic tables

Revision ID: 0003_sentinel_os
Revises: 872c138c1f7e
Create Date: 2026-11-13 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0005_sentinel_os'
down_revision: Union[str, None] = '0004_unknown_person_number'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. camera_asset_zones
    op.create_table(
        'camera_asset_zones',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('camera_id', sa.String(), nullable=False),
        sa.Column('zone_id', sa.String(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('zone_type', sa.String(), nullable=False, server_default='EQUIPMENT'),
        sa.Column('severity', sa.String(), nullable=False, server_default='CRITICAL'),
        sa.Column('normalized_polygon', sa.Text(), nullable=False),
        sa.Column('reach_mode', sa.String(), nullable=False, server_default='ANATOMICAL_TORSO'),
        sa.Column('reach_factor', sa.Float(), nullable=False, server_default='0.05'),
        sa.Column('min_reach_norm', sa.Float(), nullable=False, server_default='0.008'),
        sa.Column('policy_params', sa.Text(), nullable=True),
        sa.Column('config_version', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['camera_id'], ['cameras.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('camera_asset_zones', schema=None) as batch_op:
        batch_op.create_index('ix_camera_asset_zones_id', ['id'], unique=False)
        batch_op.create_index('ix_camera_asset_zones_camera_id', ['camera_id'], unique=False)
        batch_op.create_index('ix_camera_asset_zones_zone_id', ['zone_id'], unique=False)
        batch_op.create_index('ix_camera_asset_zones_zone_type', ['zone_type'], unique=False)

    # 2. telemetry_sessions
    op.create_table(
        'telemetry_sessions',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('camera_id', sa.String(), nullable=False),
        sa.Column('session_type', sa.String(), nullable=False, server_default='EQUIPMENT_OPERATION'),
        sa.Column('day', sa.Integer(), nullable=False),
        sa.Column('start_time', sa.DateTime(), nullable=False),
        sa.Column('end_time', sa.DateTime(), nullable=False),
        sa.Column('duration_sec', sa.Float(), nullable=False, server_default='1.0'),
        sa.Column('total_actions', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('primary_target', sa.String(), nullable=False),
        sa.Column('all_targets_operated', sa.Text(), nullable=True),
        sa.Column('is_compound', sa.Boolean(), nullable=False, server_default=sa.text('false')),
        sa.Column('severity', sa.String(), nullable=False, server_default='CRITICAL'),
        sa.Column('matched_operator_id', sa.String(), nullable=True),
        sa.Column('biometric_confidence', sa.Float(), nullable=True),
        sa.Column('attribution_tier', sa.String(), nullable=False, server_default='UNVERIFIED'),
        sa.Column('config_version_snapshot', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['camera_id'], ['cameras.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['matched_operator_id'], ['profiles.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('telemetry_sessions', schema=None) as batch_op:
        batch_op.create_index('ix_telemetry_sessions_id', ['id'], unique=False)
        batch_op.create_index('ix_telemetry_sessions_camera_id', ['camera_id'], unique=False)
        batch_op.create_index('ix_telemetry_sessions_session_type', ['session_type'], unique=False)
        batch_op.create_index('ix_telemetry_sessions_day', ['day'], unique=False)
        batch_op.create_index('ix_telemetry_sessions_start_time', ['start_time'], unique=False)
        batch_op.create_index('ix_telemetry_sessions_end_time', ['end_time'], unique=False)
        batch_op.create_index('ix_telemetry_sessions_matched_operator_id', ['matched_operator_id'], unique=False)

    # 3. telemetry_atoms
    op.create_table(
        'telemetry_atoms',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('session_id', sa.String(), nullable=False),
        sa.Column('zone_id', sa.String(), nullable=False),
        sa.Column('timestamp', sa.DateTime(), nullable=False),
        sa.Column('interaction_type', sa.String(), nullable=False),
        sa.Column('active_hand', sa.String(), nullable=True),
        sa.Column('min_wrist_distance_px', sa.Float(), nullable=False, server_default='0.0'),
        sa.Column('normalization_branch', sa.String(), nullable=False, server_default='TORSO_MIDPOINT'),
        sa.Column('scale_norm', sa.Float(), nullable=False, server_default='0.0'),
        sa.Column('reach_threshold_used', sa.Float(), nullable=False, server_default='0.0'),
        sa.Column('track_id', sa.String(), nullable=True),
        sa.Column('person_box_json', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['session_id'], ['telemetry_sessions.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('telemetry_atoms', schema=None) as batch_op:
        batch_op.create_index('ix_telemetry_atoms_id', ['id'], unique=False)
        batch_op.create_index('ix_telemetry_atoms_session_id', ['session_id'], unique=False)
        batch_op.create_index('ix_telemetry_atoms_zone_id', ['zone_id'], unique=False)
        batch_op.create_index('ix_telemetry_atoms_timestamp', ['timestamp'], unique=False)

    # 4. event_evidence
    op.create_table(
        'event_evidence',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('session_id', sa.String(), nullable=False),
        sa.Column('atom_id', sa.String(), nullable=True),
        sa.Column('evidence_type', sa.String(), nullable=False),
        sa.Column('file_path', sa.String(), nullable=False),
        sa.Column('file_name', sa.String(), nullable=False),
        sa.Column('file_size_bytes', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('sha256_hash', sa.String(), nullable=True),
        sa.Column('view_type', sa.String(), nullable=True),
        sa.Column('face_quality_score', sa.Float(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['session_id'], ['telemetry_sessions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['atom_id'], ['telemetry_atoms.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('event_evidence', schema=None) as batch_op:
        batch_op.create_index('ix_event_evidence_id', ['id'], unique=False)
        batch_op.create_index('ix_event_evidence_session_id', ['session_id'], unique=False)
        batch_op.create_index('ix_event_evidence_atom_id', ['atom_id'], unique=False)
        batch_op.create_index('ix_event_evidence_evidence_type', ['evidence_type'], unique=False)
        batch_op.create_index('ix_event_evidence_sha256_hash', ['sha256_hash'], unique=False)


def downgrade() -> None:
    op.drop_table('event_evidence')
    op.drop_table('telemetry_atoms')
    op.drop_table('telemetry_sessions')
    op.drop_table('camera_asset_zones')
