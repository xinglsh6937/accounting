"""migrate merchant_memory to category_rules, drop legacy tables

Revision ID: 73c7ad4dfa66
Revises: 239bcae29ce6
Create Date: 2026-05-24 12:24:23.211382

"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '73c7ad4dfa66'
down_revision: str | None = '239bcae29ce6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. 把 merchant_memory 迁到 category_rules
    #    keyword=merchant_name, match_field='counter_party', priority=30
    #    (低于 seed 规则 60-100，让显式规则优先)
    op.execute(
        """
        INSERT OR IGNORE INTO category_rules
            (keyword, match_field, target_category_id, priority, note,
             created_at, updated_at)
        SELECT
            merchant_name,
            'counter_party',
            category_id,
            30,
            '从商户记忆迁移',
            CURRENT_TIMESTAMP,
            CURRENT_TIMESTAMP
        FROM merchant_memory
        WHERE category_id IS NOT NULL
        """
    )

    # 2. 删 merchant_memory
    op.drop_index("idx_merchant_memory_cat", table_name="merchant_memory")
    op.drop_table("merchant_memory")

    # 3. 删 channel_category_mapping
    op.drop_table("channel_category_mapping")


def downgrade() -> None:
    # 重建 channel_category_mapping
    op.create_table(
        "channel_category_mapping",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source_channel", sa.String(), nullable=False),
        sa.Column("source_category", sa.String(), nullable=False),
        sa.Column("target_category_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False,
                  server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["target_category_id"], ["categories.id"],
            name="fk_channel_mapping_category",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source_channel", "source_category",
            name="uq_channel_mapping_channel_category",
        ),
    )

    # 重建 merchant_memory
    op.create_table(
        "merchant_memory",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("merchant_name", sa.String(), nullable=False),
        sa.Column("category_id", sa.Integer(), nullable=False),
        sa.Column("hit_count", sa.Integer(), nullable=False),
        sa.Column("last_used_at", sa.DateTime(), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("created_at", sa.DateTime(), nullable=False,
                  server_default=sa.func.now()),
        sa.ForeignKeyConstraint(
            ["category_id"], ["categories.id"],
            name="fk_merchant_memory_category",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("merchant_name", name="uq_merchant_memory_name"),
    )
    op.create_index(
        "idx_merchant_memory_cat", "merchant_memory", ["category_id"]
    )
    # 注：不还原数据
