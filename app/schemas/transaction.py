"""交易相关 schema。"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class TransactionOut(BaseModel):
    """交易输出，含展示用的名称字段。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    type: str
    occurred_at: datetime
    amount: Decimal
    refunded_amount: Decimal
    # 净额 = amount - refunded_amount（路由填充）
    net_amount: Decimal = Decimal("0")
    currency: str
    status: str

    account_id: int | None = None
    from_account_id: int | None = None
    to_account_id: int | None = None
    category_id: int | None = None
    project_id: int | None = None

    counter_party: str | None = None
    product_desc: str | None = None
    note: str | None = None
    discounts: str | None = None

    source_channel: str
    source_order_id: str | None = None

    # 展示名称（路由填充）
    account_name: str | None = None
    from_account_name: str | None = None
    to_account_name: str | None = None
    category_name: str | None = None
    project_name: str | None = None


class TransactionUpdate(BaseModel):
    """编辑交易——所有字段可选。"""

    occurred_at: datetime | None = None
    amount: Decimal | None = None
    category_id: int | None = None
    project_id: int | None = None
    account_id: int | None = None
    from_account_id: int | None = None
    to_account_id: int | None = None
    note: str | None = None
    counter_party: str | None = None
    product_desc: str | None = None


class TransactionList(BaseModel):
    """交易分页列表。"""

    items: list[TransactionOut]
    total: int
    limit: int
    offset: int


class TransactionCreate(BaseModel):
    """手动记一笔（收入 / 支出 / 转账）。"""

    type: str  # expense | income | transfer
    occurred_at: datetime
    amount: Decimal
    # expense / income
    account_id: int | None = None
    # transfer
    from_account_id: int | None = None
    to_account_id: int | None = None
    category_id: int | None = None
    project_id: int | None = None
    counter_party: str | None = None
    note: str | None = None
