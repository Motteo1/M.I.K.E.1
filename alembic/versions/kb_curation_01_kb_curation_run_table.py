"""kb_curation_run table (P7-T03)

Revision ID: kb_curation_01
Revises: meeting_prep_01
Create Date: 2026-10-29 00:00:00.000000

Phase 7 §8.3 (mike.kb_curator): one row per weekly/manual curation run —
detector counts, the full weekly report JSON (duplicates/stale/orphans/gaps),
the created batch ids and the human summary. Clean runs are recorded too (the
spec requires a clean-run audit trail instead of an empty batch).
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'kb_curation_01'
down_revision: Union[str, None] = 'meeting_prep_01'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'kb_curation_run',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('run_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('duplicates_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('stale_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('orphans_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('gaps_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('report_json', sa.Text(), nullable=False),
        sa.Column('batches_json', sa.Text(), nullable=False, server_default='[]'),
        sa.Column('summary_md', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_kb_curation_run_user_id', 'kb_curation_run', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_kb_curation_run_user_id', table_name='kb_curation_run')
    op.drop_table('kb_curation_run')
