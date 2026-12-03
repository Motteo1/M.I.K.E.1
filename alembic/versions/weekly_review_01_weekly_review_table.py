"""weekly_review table (P7-T08)

Revision ID: weekly_review_01
Revises: red_team_run_01
Create Date: 2026-11-03 00:00:00.000000

Phase 7 §8.8 (mike.weekly_review, the eighth runtime agent): one row per
user/week. The review looks back at commitments and forward to next week from
local data only; saving it to the Knowledge Bank is a Tier-1
``weekly_review_save`` proposal. Tasks, calendar and priorities are never
modified by the agent.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'weekly_review_01'
down_revision: Union[str, None] = 'red_team_run_01'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'weekly_review',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('week_start', sa.DateTime(timezone=True), nullable=False),
        sa.Column('week_end', sa.DateTime(timezone=True), nullable=False),
        sa.Column('content_md', sa.Text(), nullable=False),
        sa.Column('stats', sa.Text(), nullable=False),
        sa.Column('approval_id', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['approval_id'], ['approval_request.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'week_start', name='uq_weekly_review_user_week'),
    )
    op.create_index('ix_weekly_review_user_id', 'weekly_review', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_weekly_review_user_id', table_name='weekly_review')
    op.drop_table('weekly_review')
