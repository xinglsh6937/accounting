"""账户表。详见 docs/data-model.md §2.1。"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Integer,
    Numeric,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Account(Base):
    """资金账户：资产类（储蓄卡/余额）或负债类（信用卡/花呗）。"""

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    # 'asset' | 'liability'
    account_type: Mapped[str] = mapped_column(String, nullable=False)
    # saving_card | alipay_balance | wechat_change | credit_card |
    # huabei | jd_baitiao | proxy_payment | other
    sub_type: Mapped[str] = mapped_column(String, nullable=False)
    currency: Mapped[str] = mapped_column(String, nullable=False, default="CNY")

    opening_balance: Mapped[Decimal] = mapped_column(
        Numeric(14, 2), nullable=False, default=Decimal("0")
    )
    opening_date: Mapped[date | None] = mapped_column(Date)

    # 'active' | 'inactive'
    status: Mapped[str] = mapped_column(String, nullable=False, default="active")

    # 信用卡专属字段，其它账户为 NULL
    statement_day: Mapped[int | None] = mapped_column(Integer)
    due_day: Mapped[int | None] = mapped_column(Integer)
    credit_limit: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))

    # JSON 数组字符串：解析时用于把"支付方式"字段映射到本账户
    match_keys: Mapped[str] = mapped_column(String, nullable=False, default="[]")

    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    note: Mapped[str | None] = mapped_column(String)

    # 对账：账单上的期末余额 + 截止日期。
    # 用户从最近一份账单录入这两个字段，前端展示「系统计算余额 vs 期末余额」差异。
    statement_balance: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    statement_balance_date: Mapped[date | None] = mapped_column(Date)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "account_type IN ('asset','liability')", name="account_type_valid"
        ),
        CheckConstraint("status IN ('active','inactive')", name="status_valid"),
        CheckConstraint(
            "statement_day IS NULL OR (statement_day BETWEEN 1 AND 28)",
            name="statement_day_valid",
        ),
        CheckConstraint(
            "due_day IS NULL OR (due_day BETWEEN 1 AND 28)", name="due_day_valid"
        ),
    )
