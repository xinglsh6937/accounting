"""招商银行信用卡账单 PDF 解析器。

支持格式：招行信用卡电子账单（PDF，pypdf 提取文本）

数据行格式（PDF 文本）：
  MM/DD  MM/DD  description  RMB_amount  card_last4  original_amount(CN)

账单日（Statement Date）决定交易年份：
  • 交易月 ≤ 账单月 → 账单年份
  • 交易月 > 账单月 → 账单年份 - 1

导入规则：
  • 消费行                 → expense（统一入到信用卡账户；跨渠道重复交给 import_service 去重）
  • 若有"还款"段           → transfer，触发 _handle_repayment

source_order_id 合成键：
  cmb_creditcard-CARD4-YYYYMMDD-AMOUNT-ROW_IDX
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pypdf

from app.parsers.base import BaseParser, ParseError, ParseResult, ParsedRow

# 账单日期
_STMT_DATE_RE = re.compile(
    r"(\d{4})年(\d{2})月(\d{2})日\s*Statement Date"
)

# 交易行
_ROW_RE = re.compile(
    r"(\d{2}/\d{2})\s+(\d{2}/\d{2})\s+"
    r"(.+?)\s+"
    r"([\d,]+\.\d{2})\s+"
    r"(\d{4})\s+"
    r"[\d,]+\.\d{2}\(CN\)",
    re.DOTALL,
)

def _parse_stmt_date(text: str) -> date:
    m = _STMT_DATE_RE.search(text)
    if not m:
        raise ParseError("未找到招行信用卡账单日（Statement Date）")
    return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _tx_date_to_full(mmdd: str, stmt_date: date) -> date:
    """MM/DD + 账单年份 → 完整日期（跨年时回退一年）。"""
    mm, dd = int(mmdd[:2]), int(mmdd[3:])
    year = stmt_date.year if mm <= stmt_date.month else stmt_date.year - 1
    return date(year, mm, dd)


def _make_order_id(card4: str, tx_date: date, amount: str, seq: int) -> str:
    return f"cmb_creditcard-{card4}-{tx_date.strftime('%Y%m%d')}-{amount}-{seq}"


class CmbCreditcardParser(BaseParser):
    channel = "cmb_creditcard"

    def parse(self, file_path: Path) -> ParseResult:
        try:
            reader = pypdf.PdfReader(str(file_path))
        except Exception as exc:
            raise ParseError(f"无法读取招行信用卡 PDF：{exc}") from exc

        full_text = "\n".join(page.extract_text() or "" for page in reader.pages)

        stmt_date = _parse_stmt_date(full_text)

        parsed: list[ParsedRow] = []
        for seq, m in enumerate(_ROW_RE.finditer(full_text)):
            row = _parse_row(seq, m, stmt_date)
            if row is not None:
                parsed.append(row)

        # 账期：以账单日为 period_end；period_start 从首条交易日推算
        period_start = min(
            (r.occurred_at.date() for r in parsed), default=None
        )
        return ParseResult(
            channel=self.channel,
            rows=parsed,
            period_start=period_start,
            period_end=stmt_date,
        )


def _parse_row(seq: int, m: re.Match, stmt_date: date) -> ParsedRow | None:
    tx_mmdd, _, desc_raw, amt_raw, card4 = m.groups()
    desc = desc_raw.replace("\n", " ").strip()

    try:
        tx_date = _tx_date_to_full(tx_mmdd, stmt_date)
    except ValueError:
        return None

    try:
        amount = Decimal(amt_raw.replace(",", "")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None

    occurred_at = datetime(tx_date.year, tx_date.month, tx_date.day)
    card_account = f"招商银行信用卡({card4})"
    order_id = _make_order_id(card4, tx_date, amt_raw, seq)

    raw_dict = {
        "tx_date": tx_mmdd,
        "card": card4,
        "description": desc,
        "rmb_amount": amt_raw,
    }

    # 信用卡消费：支付宝/微信/财付通等渠道也先解析为信用卡消费，后续按账户指纹去重。
    # 尝试从描述中分离支付渠道与商户名：
    #   "京东支付-学而思京东自营旗舰店" → pay_type="京东支付", merchant="学而思京东自营旗舰店"
    if "-" in desc:
        pay_type, _, merchant = desc.partition("-")
    else:
        pay_type, merchant = desc, None

    return ParsedRow(
        row_index=seq,
        occurred_at=occurred_at,
        amount=amount,
        direction="expense",
        counter_party=merchant or None,
        product_desc=pay_type,
        payment_method=card_account,
        source_order_id=order_id,
        source_status="交易成功",
        raw=raw_dict,
    )
