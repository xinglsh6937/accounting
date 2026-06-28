"""微信支付账单解析器。

支持格式：微信导出的 XLSX 账单
列顺序（row 17, 0-indexed）：
  交易时间 / 交易类型 / 交易对方 / 商品 /
  收/支 / 金额(元) / 支付方式 / 当前状态 /
  交易单号 / 商户单号 / 备注

Header 行：rows[17]；数据行从 rows[18] 起。
账期：rows[2][0] 包含 "起始时间：[...] 终止时间：[...]"
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import openpyxl

from app.parsers.base import BaseParser, ParseError, ParseResult, ParsedRow

# 0-indexed header row
_HEADER_ROW_IDX = 17
_DATA_START_IDX = 18

_PERIOD_RE = re.compile(r"起始时间：\[(.+?)\]\s*终止时间：\[(.+?)\]")

_DIRECTION_MAP: dict[str, str] = {
    "支出": "expense",
    "收入": "income",
}

# 微信支付方式 "/" 表示收款存入零钱
_SLASH_PAYMENT = "零钱"


def _parse_period(cell: str) -> tuple[date | None, date | None]:
    m = _PERIOD_RE.search(cell)
    if not m:
        return None, None
    try:
        start = datetime.strptime(m.group(1).strip(), "%Y-%m-%d %H:%M:%S").date()
        end = datetime.strptime(m.group(2).strip(), "%Y-%m-%d %H:%M:%S").date()
        return start, end
    except ValueError:
        return None, None


def _clean(val: object) -> str | None:
    """把 "/" 和空白值统一返回 None。"""
    if val is None:
        return None
    s = str(val).strip()
    return None if s in ("/", "") else s


class WechatParser(BaseParser):
    channel = "wechat"

    def parse(self, file_path: Path) -> ParseResult:
        try:
            wb = openpyxl.load_workbook(
                file_path, read_only=True, data_only=True
            )
        except Exception as exc:
            raise ParseError(f"无法打开微信账单文件：{exc}") from exc

        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        wb.close()

        if len(rows) <= _DATA_START_IDX:
            raise ParseError("微信账单文件行数不足，格式不符")

        # 提取账期
        period_start, period_end = _parse_period(str(rows[2][0] or ""))

        parsed: list[ParsedRow] = []
        for i, raw in enumerate(rows[_DATA_START_IDX:], start=_DATA_START_IDX):
            row = _parse_row(i, raw)
            if row is not None:
                parsed.append(row)

        return ParseResult(
            channel=self.channel,
            rows=parsed,
            period_start=period_start,
            period_end=period_end,
        )


def _parse_row(idx: int, raw: tuple) -> ParsedRow | None:  # noqa: PLR0911
    # 跳过完全空行
    if raw[0] is None:
        return None

    occurred_at_raw = raw[0]
    tx_type: str = _clean(raw[1]) or ""
    counter_party = _clean(raw[2])
    product_desc = _clean(raw[3])
    direction_str: str = _clean(raw[4]) or ""
    amount_raw = raw[5]
    payment_method_raw = _clean(raw[6])
    status_raw: str = _clean(raw[7]) or ""
    source_order_id = _clean(raw[8])
    merchant_order_id = _clean(raw[9])

    # 发生时间
    if isinstance(occurred_at_raw, datetime):
        occurred_at = occurred_at_raw
    else:
        try:
            occurred_at = datetime.strptime(
                str(occurred_at_raw).strip(), "%Y-%m-%d %H:%M:%S"
            )
        except (ValueError, TypeError) as exc:
            raise ParseError(
                f"row {idx}: 无法解析时间 {occurred_at_raw!r}"
            ) from exc

    # 金额
    try:
        amount = Decimal(str(amount_raw)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError) as exc:
        raise ParseError(f"row {idx}: 无法解析金额 {amount_raw!r}") from exc

    # 支付方式："/" 在收款时表示存入零钱
    payment_method = (
        _SLASH_PAYMENT if payment_method_raw is None else payment_method_raw
    )

    # 收支方向
    direction = _DIRECTION_MAP.get(direction_str, "neutral")

    # 根据交易类型确定 source_category / source_status
    source_category: str | None = None
    normalized_status = status_raw

    if tx_type == "亲属卡交易":
        # 代付（老婆）：视同 Alipay 亲友代付
        source_category = "亲友代付"
    elif tx_type == "亲属卡交易-退款":
        # 代付退款：触发 _handle_proxy 反向分支
        source_category = "亲友代付"
        normalized_status = "退款成功"
    elif tx_type.endswith("-退款"):
        # 普通退款行（商户退款 / 转账退款）
        normalized_status = "退款成功"

    return ParsedRow(
        row_index=idx,
        occurred_at=occurred_at,
        amount=amount,
        direction=direction,
        counter_party=counter_party,
        product_desc=product_desc,
        payment_method=payment_method,
        source_category=source_category,
        source_order_id=source_order_id,
        source_merchant_order_id=merchant_order_id,
        source_status=normalized_status,
        raw={
            "交易时间": str(occurred_at_raw),
            "交易类型": tx_type,
            "交易对方": str(raw[2] or ""),
            "商品": str(raw[3] or ""),
            "收/支": direction_str,
            "金额(元)": str(amount_raw),
            "支付方式": str(raw[6] or ""),
            "当前状态": status_raw,
            "交易单号": str(raw[8] or ""),
            "商户单号": str(raw[9] or ""),
            "备注": str(raw[10] or ""),
        },
    )
