"""inbox triage columns + triage_batch view (P7-T01)

Revision ID: triage_inbox_01
Revises: a7f1c2d4e5b6
Create Date: 2026-10-27 00:00:00.000000

Phase 7 §8.1 (mike.inbox_triage):
- ``inbox_message.triage_label`` VARCHAR(32) NULL — last classification.
- ``inbox_message.triaged_at``   TIMESTAMPTZ NULL — last triage time.
- ``triage_batch`` VIEW over ``approval_batch``: batches holding at least one
  ``inbox_triage%`` approval_request — the approval-card read surface for
  triage runs. Views are raw SQL (not part of Base.metadata / table parity).
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'triage_inbox_01'
down_revision: Union[str, None] = 'a7f1c2d4e5b6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('inbox_message', schema=None) as batch_op:
        batch_op.add_column(sa.Column('triage_label', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('triaged_at', sa.DateTime(timezone=True), nullable=True))
    op.execute(
        "CREATE VIEW triage_batch AS "
        "SELECT b.id, b.user_id, b.title, b.description, b.max_tier, b.size, b.status, "
        "b.created_at, b.resolved_at "
        "FROM approval_batch b WHERE EXISTS ("
        "SELECT 1 FROM approval_request r "
        "WHERE r.batch_id = b.id AND r.action_type LIKE 'inbox_triage%')"
    )


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS triage_batch")
    with op.batch_alter_table('inbox_message', schema=None) as batch_op:
        batch_op.drop_column('triaged_at')
        batch_op.drop_column('triage_label')
