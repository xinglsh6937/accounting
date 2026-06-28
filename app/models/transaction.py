"""业务主表：交易。详见 docs/data-model.md §2.4。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Transaction(Base):
    """去重后的真实业务交易。统计 / 余额 / 对账的唯一来源。"""

    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 'expense' | 'income' | 'transfer' | 'adjustment'
    type: Mapped[str] = mapped_column(String, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    # 永远 >= 0；仅 adjustment 允许负数
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String, nullable=False, default="CNY")

    # 账户字段：按 type 用不同字段
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    from_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    to_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))

    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"))

    counter_party: Mapped[str | None] = mapped_column(String)
    product_desc: Mapped[str | None] = mapped_column(String)
    note: Mapped[str | None] = mapped_column(String)

    # 退款：仅 expense 可能 > 0
    refunded_amount: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0")
    )
    # 'normal' | 'partial_refunded' | 'fully_refunded' | 'closed'
    status: Mapped[str] = mapped_column(String, nullable=False, default="normal")

    # 优惠备注（不影响金额）
    discounts: Mapped[str | None] = mapped_column(String)

    # 源数据追溯
    source_channel: Mapped[str] = mapped_column(String, nullable=False)
    source_order_id: Mapped[str | None] = mapped_column(String)
    source_merchant_order_id: Mapped[str | None] = mapped_column(String)

    import_batch_id: Mapped[int | None] = mapped_column(
        ForeignKey("import_batches.id")
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "type IN ('expense','income','transfer','adjustment')",
            name="type_valid",
        ),
        CheckConstraint(
            "status IN ('normal','partial_refunded','fully_refunded','closed')",
            name="status_valid",
        ),
        # type 决定哪些账户字段非空
        CheckConstraint(
            "(type IN ('expense','income','adjustment') "
            " AND account_id IS NOT NULL "
            " AND from_account_id IS NULL AND to_account_id IS NULL) "
            "OR "
            "(type = 'transfer' "
            " AND account_id IS NULL "
            " AND from_account_id IS NOT NULL AND to_account_id IS NOT NULL "
            " AND from_account_id != to_account_id)",
            name="account_fields_by_type",
        ),
        # 金额符号：仅 adjustment 允许负
        CheckConstraint(
            "type = 'adjustment' OR amount >= 0", name="amount_sign"
        ),
        # 退款只发生在 expense 上，且不超过原金额
        CheckConstraint("refunded_amount >= 0", name="refunded_non_negative"),
        CheckConstraint(
            "type = 'expense' OR refunded_amount = 0", name="refund_only_on_expense"
        ),
        CheckConstraint(
            "type != 'expense' OR refunded_amount <= amount",
            name="refund_within_amount",
        ),
        Index("idx_tx_occurred_at", "occurred_at"),
        Index("idx_tx_category", "category_id"),
        Index("idx_tx_project", "project_id"),
        Index("idx_tx_account", "account_id"),
        Index("idx_tx_from_account", "from_account_id"),
        Index("idx_tx_to_account", "to_account_id"),
        Index("idx_tx_batch", "import_batch_id"),
        # 去重：同渠道同订单号唯一（仅当订单号非空）
        Index(
            "idx_tx_source",
            "source_channel",
            "source_order_id",
            unique=True,
            sqlite_where=text("source_order_id IS NOT NULL"),
        ),
    )
