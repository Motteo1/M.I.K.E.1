"""research_session table (P7-T05)

Revision ID: research_session_01
Revises: journal_entry_01
Create Date: 2026-10-31 00:00:00.000000

Phase 7 §8.5 (mike.research): on-demand research sessions. Stores the question,
the executed rounds, the cited findings, the memo and the optional Tier-1
`research_memo_save` proposal. ``saved_kb_id`` stays NULL unless a later
approval actually saves the memo — the agent never auto-saves.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'research_session_01'
down_revision: Union[str, None] = 'journal_entry_01'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'research_session',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('question', sa.Text(), nullable=False),
        sa.Column('rounds_json', sa.Text(), nullable=False),
        sa.Column('findings_json', sa.Text(), nullable=False),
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
    op.create_index('ix_research_session_user_id', 'research_session', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_research_session_user_id', table_name='research_session')
    op.drop_table('research_session')
