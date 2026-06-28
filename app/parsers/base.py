"""解析器基类与通用数据结构。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path


class ParseError(Exception):
    """账单解析失败。"""


@dataclass
class ParsedRow:
    """解析后的标准化单行数据（不依赖数据库）。

    各渠道解析器都把原始行转成这个结构。
    """

    row_index: int
    occurred_at: datetime
    amount: Decimal
    # '收/支'：'expense' | 'income' | 'neutral'
    direction: str
    counter_party: str | None = None
    product_desc: str | None = None
    # 原始"支付方式"字符串（可能含 & 优惠叠加）
    payment_method: str | None = None
    # 渠道自带的分类
    source_category: str | None = None
    source_order_id: str | None = None
    source_merchant_order_id: str | None = None
    # 渠道的交易状态原文
    source_status: str | None = None
    discounts: str | None = None
    # 完整原始字段，存入 raw_imports.raw_data
    raw: dict[str, str] = field(default_factory=dict)


@dataclass
class ParseResult:
    """一次解析的完整结果。"""

    channel: str
    rows: list[ParsedRow]
    period_start: date | None = None
    period_end: date | None = None
    # 账单期末对账余额（用于与系统计算余额核对）。
    # 目前仅储蓄卡流水可靠提供（末行联机余额）。
    statement_balance: Decimal | None = None
    statement_balance_date: date | None = None
    # 该对账余额归属的账户名（解析器自带，import 时映射到真实账户）
    statement_account_name: str | None = None


class BaseParser(ABC):
    """所有渠道解析器的基类。"""

    #: 渠道标识，如 'alipay'
    channel: str = ""

    @abstractmethod
    def parse(self, file_path: Path) -> ParseResult:
        """解析账单文件，返回标准化结果。"""
        raise NotImplementedError
