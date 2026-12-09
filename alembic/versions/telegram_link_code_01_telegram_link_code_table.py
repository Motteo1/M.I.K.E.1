"""telegram_link_code table (telegram channel wiring)

Revision ID: telegram_link_code_01
Revises: weekly_review_01
Create Date: 2026-12-09 00:00:00.000000

One row per one-time Telegram link code. The UI shows the plain code once;
only its SHA-256 hash is stored. A code expires after ten minutes and is
marked used when a chat redeems it, so it cannot bind two chats.
"""
from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa

import mike_common.db.types
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'telegram_link_code_01'
down_revision: str | None = 'weekly_review_01'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'telegram_link_code',
        sa.Column('user_id', mike_common.db.types.GUID(length=32), nullable=False),
        sa.Column('code_hash', sa.String(length=255), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('created_at', mike_common.db.types.TIMESTAMPZ(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.Column('updated_at', mike_common.db.types.TIMESTAMPZ(), server_default=sa.text('(CURRENT_TIMESTAMP)'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['user.id'], name=op.f('fk_telegram_link_code_user_id_user')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_telegram_link_code')),
        sa.UniqueConstraint('code_hash', name=op.f('uq_telegram_link_code_code_hash')),
    )
    with op.batch_alter_table('telegram_link_code', schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f('ix_telegram_link_code_user_id'), ['user_id'], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table('telegram_link_code', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_telegram_link_code_user_id'))

    op.drop_table('telegram_link_code')
