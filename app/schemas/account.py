"""账户相关 schema。"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, field_validator


class AccountOut(BaseModel):
    """账户输出，含实时余额。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    account_type: str
    sub_type: str
    currency: str
    opening_balance: Decimal
    opening_date: date | None = None
    status: str
    statement_day: int | None = None
    due_day: int | None = None
    credit_limit: Decimal | None = None
    note: str | None = None
    sort_order: int
    # 存储为 JSON 字符串，输出时解析成列表
    match_keys: list[str] = []
    # 对账：账单期末余额 + 截止日期
    statement_balance: Decimal | None = None
    statement_balance_date: date | None = None
    # 由路由填充
    balance: Decimal = Decimal("0")
    # 由路由填充：当 statement_balance 存在时 = balance - statement_balance
    reconcile_diff: Decimal | None = None

    @field_validator("match_keys", mode="before")
    @classmethod
    def parse_match_keys(cls, v: object) -> list[str]:
        if isinstance(v, str):
            try:
                return json.loads(v)
            except (json.JSONDecodeError, ValueError):
                return []
        if isinstance(v, list):
            return v
        return []


class AccountCreate(BaseModel):
    """手动创建账户。"""

    name: str
    account_type: str
    sub_type: str = "other"
    currency: str = "CNY"
    opening_balance: Decimal = Decimal("0")
    opening_date: date | None = None
    statement_day: int | None = None
    due_day: int | None = None
    credit_limit: Decimal | None = None
    match_keys: list[str] = []
    note: str | None = None


class AccountUpdate(BaseModel):
    """更新账户。所有字段可选。"""

    name: str | None = None
    account_type: str | None = None
    sub_type: str | None = None
    opening_balance: Decimal | None = None
    opening_date: date | None = None
    status: str | None = None
    statement_day: int | None = None
    due_day: int | None = None
    credit_limit: Decimal | None = None
    match_keys: list[str] | None = None
    note: str | None = None
    statement_balance: Decimal | None = None
    statement_balance_date: date | None = None
