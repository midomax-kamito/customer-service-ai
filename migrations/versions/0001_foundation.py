"""foundation: workspace, auth, config engine, channels, conversations, usage

Scope note (M21): this migration carries only the columns that are certain and
cheap. Two groups are deliberately left out and land in the phase that verifies
them, because an `ADD COLUMN ... NULL` is a routine Alembic cost, not an accident
worth front-loading:

  * message.rating* / corrected_content  -> Phase 06 migration, after the rating
    UI is verified.
  * Meta handoff mechanism columns (messenger_takeover_app_id and friends)
    -> Phase 05 migration, after Conversation Routing is verified against the
    live API, whose behaviour changed in 08/2026.

Revision ID: 0001
Revises: 
Create Date: 2026-08-20 13:59:52.327002
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0001'
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # pgvector is needed from Phase 02 onward; creating it here means the
    # extension exists before any migration tries to declare a vector column.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table('app_user',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('email', sa.String(length=255), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=False),
    sa.Column('full_name', sa.String(length=255), nullable=True),
    sa.Column('role', sa.String(length=20), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('workspace_id', sa.BigInteger(), server_default='1', nullable=False),
    sa.CheckConstraint("role IN ('admin','editor')", name='ck_app_user_role'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_app_user_email'), 'app_user', ['email'], unique=True)
    op.create_table('channel',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('type', sa.String(length=20), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('external_id', sa.String(length=120), nullable=True),
    sa.Column('is_enabled', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('credentials_encrypted', sa.LargeBinary(), nullable=True),
    sa.Column('key_version', sa.SmallInteger(), server_default='1', nullable=False),
    sa.Column('settings_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('daily_token_budget_override', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('workspace_id', sa.BigInteger(), server_default='1', nullable=False),
    sa.CheckConstraint("type IN ('web','messenger','instagram','zalo','tiktok')", name='ck_channel_type'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('type', 'external_id', name='uq_channel_type_external')
    )
    op.create_index(op.f('ix_channel_type'), 'channel', ['type'], unique=False)
    op.create_table('workspace',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('agent_config_version',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('version_no', sa.BigInteger(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=True),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('parent_version_id', sa.BigInteger(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('created_by', sa.BigInteger(), nullable=True),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('published_by', sa.BigInteger(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('workspace_id', sa.BigInteger(), server_default='1', nullable=False),
    sa.CheckConstraint("status IN ('draft','published','archived')", name='ck_config_status'),
    sa.ForeignKeyConstraint(['created_by'], ['app_user.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['parent_version_id'], ['agent_config_version.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['published_by'], ['app_user.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('workspace_id', 'version_no', name='uq_config_version_no')
    )
    op.create_index(op.f('ix_agent_config_version_status'), 'agent_config_version', ['status'], unique=False)
    op.create_index('uq_config_single_published', 'agent_config_version', ['workspace_id'], unique=True, postgresql_where=sa.text("status = 'published'"))
    op.create_table('channel_daily_usage',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('channel_id', sa.BigInteger(), nullable=False),
    sa.Column('usage_date', sa.Date(), nullable=False),
    sa.Column('tokens_in', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('tokens_out', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('cost_vnd', sa.Numeric(precision=14, scale=2), server_default='0', nullable=False),
    sa.Column('message_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('workspace_id', sa.BigInteger(), server_default='1', nullable=False),
    sa.ForeignKeyConstraint(['channel_id'], ['channel.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('channel_id', 'usage_date', name='uq_channel_daily_usage')
    )
    op.create_table('inbound_event',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('channel_id', sa.BigInteger(), nullable=False),
    sa.Column('external_event_id', sa.String(length=200), nullable=False),
    sa.Column('received_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('payload_hash', sa.String(length=64), nullable=True),
    sa.ForeignKeyConstraint(['channel_id'], ['channel.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('channel_id', 'external_event_id', name='uq_inbound_event')
    )
    op.create_table('user_session',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('user_id', sa.BigInteger(), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ip', sa.String(length=64), nullable=True),
    sa.Column('user_agent', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['app_user.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_user_session_token_hash'), 'user_session', ['token_hash'], unique=True)
    op.create_index(op.f('ix_user_session_user_id'), 'user_session', ['user_id'], unique=False)
    op.create_table('config_audit_log',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('config_version_id', sa.BigInteger(), nullable=True),
    sa.Column('action', sa.String(length=30), nullable=False),
    sa.Column('actor_user_id', sa.BigInteger(), nullable=True),
    sa.Column('diff_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('workspace_id', sa.BigInteger(), server_default='1', nullable=False),
    sa.CheckConstraint("action IN ('create_draft','update_draft','publish','rollback')", name='ck_config_audit_action'),
    sa.ForeignKeyConstraint(['actor_user_id'], ['app_user.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['config_version_id'], ['agent_config_version.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_config_audit_ws_created', 'config_audit_log', ['workspace_id', 'created_at'], unique=False)
    op.create_table('conversation',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('channel_id', sa.BigInteger(), nullable=False),
    sa.Column('channel_type', sa.String(length=20), nullable=False),
    sa.Column('external_thread_id', sa.String(length=160), nullable=True),
    sa.Column('external_user_id', sa.String(length=160), nullable=True),
    sa.Column('customer_name', sa.String(length=200), nullable=True),
    sa.Column('customer_phone', sa.String(length=32), nullable=True),
    sa.Column('status', sa.String(length=24), server_default='active', nullable=False),
    sa.Column('handoff_reason', sa.String(length=120), nullable=True),
    sa.Column('handoff_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('bot_reply_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('summary_text', sa.Text(), nullable=True),
    sa.Column('summary_upto_message_id', sa.BigInteger(), nullable=True),
    sa.Column('config_version_id', sa.BigInteger(), nullable=True),
    sa.Column('last_message_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_customer_message_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('meta_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('workspace_id', sa.BigInteger(), server_default='1', nullable=False),
    sa.CheckConstraint("status IN ('active','handoff_pending','handoff_human','closed')", name='ck_conversation_status'),
    sa.ForeignKeyConstraint(['channel_id'], ['channel.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['config_version_id'], ['agent_config_version.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('channel_id', 'external_thread_id', name='uq_conversation_thread')
    )
    op.create_index(op.f('ix_conversation_channel_id'), 'conversation', ['channel_id'], unique=False)
    op.create_index(op.f('ix_conversation_status'), 'conversation', ['status'], unique=False)
    op.create_index('ix_conversation_ws_last_message', 'conversation', ['workspace_id', 'last_message_at'], unique=False)
    op.create_table('message',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('conversation_id', sa.UUID(), nullable=False),
    sa.Column('role', sa.String(length=16), nullable=False),
    sa.Column('content', sa.Text(), nullable=True),
    sa.Column('tool_calls_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('external_message_id', sa.String(length=160), nullable=True),
    sa.Column('config_version_id', sa.BigInteger(), nullable=True),
    sa.Column('model', sa.String(length=120), nullable=True),
    sa.Column('tokens_in', sa.Integer(), nullable=True),
    sa.Column('tokens_out', sa.Integer(), nullable=True),
    sa.Column('latency_ms', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('workspace_id', sa.BigInteger(), server_default='1', nullable=False),
    sa.CheckConstraint("role IN ('user','assistant','tool','system','note')", name='ck_message_role'),
    sa.ForeignKeyConstraint(['config_version_id'], ['agent_config_version.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['conversation_id'], ['conversation.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_message_conversation_created', 'message', ['conversation_id', 'created_at'], unique=False)
    op.create_table('llm_usage',
    sa.Column('id', sa.BigInteger(), nullable=False),
    sa.Column('channel_id', sa.BigInteger(), nullable=True),
    sa.Column('conversation_id', sa.UUID(), nullable=True),
    sa.Column('message_id', sa.BigInteger(), nullable=True),
    sa.Column('provider', sa.String(length=50), nullable=False),
    sa.Column('model', sa.String(length=120), nullable=False),
    sa.Column('purpose', sa.String(length=20), nullable=False),
    sa.Column('tokens_in', sa.Integer(), server_default='0', nullable=False),
    sa.Column('tokens_out', sa.Integer(), server_default='0', nullable=False),
    sa.Column('cached_tokens', sa.Integer(), server_default='0', nullable=False),
    sa.Column('unit_price_snapshot', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('cost_usd', sa.Numeric(precision=12, scale=6), nullable=True),
    sa.Column('cost_vnd', sa.Numeric(precision=14, scale=2), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('workspace_id', sa.BigInteger(), server_default='1', nullable=False),
    sa.CheckConstraint("purpose IN ('chat','embedding','summary','scenario')", name='ck_llm_usage_purpose'),
    sa.ForeignKeyConstraint(['channel_id'], ['channel.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['conversation_id'], ['conversation.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['message_id'], ['message.id'], ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_llm_usage_conversation', 'llm_usage', ['conversation_id'], unique=False)
    op.create_index('ix_llm_usage_ws_created', 'llm_usage', ['workspace_id', 'created_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_llm_usage_ws_created', table_name='llm_usage')
    op.drop_index('ix_llm_usage_conversation', table_name='llm_usage')
    op.drop_table('llm_usage')
    op.drop_index('ix_message_conversation_created', table_name='message')
    op.drop_table('message')
    op.drop_index('ix_conversation_ws_last_message', table_name='conversation')
    op.drop_index(op.f('ix_conversation_status'), table_name='conversation')
    op.drop_index(op.f('ix_conversation_channel_id'), table_name='conversation')
    op.drop_table('conversation')
    op.drop_index('ix_config_audit_ws_created', table_name='config_audit_log')
    op.drop_table('config_audit_log')
    op.drop_index(op.f('ix_user_session_user_id'), table_name='user_session')
    op.drop_index(op.f('ix_user_session_token_hash'), table_name='user_session')
    op.drop_table('user_session')
    op.drop_table('inbound_event')
    op.drop_table('channel_daily_usage')
    op.drop_index('uq_config_single_published', table_name='agent_config_version', postgresql_where=sa.text("status = 'published'"))
    op.drop_index(op.f('ix_agent_config_version_status'), table_name='agent_config_version')
    op.drop_table('agent_config_version')
    op.drop_table('workspace')
    op.drop_index(op.f('ix_channel_type'), table_name='channel')
    op.drop_table('channel')
    op.drop_index(op.f('ix_app_user_email'), table_name='app_user')
    op.drop_table('app_user')
