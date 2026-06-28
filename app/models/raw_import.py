"""原始数据层：raw_imports。详见 docs/data-model.md §2.5。"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class RawImport(Base):
    """解析后的每一行原始账单数据，原原本本保留，用于审计与可重算。

    不参与统计 / 余额 / 对账。
    """

    __tablename__ = "raw_imports"

    id: Mapped[int] = mapped_column(primary_key=True)
    import_batch_id: Mapped[int] = mapped_column(
        ForeignKey("import_batches.id"), nullable=False
    )
    source_channel: Mapped[str] = mapped_column(String, nullable=False)
    source_file_name: Mapped[str] = mapped_column(String, nullable=False)
    source_period_start: Mapped[date | None] = mapped_column(Date)
    source_period_end: Mapped[date | None] = mapped_column(Date)
    # 该笔在原文件中的行号（去掉头部后）
    row_index: Mapped[int] = mapped_column(Integer, nullable=False)

    # 抽出的常用字段，便于查询 / 关联
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    source_order_id: Mapped[str | None] = mapped_column(String)
    source_merchant_order_id: Mapped[str | None] = mapped_column(String)

    # JSON：完整原始字段
    raw_data: Mapped[str] = mapped_column(Text, nullable=False)

    # 'created' | 'deduplicated' | 'filtered'
    # | 'merged_as_refund' | 'unmatched_refund'
    import_action: Mapped[str] = mapped_column(String, nullable=False)

    linked_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL")
    )

    # 过滤 / 未匹配等场景的原因说明
    reason: Mapped[str | None] = mapped_column(String)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "import_action IN "
            "('created','deduplicated','filtered',"
            "'merged_as_refund','unmatched_refund')",
            name="import_action_valid",
        ),
        Index("idx_raw_batch", "import_batch_id"),
        Index("idx_raw_linked", "linked_transaction_id"),
        Index("idx_raw_source_order", "source_channel", "source_order_id"),
        Index("idx_raw_occurred_at", "occurred_at"),
    )
