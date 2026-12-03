"""decision_session table (P7-T06)

Revision ID: decision_session_01
Revises: research_session_01
Create Date: 2026-11-01 00:00:00.000000

Phase 7 §8.6 (mike.decision_support): on-demand decision structuring. Stores
the question, extracted options, the four evidence groups, the gaps, the memo
and the optional Tier-1 ``decision_memo_save`` proposal. ``saved_kb_id`` stays
NULL unless a later approval saves the memo — the agent only ever proposes and
never mutates tasks, calendar or email.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'decision_session_01'
down_revision: Union[str, None] = 'research_session_01'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'decision_session',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('question', sa.Text(), nullable=False),
        sa.Column('options_json', sa.Text(), nullable=False),
        sa.Column('evidence_json', sa.Text(), nullable=False),
        sa.Column('gaps_json', sa.Text(), nullable=False),
        sa.Column('memo_md', sa.Text(), nullable=False),
        sa.Column('saved_kb_id', sa.Uuid(), nullable=True),
        sa.Column('approval_id', sa.Uuid(), nullable=True),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='complete'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['saved_kb_id'], ['knowledge_item.id']),
        sa.ForeignKeyConstraint(['approval_id'], ['approval_request.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_decision_session_user_id', 'decision_session', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_decision_session_user_id', table_name='decision_session')
    op.drop_table('decision_session')
