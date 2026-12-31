"""SQLite baseline: the schema of 2.0, created from the models

Curio 2.0 keeps its data in an SQLite file. Its migration history starts here;
the PostgreSQL history of 1.x ends at the revision app.core.postgres_copy
expects. Later migrations go on top of this one and are written for SQLite
(batch operations for changing columns or constraints).

Revision ID: 0a1b2c3d4e5f
Revises:
Create Date: 2027-01-01 00:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '0a1b2c3d4e5f'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('instance_settings',
    sa.Column('key', sa.String(length=100), nullable=False),
    sa.Column('value', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('key')
    )
    op.create_table('system_status',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('ai_last_success_at', sa.DateTime(), nullable=True),
    sa.Column('ai_last_error_kind', sa.String(), nullable=True),
    sa.Column('ai_last_error_at', sa.DateTime(), nullable=True),
    sa.Column('ai_failing_since', sa.DateTime(), nullable=True),
    sa.Column('storage_full_since', sa.DateTime(), nullable=True),
    sa.Column('mailbox_last_success_at', sa.DateTime(), nullable=True),
    sa.Column('mailbox_last_error_kind', sa.String(), nullable=True),
    sa.Column('mailbox_last_error_at', sa.DateTime(), nullable=True),
    sa.Column('mailbox_failing_since', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('sub', sa.String(), nullable=False),
    sa.Column('email', sa.String(), nullable=False),
    sa.Column('name', sa.String(), nullable=True),
    sa.Column('picture', sa.String(), nullable=True),
    sa.Column('preferred_username', sa.String(), nullable=True),
    sa.Column('state', sa.String(length=20), server_default='active', nullable=False),
    sa.Column('is_admin', sa.Boolean(), server_default=sa.text('0'), nullable=False),
    sa.Column('ai_daily_limit', sa.Integer(), nullable=True),
    sa.Column('newsletter_token', sa.String(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('last_login', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_users_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_users_email'), ['email'], unique=True)
        batch_op.create_index(batch_op.f('ix_users_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_users_newsletter_token'), ['newsletter_token'], unique=True)
        batch_op.create_index(batch_op.f('ix_users_state'), ['state'], unique=False)
        batch_op.create_index(batch_op.f('ix_users_sub'), ['sub'], unique=True)

    op.create_table('ai_usage',
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('articles', sa.Integer(), server_default='0', nullable=False),
    sa.Column('tokens', sa.BigInteger(), server_default='0', nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', 'day')
    )
    op.create_table('categories',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('slug', sa.String(), nullable=False),
    sa.Column('description', sa.String(), nullable=True),
    sa.Column('display_order', sa.Integer(), nullable=True),
    sa.Column('is_deleted', sa.Boolean(), server_default=sa.text('(false)'), nullable=False),
    sa.Column('deleted_at', sa.DateTime(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('categories', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_categories_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_categories_is_deleted'), ['is_deleted'], unique=False)
        batch_op.create_index(batch_op.f('ix_categories_name'), ['name'], unique=False)
        batch_op.create_index(batch_op.f('ix_categories_user_id'), ['user_id'], unique=False)

    op.create_table('feeds',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('url', sa.String(), nullable=False),
    sa.Column('source_type', sa.String(), server_default='rss', nullable=False),
    sa.Column('title', sa.String(), nullable=True),
    sa.Column('topic_words', sa.String(), nullable=True),
    sa.Column('topic_language', sa.String(), nullable=True),
    sa.Column('topic_region', sa.String(), nullable=True),
    sa.Column('topic_site', sa.String(), nullable=True),
    sa.Column('source_title', sa.String(), nullable=True),
    sa.Column('description', sa.String(), nullable=True),
    sa.Column('is_active', sa.Boolean(), nullable=True),
    sa.Column('last_fetched', sa.DateTime(), nullable=True),
    sa.Column('last_error', sa.String(), nullable=True),
    sa.Column('last_error_at', sa.DateTime(), nullable=True),
    sa.Column('failing_since', sa.DateTime(), nullable=True),
    sa.Column('suggested_url', sa.String(), nullable=True),
    sa.Column('suggested_source_type', sa.String(), nullable=True),
    sa.Column('rediscovered_at', sa.DateTime(), nullable=True),
    sa.Column('fetch_interval', sa.Integer(), nullable=True),
    sa.Column('is_subscribed', sa.Boolean(), server_default=sa.text('0'), nullable=False),
    sa.Column('load_full_text', sa.Boolean(), server_default=sa.text('1'), nullable=False),
    sa.Column('newsletter_mode', sa.String(), nullable=True),
    sa.Column('is_personal', sa.Boolean(), server_default=sa.text('0'), nullable=False),
    sa.Column('subscribed_before_personal', sa.Boolean(), server_default=sa.text('0'), nullable=False),
    sa.Column('unsubscribe_url', sa.String(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('feeds', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_feeds_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_feeds_url'), ['url'], unique=False)
        batch_op.create_index(batch_op.f('ix_feeds_user_id'), ['user_id'], unique=False)

    op.create_table('held_emails',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('sender', sa.String(), nullable=False),
    sa.Column('sender_name', sa.String(), nullable=True),
    sa.Column('subject', sa.String(), nullable=True),
    sa.Column('sent_at', sa.DateTime(), nullable=True),
    sa.Column('message_key', sa.String(), nullable=False),
    sa.Column('raw', sa.LargeBinary(), nullable=False),
    sa.Column('received_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'message_key', name='uq_held_emails_user_message')
    )
    with op.batch_alter_table('held_emails', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_held_emails_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_held_emails_received_at'), ['received_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_held_emails_sender'), ['sender'], unique=False)
        batch_op.create_index(batch_op.f('ix_held_emails_user_id'), ['user_id'], unique=False)

    op.create_table('newspapers',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('date', sa.Date(), nullable=False),
    sa.Column('structure', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('newspapers', schema=None) as batch_op:
        batch_op.create_index('idx_user_newspaper_date', ['user_id', 'date'], unique=True)
        batch_op.create_index(batch_op.f('ix_newspapers_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_newspapers_date'), ['date'], unique=False)
        batch_op.create_index(batch_op.f('ix_newspapers_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_newspapers_user_id'), ['user_id'], unique=False)

    op.create_table('tags',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'name', name='uq_user_tag_name'),
    sqlite_autoincrement=True
    )
    with op.batch_alter_table('tags', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_tags_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_tags_name'), ['name'], unique=False)
        batch_op.create_index(batch_op.f('ix_tags_user_id'), ['user_id'], unique=False)

    op.create_table('user_settings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('key', sa.String(), nullable=False),
    sa.Column('value', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('user_settings', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_user_settings_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_user_settings_key'), ['key'], unique=False)
        batch_op.create_index(batch_op.f('ix_user_settings_user_id'), ['user_id'], unique=False)

    op.create_table('articles',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('feed_id', sa.Integer(), nullable=True),
    sa.Column('category_id', sa.Integer(), nullable=True),
    sa.Column('title', sa.String(), nullable=False),
    sa.Column('link', sa.String(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('content', sa.Text(), nullable=True),
    sa.Column('author', sa.String(), nullable=True),
    sa.Column('published_date', sa.DateTime(), nullable=True),
    sa.Column('publisher', sa.String(), nullable=True),
    sa.Column('llm_title', sa.String(), nullable=True),
    sa.Column('llm_subtitle', sa.String(), nullable=True),
    sa.Column('llm_summary', sa.Text(), nullable=True),
    sa.Column('llm_category_suggestion', sa.String(), nullable=True),
    sa.Column('image_urls', sa.JSON(), nullable=True),
    sa.Column('language', sa.String(), nullable=True),
    sa.Column('subject_en', sa.Text(), nullable=True),
    sa.Column('summary', sa.Text(), nullable=True),
    sa.Column('relevance_score', sa.Float(), nullable=True),
    sa.Column('user_vote', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('vote_updated_at', sa.DateTime(), nullable=True),
    sa.Column('adjusted_relevance_score', sa.Float(), nullable=True),
    sa.Column('score_adjustment_reason', sa.Text(), nullable=True),
    sa.Column('is_duplicate', sa.Boolean(), server_default=sa.text('(false)'), nullable=False),
    sa.Column('duplicate_of_id', sa.Integer(), nullable=True),
    sa.Column('update_of_id', sa.Integer(), nullable=True),
    sa.Column('title_embedding', sa.Text(), nullable=True),
    sa.Column('paywalled', sa.Boolean(), server_default=sa.text('(false)'), nullable=False),
    sa.Column('paywall_checked', sa.Boolean(), server_default=sa.text('(false)'), nullable=False),
    sa.Column('paywall_check_attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('full_text', sa.Text(), nullable=True),
    sa.Column('newsletter_html', sa.Text(), nullable=True),
    sa.Column('newspaper_appearances', sa.JSON(), nullable=True),
    sa.Column('is_read', sa.Boolean(), nullable=True),
    sa.Column('opened_at', sa.DateTime(), nullable=True),
    sa.Column('is_dismissed', sa.Boolean(), server_default=sa.text('(false)'), nullable=False),
    sa.Column('is_shown', sa.Boolean(), server_default=sa.text('(false)'), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['category_id'], ['categories.id'], ),
    sa.ForeignKeyConstraint(['duplicate_of_id'], ['articles.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['feed_id'], ['feeds.id'], ),
    sa.ForeignKeyConstraint(['update_of_id'], ['articles.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'link', name='uq_articles_user_link')
    )
    with op.batch_alter_table('articles', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_articles_category_id'), ['category_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_articles_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_articles_feed_id'), ['feed_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_articles_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_articles_link'), ['link'], unique=False)
        batch_op.create_index(batch_op.f('ix_articles_published_date'), ['published_date'], unique=False)
        batch_op.create_index('ix_articles_user_category', ['user_id', 'category_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_articles_user_id'), ['user_id'], unique=False)
        batch_op.create_index('ix_articles_user_published', ['user_id', 'published_date'], unique=False)

    op.create_table('source_preference_resets',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('feed_id', sa.Integer(), nullable=False),
    sa.Column('reset_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['feed_id'], ['feeds.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'feed_id', name='uq_source_preference_reset')
    )
    with op.batch_alter_table('source_preference_resets', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_source_preference_resets_feed_id'), ['feed_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_source_preference_resets_user_id'), ['user_id'], unique=False)

    op.create_table('article_opens',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('article_id', sa.Integer(), nullable=True),
    sa.Column('story_id', sa.Integer(), nullable=True),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('source_name', sa.Text(), nullable=True),
    sa.Column('embedding', sa.Text(), nullable=True),
    sa.Column('opened_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['article_id'], ['articles.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('article_opens', schema=None) as batch_op:
        batch_op.create_index('ix_article_opens_user_opened', ['user_id', 'opened_at'], unique=False)

    op.create_table('saved_articles',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=False),
    sa.Column('article_id', sa.Integer(), nullable=False),
    sa.Column('saved_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['article_id'], ['articles.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('user_id', 'article_id', name='uq_user_article')
    )
    with op.batch_alter_table('saved_articles', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_saved_articles_article_id'), ['article_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_saved_articles_id'), ['id'], unique=False)
        batch_op.create_index(batch_op.f('ix_saved_articles_saved_at'), ['saved_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_saved_articles_user_id'), ['user_id'], unique=False)

    op.create_table('saved_article_tags',
    sa.Column('saved_article_id', sa.Integer(), nullable=False),
    sa.Column('tag_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['saved_article_id'], ['saved_articles.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tag_id'], ['tags.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('saved_article_id', 'tag_id')
    )


def downgrade() -> None:
    op.drop_table('saved_article_tags')
    with op.batch_alter_table('saved_articles', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_saved_articles_user_id'))
        batch_op.drop_index(batch_op.f('ix_saved_articles_saved_at'))
        batch_op.drop_index(batch_op.f('ix_saved_articles_id'))
        batch_op.drop_index(batch_op.f('ix_saved_articles_article_id'))

    op.drop_table('saved_articles')
    with op.batch_alter_table('article_opens', schema=None) as batch_op:
        batch_op.drop_index('ix_article_opens_user_opened')

    op.drop_table('article_opens')
    with op.batch_alter_table('source_preference_resets', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_source_preference_resets_user_id'))
        batch_op.drop_index(batch_op.f('ix_source_preference_resets_feed_id'))

    op.drop_table('source_preference_resets')
    with op.batch_alter_table('articles', schema=None) as batch_op:
        batch_op.drop_index('ix_articles_user_published')
        batch_op.drop_index(batch_op.f('ix_articles_user_id'))
        batch_op.drop_index('ix_articles_user_category')
        batch_op.drop_index(batch_op.f('ix_articles_published_date'))
        batch_op.drop_index(batch_op.f('ix_articles_link'))
        batch_op.drop_index(batch_op.f('ix_articles_id'))
        batch_op.drop_index(batch_op.f('ix_articles_feed_id'))
        batch_op.drop_index(batch_op.f('ix_articles_created_at'))
        batch_op.drop_index(batch_op.f('ix_articles_category_id'))

    op.drop_table('articles')
    with op.batch_alter_table('user_settings', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_user_settings_user_id'))
        batch_op.drop_index(batch_op.f('ix_user_settings_key'))
        batch_op.drop_index(batch_op.f('ix_user_settings_id'))

    op.drop_table('user_settings')
    with op.batch_alter_table('tags', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_tags_user_id'))
        batch_op.drop_index(batch_op.f('ix_tags_name'))
        batch_op.drop_index(batch_op.f('ix_tags_id'))

    op.drop_table('tags')
    with op.batch_alter_table('newspapers', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_newspapers_user_id'))
        batch_op.drop_index(batch_op.f('ix_newspapers_id'))
        batch_op.drop_index(batch_op.f('ix_newspapers_date'))
        batch_op.drop_index(batch_op.f('ix_newspapers_created_at'))
        batch_op.drop_index('idx_user_newspaper_date')

    op.drop_table('newspapers')
    with op.batch_alter_table('held_emails', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_held_emails_user_id'))
        batch_op.drop_index(batch_op.f('ix_held_emails_sender'))
        batch_op.drop_index(batch_op.f('ix_held_emails_received_at'))
        batch_op.drop_index(batch_op.f('ix_held_emails_id'))

    op.drop_table('held_emails')
    with op.batch_alter_table('feeds', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_feeds_user_id'))
        batch_op.drop_index(batch_op.f('ix_feeds_url'))
        batch_op.drop_index(batch_op.f('ix_feeds_id'))

    op.drop_table('feeds')
    with op.batch_alter_table('categories', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_categories_user_id'))
        batch_op.drop_index(batch_op.f('ix_categories_name'))
        batch_op.drop_index(batch_op.f('ix_categories_is_deleted'))
        batch_op.drop_index(batch_op.f('ix_categories_id'))

    op.drop_table('categories')
    op.drop_table('ai_usage')
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_users_sub'))
        batch_op.drop_index(batch_op.f('ix_users_state'))
        batch_op.drop_index(batch_op.f('ix_users_newsletter_token'))
        batch_op.drop_index(batch_op.f('ix_users_id'))
        batch_op.drop_index(batch_op.f('ix_users_email'))
        batch_op.drop_index(batch_op.f('ix_users_created_at'))

    op.drop_table('users')
    op.drop_table('system_status')
    op.drop_table('instance_settings')
