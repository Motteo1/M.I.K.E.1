"""meeting_brief table (P7-T02)

Revision ID: meeting_prep_01
Revises: triage_inbox_01
Create Date: 2026-10-28 00:00:00.000000

Phase 7 §8.2 (mike.meeting_prep): one durable briefing per calendar event —
``briefing_md`` (the markdown block), ``briefing_json`` (structured refs),
``status`` (ready/archived), and an optional Tier-1 briefing-email approval
link. Unique per event: a re-run regenerates in place instead of duplicating.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'meeting_prep_01'
down_revision: Union[str, None] = 'triage_inbox_01'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'meeting_brief',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('event_id', sa.Uuid(), nullable=False),
        sa.Column('briefing_md', sa.Text(), nullable=False),
        sa.Column('briefing_json', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='ready'),
        sa.Column('generated_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('approval_id', sa.Uuid(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['event_id'], ['calendar_event.id']),
        sa.ForeignKeyConstraint(['approval_id'], ['approval_request.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('event_id', name='uq_meeting_brief_event'),
    )
    op.create_index('ix_meeting_brief_user_id', 'meeting_brief', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_meeting_brief_user_id', table_name='meeting_brief')
    op.drop_table('meeting_brief')
