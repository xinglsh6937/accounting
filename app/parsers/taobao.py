"""淘宝订单数据解析器。

支持格式：淘宝导出的 XLSX（「订单数据」Sheet）
列：订单号 / 订单提交时间 / 订单状态 / 店铺名称 / 商品名称 /
    商品链接 / 型号款式 / 商品数量 / 商品金额 / 实付金额 / 运费 / ...

处理逻辑：
  • 淘宝订单均通过支付宝付款，支付宝账单已包含这些流水。
    为避免重复计入，所有行均标记为 neutral（导入时跳过）。
  • 同一订单可跨多行（主行有实付金额，子行为 None）；
    子行合并到主行的 product_desc。
  • 订单状态为「交易关闭」→ neutral（本来就不计入）。
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from app.parsers.base import BaseParser, ParseError, ParseResult, ParsedRow

_AMOUNT_RE = re.compile(r"[￥¥,\s]")


def _parse_amount(raw: object) -> Decimal | None:
    if raw is None:
        return None
    s = _AMOUNT_RE.sub("", str(raw)).strip()
    if not s:
        return None
    try:
        return Decimal(s).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _parse_time(raw: object) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw
    s = str(raw).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


class TaobaoParser(BaseParser):
    channel = "taobao"

    def parse(self, file_path: Path) -> ParseResult:
        try:
            import openpyxl  # type: ignore[import]
        except ImportError as exc:
            raise ParseError("解析淘宝账单需要 openpyxl，请运行：uv add openpyxl") from exc

        try:
            wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        except Exception as exc:
            raise ParseError(f"无法打开淘宝账单文件：{exc}") from exc

        # 找 Sheet
        sheet_name = "订单数据"
        if sheet_name not in wb.sheetnames:
            sheet_name = wb.sheetnames[0]
        ws = wb[sheet_name]

        rows_raw = list(ws.iter_rows(values_only=True))
        if not rows_raw:
            raise ParseError("淘宝账单文件为空")

        # 表头
        header = [str(c).strip() if c is not None else "" for c in rows_raw[0]]
        col = {name: i for i, name in enumerate(header)}

        required = {"订单号", "订单提交时间", "订单状态", "店铺名称", "商品名称", "实付金额"}
        missing = required - set(col)
        if missing:
            raise ParseError(f"淘宝账单缺少列：{missing}")

        def get(row: tuple, name: str) -> object:
            i = col.get(name, -1)
            return row[i] if 0 <= i < len(row) else None

        # 合并多行订单：连续的无订单号行属于上一个主行
        parsed: list[ParsedRow] = []
        period_start: date | None = None
        period_end: date | None = None

        # 聚合状态
        cur_order_id: str | None = None
        cur_occurred_at: datetime | None = None
        cur_amount: Decimal | None = None
        cur_status: str | None = None
        cur_shop: str | None = None
        cur_products: list[str] = []
        cur_row_index: int = 0
        cur_raw: dict[str, str] = {}

        def flush() -> None:
            nonlocal cur_order_id
            if cur_order_id is None:
                return
            if cur_occurred_at is None or cur_amount is None:
                cur_order_id = None
                return
            desc = " / ".join(p for p in cur_products if p)[:200] or None
            parsed.append(ParsedRow(
                row_index=cur_row_index,
                occurred_at=cur_occurred_at,
                amount=cur_amount,
                # 淘宝订单已由支付宝账单覆盖，全部标 neutral
                direction="neutral",
                counter_party=cur_shop,
                product_desc=desc,
                payment_method="支付宝",
                source_order_id=cur_order_id,
                source_status=cur_status,
                raw=cur_raw,
            ))
            cur_order_id = None

        for row_idx, row in enumerate(rows_raw[1:], start=2):
            order_id_raw = get(row, "订单号")
            order_id = str(order_id_raw).strip() if order_id_raw else None

            if order_id:
                # 新的主行：先 flush 上一个
                flush()
                cur_order_id = order_id
                cur_row_index = row_idx
                cur_occurred_at = _parse_time(get(row, "订单提交时间"))
                cur_amount = _parse_amount(get(row, "实付金额"))
                cur_status = str(get(row, "订单状态") or "").strip() or None
                cur_shop = str(get(row, "店铺名称") or "").strip() or None
                prod = str(get(row, "商品名称") or "").strip()
                cur_products = [prod] if prod else []
                cur_raw = {name: str(row[i] if i < len(row) else "") for name, i in col.items()}

                # 更新账期
                if cur_occurred_at:
                    d = cur_occurred_at.date()
                    if period_start is None or d < period_start:
                        period_start = d
                    if period_end is None or d > period_end:
                        period_end = d
            else:
                # 子行：追加商品名
                prod = str(get(row, "商品名称") or "").strip()
                if prod:
                    cur_products.append(prod)

        flush()

        return ParseResult(
            channel=self.channel,
            rows=parsed,
            period_start=period_start,
            period_end=period_end,
        )
