"""支付宝交易明细 csv 解析器。

格式要点（详见 docs/product-design.md §1）：
- 编码 GB18030
- 前若干行是导出元信息，含起止时间
- 表头行以 "交易时间," 开头
- 订单号字段带尾部制表符，需 strip
"""

from __future__ import annotations

import csv
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.parsers.base import BaseParser, ParsedRow, ParseError, ParseResult

_HEADER_FIRST_COL = "交易时间"
_ENCODING = "gb18030"

# 表头列顺序
_COLUMNS = [
    "交易时间",
    "交易分类",
    "交易对方",
    "对方账号",
    "商品说明",
    "收/支",
    "金额",
    "收/付款方式",
    "交易状态",
    "交易订单号",
    "商家订单号",
    "备注",
]

_DIRECTION_MAP = {
    "支出": "expense",
    "收入": "income",
    "不计收支": "neutral",
}

_PERIOD_START_RE = re.compile(r"起始时间[:：]\s*\[(.*?)\]")
_PERIOD_END_RE = re.compile(r"终止时间[:：]\s*\[(.*?)\]")


class AlipayParser(BaseParser):
    """支付宝 csv 解析器。"""

    channel = "alipay"

    def parse(self, file_path: Path) -> ParseResult:
        path = Path(file_path)
        text = path.read_text(encoding=_ENCODING, errors="replace")
        lines = text.splitlines()

        header_idx = self._find_header(lines)
        meta_text = "\n".join(lines[:header_idx])
        period_start, period_end = self._extract_period(meta_text)

        rows: list[ParsedRow] = []
        data_lines = lines[header_idx + 1 :]
        for idx, fields in enumerate(csv.reader(data_lines)):
            cells = [c.strip() for c in fields]
            if not any(cells):
                continue
            if len(cells) < len(_COLUMNS):
                # 列数不足，跳过异常行
                continue
            row = self._parse_row(idx, cells)
            if row is not None:
                rows.append(row)

        return ParseResult(
            channel=self.channel,
            rows=rows,
            period_start=period_start,
            period_end=period_end,
        )

    @staticmethod
    def _find_header(lines: list[str]) -> int:
        for i, line in enumerate(lines):
            if line.lstrip().startswith(_HEADER_FIRST_COL + ","):
                return i
        raise ParseError("找不到支付宝账单表头行（交易时间,...）")

    @staticmethod
    def _extract_period(meta: str) -> tuple[date | None, date | None]:
        start = end = None
        m = _PERIOD_START_RE.search(meta)
        if m:
            start = _safe_date(m.group(1))
        m = _PERIOD_END_RE.search(meta)
        if m:
            end = _safe_date(m.group(1))
        return start, end

    def _parse_row(self, idx: int, cells: list[str]) -> ParsedRow | None:
        raw = {col: cells[i] for i, col in enumerate(_COLUMNS)}

        occurred_at = _safe_datetime(raw["交易时间"])
        if occurred_at is None:
            return None

        amount = _safe_decimal(raw["金额"])
        if amount is None:
            return None

        direction = _DIRECTION_MAP.get(raw["收/支"], "neutral")

        return ParsedRow(
            row_index=idx,
            occurred_at=occurred_at,
            amount=amount,
            direction=direction,
            counter_party=raw["交易对方"] or None,
            product_desc=raw["商品说明"] or None,
            payment_method=raw["收/付款方式"] or None,
            source_category=raw["交易分类"] or None,
            source_order_id=raw["交易订单号"] or None,
            source_merchant_order_id=raw["商家订单号"] or None,
            source_status=raw["交易状态"] or None,
            discounts=None,
            raw=raw,
        )


def _safe_datetime(value: str) -> datetime | None:
    value = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def _safe_date(value: str) -> date | None:
    dt = _safe_datetime(value)
    if dt is not None:
        return dt.date()
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def _safe_decimal(value: str) -> Decimal | None:
    try:
        return Decimal(value.strip().replace(",", ""))
    except (InvalidOperation, AttributeError):
        return None
