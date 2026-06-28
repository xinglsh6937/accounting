"""京东交易流水解析器。

支持格式：京东导出的 CSV 账单（UTF-8 BOM）
列顺序（row 21, 0-indexed）：
  交易时间 / 商户名称 / 交易说明 / 金额 /
  收/付款方式 / 交易状态 / 收/支 / 交易分类 /
  交易订单号 / 商家订单号 / 备注

Header 行：第 22 行（1-indexed）；数据行从第 23 行起。

过滤规则：
  • 付款方式含 "微信" 或 "支付宝" → neutral（这些交易已在微信/支付宝账单里）
  • 不计收支 + 交易成功 → neutral（含已全额退款的原始行）
  • 预授权解冻 / 金额 0.00 → neutral
  • 不计收支 + 退款成功 → income, source_status='退款成功'（可能无法与原交易匹配）
  • 不计收支 + 还款成功 → source_status='还款成功'（白条还款 → transfer）
  • 支出 → expense
"""

from __future__ import annotations

import csv
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.parsers.base import BaseParser, ParseError, ParseResult, ParsedRow

_HEADER_MARKER = "交易时间"

# 付款方式含这些关键词 → 已被微信/支付宝覆盖，过滤
_SECONDARY_PAYMENT = ("微信", "支付宝")

# 金额字段里可能出现的退款注记
_AMOUNT_SUFFIX_RE = re.compile(r"\(.*?\)")


def _strip_amount(raw: str) -> str:
    """移除 '60.70(已全额退款)' 这类括号注记，只留数字。"""
    return _AMOUNT_SUFFIX_RE.sub("", raw).strip()


def _find_header_line(lines: list[str]) -> int:
    """找到包含 '交易时间' 的行号（0-indexed）。"""
    for i, line in enumerate(lines):
        if line.startswith(_HEADER_MARKER):
            return i
    raise ParseError("未找到京东账单表头行（含 '交易时间'）")


def _parse_period(lines: list[str]) -> tuple[date | None, date | None]:
    """从头部元数据行提取账期，例如 '日期区间：2026-01-01 至 2026-05-17'。"""
    for line in lines[:20]:
        m = re.match(r"日期区间：(\d{4}-\d{2}-\d{2})\s*至\s*(\d{4}-\d{2}-\d{2})", line)
        if m:
            try:
                return (
                    datetime.strptime(m.group(1), "%Y-%m-%d").date(),
                    datetime.strptime(m.group(2), "%Y-%m-%d").date(),
                )
            except ValueError:
                return None, None
    return None, None


class JdParser(BaseParser):
    channel = "jd"

    def parse(self, file_path: Path) -> ParseResult:
        try:
            text = file_path.read_bytes().decode("utf-8-sig")
        except Exception as exc:
            raise ParseError(f"无法读取京东账单文件：{exc}") from exc

        lines = text.splitlines()
        period_start, period_end = _parse_period(lines)
        header_idx = _find_header_line(lines)

        reader = csv.reader(lines[header_idx:])
        header = [h.strip() for h in next(reader)]
        col = {name: i for i, name in enumerate(header)}

        required = {"交易时间", "商户名称", "交易说明", "金额", "收/付款方式",
                    "交易状态", "收/支", "交易订单号"}
        missing = required - set(col)
        if missing:
            raise ParseError(f"京东账单表头缺少列：{missing}")

        parsed: list[ParsedRow] = []
        for data_idx, row in enumerate(reader, start=header_idx + 1):
            if not row or not any(c.strip() for c in row):
                continue
            cells = [c.strip() for c in row]
            pr = _parse_row(data_idx, cells, col)
            if pr is not None:
                parsed.append(pr)

        return ParseResult(
            channel=self.channel,
            rows=parsed,
            period_start=period_start,
            period_end=period_end,
        )


def _parse_row(idx: int, cells: list[str], col: dict[str, int]) -> ParsedRow | None:
    def get(name: str) -> str:
        i = col.get(name, -1)
        return cells[i].strip() if 0 <= i < len(cells) else ""

    occurred_at_raw = get("交易时间")
    merchant_name = get("商户名称") or None
    description = get("交易说明") or None
    amount_raw = get("金额")
    payment_method = get("收/付款方式") or None
    status = get("交易状态")
    direction_str = get("收/支")
    source_category = get("交易分类") or None
    order_id = get("交易订单号") or None
    merchant_order_id = col.get("商家订单号")
    merchant_order_id_val = (
        (cells[merchant_order_id].strip() or None) if merchant_order_id is not None and merchant_order_id < len(cells) else None
    )

    # 发生时间
    try:
        occurred_at = datetime.strptime(occurred_at_raw, "%Y-%m-%d %H:%M:%S")
    except ValueError as exc:
        raise ParseError(f"row {idx}: 无法解析时间 {occurred_at_raw!r}") from exc

    # 金额（去除括号注记）
    try:
        amount = Decimal(_strip_amount(amount_raw)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError) as exc:
        raise ParseError(f"row {idx}: 无法解析金额 {amount_raw!r}") from exc

    # 金额为 0 的行无实际意义（预授权解冻等）→ 过滤
    if amount == Decimal("0"):
        return ParsedRow(
            row_index=idx,
            occurred_at=occurred_at,
            amount=amount,
            direction="neutral",
            counter_party=merchant_name,
            product_desc=description,
            payment_method=payment_method,
            source_order_id=order_id,
            source_merchant_order_id=merchant_order_id_val,
            source_status=status,
            source_category=source_category,
            raw=_raw_dict(cells, col),
        )

    # 付款方式为微信/支付宝 → 这些交易已被对应账单覆盖，标 neutral 让 import_service 过滤
    if payment_method and any(k in payment_method for k in _SECONDARY_PAYMENT):
        return ParsedRow(
            row_index=idx,
            occurred_at=occurred_at,
            amount=amount,
            direction="neutral",
            counter_party=merchant_name,
            product_desc=description,
            payment_method=payment_method,
            source_order_id=order_id,
            source_merchant_order_id=merchant_order_id_val,
            source_status=status,
            source_category=source_category,
            raw=_raw_dict(cells, col),
        )

    # 根据 收/支 + 交易状态 确定方向
    if direction_str == "支出":
        direction = "expense"
        normalized_status = status
    elif direction_str == "不计收支":
        if status == "退款成功":
            # 不计收支 退款：作为 income refund 处理
            direction = "income"
            normalized_status = "退款成功"
        elif status == "还款成功":
            # 白条还款 → 触发 _handle_repayment
            direction = "expense"  # direction 不重要，由 source_status 决定路由
            normalized_status = "还款成功"
        else:
            # 交易成功 + 已全额退款原始行、预授权类等 → 过滤
            direction = "neutral"
            normalized_status = status
    elif direction_str == "收入":
        direction = "income"
        normalized_status = status
    else:
        direction = "neutral"
        normalized_status = status

    return ParsedRow(
        row_index=idx,
        occurred_at=occurred_at,
        amount=amount,
        direction=direction,
        counter_party=merchant_name,
        product_desc=description,
        payment_method=payment_method,
        source_order_id=order_id,
        source_merchant_order_id=merchant_order_id_val,
        source_status=normalized_status,
        source_category=source_category,
        raw=_raw_dict(cells, col),
    )


def _raw_dict(cells: list[str], col: dict[str, int]) -> dict[str, str]:
    return {name: (cells[i] if i < len(cells) else "") for name, i in col.items()}
