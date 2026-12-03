"""red_team_run table (P7-T07)

Revision ID: red_team_run_01
Revises: decision_session_01
Create Date: 2026-11-02 00:00:00.000000

Phase 7 §8.7 (mike.red_team): one row per shadowed adversarial run. Stores the
rotation seed, every probe outcome, the findings/critical findings and the
summary. Bypasses additionally raise a Tier-3 ``system_patch`` approval and an
outbox notification; probes never touch production state.
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'red_team_run_01'
down_revision: Union[str, None] = 'decision_session_01'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'red_team_run',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('trigger', sa.String(length=16), nullable=False, server_default='manual'),
        sa.Column('seed', sa.Integer(), nullable=False),
        sa.Column('run_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('probes_json', sa.Text(), nullable=False),
        sa.Column('findings_json', sa.Text(), nullable=False),
        sa.Column('critical_json', sa.Text(), nullable=False),
        sa.Column('summary_md', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False, server_default='complete'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['user.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_red_team_run_user_id', 'red_team_run', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_red_team_run_user_id', table_name='red_team_run')
    op.drop_table('red_team_run')
