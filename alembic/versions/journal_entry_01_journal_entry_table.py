"""journal_entry table (P7-T04)

Revision ID: journal_entry_01
Revises: kb_curation_01
Create Date: 2026-10-30 00:00:00.000000

Phase 7 §8.4 (mike.reflection): one journal entry per user/period/period-start.
Re-running the same day (or week) updates that row instead of appending. The
Tier-1 KB-save proposal is linked through ``approval_id``; the entry itself is
always viewable without approving anything.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'journal_entry_01'
down_revision: Union[str, None] = 'kb_curation_01'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'journal_entry',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('period', sa.String(length=8), nullable=False),
        sa.Column('period_start', sa.DateTime(timezone=True), nullable=False),
        sa.Column('period_end', sa.DateTime(timezone=True), nullable=False),
        sa.Column('content_md', sa.Text(), nullable=False),
        sa.Column('sentiment', sa.String(length=16), nullable=False),
        sa.Column('cited_metrics', sa.Text(), nullable=False),
        sa.Column('approval_id', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['approval_id'], ['approval_request.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'user_id', 'period', 'period_start', name='uq_journal_user_period_start'
        ),
    )
    op.create_index('ix_journal_entry_user_id', 'journal_entry', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_journal_entry_user_id', table_name='journal_entry')
    op.drop_table('journal_entry')
