"""schedule manager table (P6-T08): scheduled_activity

Revision ID: a7f1c2d4e5b6
Revises: 68fae8433f0f
Create Date: 2026-10-09 00:00:00.000000

Adds the ``scheduled_activity`` table for the schedule manager over the
calendar (Phase A of the schedule-manager recommendation): a user/agent
activity record the resolver places into free time, with fixed/flexible
semantics, optional calendar-event and task links, and an approval FK for
Tier-gated reschedules.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import mike_common.db.types  # noqa: F401  (custom types referenced below)


# revision identifiers, used by Alembic.
revision: str = 'a7f1c2d4e5b6'
down_revision: Union[str, None] = '68fae8433f0f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('scheduled_activity',
    sa.Column('user_id', mike_common.db.types.GUID(length=32), nullable=False),
    sa.Column('title', sa.String(length=512), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('desired_start', sa.DateTime(timezone=True), nullable=False),
    sa.Column('desired_end', sa.DateTime(timezone=True), nullable=False),
    sa.Column('scheduled_start', sa.DateTime(timezone=True), nullable=True),
    sa.Column('scheduled_end', sa.DateTime(timezone=True), nullable=True),
    sa.Column('flexibility', sa.String(length=16), nullable=False),
    sa.Column('resolution_status', sa.String(length=16), nullable=False),
    sa.Column('priority', sa.SmallInteger(), nullable=False),
    sa.Column('respect_quiet_hours', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('linked_calendar_event_id', mike_common.db.types.GUID(length=32), nullable=True),
    sa.Column('linked_task_id', mike_common.db.types.GUID(length=32), nullable=True),
    sa.Column('approval_id', mike_common.db.types.GUID(length=32), nullable=True),
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('created_at', mike_common.db.types.TIMESTAMPZ(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.Column('updated_at', mike_common.db.types.TIMESTAMPZ(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
    sa.ForeignKeyConstraint(['approval_id'], ['approval_request.id'], name=op.f('fk_scheduled_activity_approval_id_approval_request')),
    sa.ForeignKeyConstraint(['linked_calendar_event_id'], ['calendar_event.id'], name=op.f('fk_scheduled_activity_linked_calendar_event_id_calendar_event')),
    sa.ForeignKeyConstraint(['linked_task_id'], ['task.id'], name=op.f('fk_scheduled_activity_linked_task_id_task')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_scheduled_activity'))
    )
    with op.batch_alter_table('scheduled_activity', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_scheduled_activity_user_id'), ['user_id'], unique=False)
        batch_op.create_index('ix_scheduled_activity_user_status', ['user_id', 'resolution_status'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('scheduled_activity', schema=None) as batch_op:
        batch_op.drop_index('ix_scheduled_activity_user_status')
        batch_op.drop_index(batch_op.f('ix_scheduled_activity_user_id'))

    op.drop_table('scheduled_activity')
