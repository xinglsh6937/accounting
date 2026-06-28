"""农业银行信用卡对账单 PDF 解析器。

支持格式：农行信用卡电子对账单（PDF，pypdf 提取文本）

数据行格式（PDF 文本）：
  YYMMDD YYMMDD CARD4 DESCRIPTION AMOUNT/CNY SETTLEMENT/CNY
  settlement 负数 = 支出，正数 = 收入（还款 / 退货）

导入规则：
  ● 还款  → transfer（from=未知，to=农业银行信用卡(CARD4)），触发 _handle_repayment
  ● 消费  → expense（统一入到信用卡账户；跨渠道重复交给 import_service 去重）
  ● 退货  → income / 退款成功（统一入到信用卡账户；跨渠道重复交给 import_service 去重）

source_order_id 合成键：
  abc_creditcard-CARD4-YYYYMMDD-AMOUNT-ROW_IDX
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pypdf

from app.parsers.base import BaseParser, ParseError, ParseResult, ParsedRow

# 识别信用卡卡号后四位 + 账期
_HEADER_RE = re.compile(
    r"463758\*+(\d{4})\s+"
    r"(\d{4})/(\d{2})/(\d{2})-(\d{4})/(\d{2})/(\d{2})"
)

# 交易数据行（允许描述跨行）
_ROW_RE = re.compile(
    r"(\d{6})\s+(\d{6})\s+(\d{4})\s+"
    r"(.+?)\s+"
    r"([\d,]+\.\d{2})/CNY\s+"
    r"(-?[\d,]+\.\d{2})/CNY",
    re.DOTALL,
)

# 账单段落标记
_SECTION_RE = re.compile(r"● (还款|消费|退货)")

def _yymmdd_to_date(s: str) -> date:
    """把 6 位 YYMMDD 转为 date（2000 年纪元）。"""
    return datetime.strptime("20" + s, "%Y%m%d").date()


def _make_order_id(card4: str, tx_date: str, amount: str, seq: int) -> str:
    return f"abc_creditcard-{card4}-20{tx_date}-{amount}-{seq}"


class AbcCreditcardParser(BaseParser):
    channel = "abc_creditcard"

    def parse(self, file_path: Path) -> ParseResult:
        try:
            reader = pypdf.PdfReader(str(file_path))
        except Exception as exc:
            raise ParseError(f"无法读取农行信用卡 PDF：{exc}") from exc

        full_text = "\n".join(page.extract_text() or "" for page in reader.pages)

        # 提取卡号后四位 + 账期
        m = _HEADER_RE.search(full_text)
        if not m:
            raise ParseError("未找到农行信用卡账单头部（卡号 / 账期）")
        card4 = m.group(1)
        try:
            period_start = date(int(m.group(2)), int(m.group(3)), int(m.group(4)))
            period_end = date(int(m.group(5)), int(m.group(6)), int(m.group(7)))
        except ValueError as exc:
            raise ParseError(f"账期解析失败：{exc}") from exc

        card_account_name = f"农业银行信用卡({card4})"

        # 扫描 section 标记与数据行
        rows_with_section: list[tuple[str, re.Match]] = []
        current_section = "消费"  # 默认段
        pos = 0
        while pos < len(full_text):
            sm = _SECTION_RE.search(full_text, pos)
            rm = _ROW_RE.search(full_text, pos)

            if sm is None and rm is None:
                break
            if sm is not None and (rm is None or sm.start() < rm.start()):
                current_section = sm.group(1)
                pos = sm.end()
            else:
                rows_with_section.append((current_section, rm))
                pos = rm.end()

        parsed: list[ParsedRow] = []
        for seq, (section, rm) in enumerate(rows_with_section):
            row = _parse_row(
                seq, section, rm, card4, card_account_name, period_start
            )
            if row is not None:
                parsed.append(row)

        return ParseResult(
            channel=self.channel,
            rows=parsed,
            period_start=period_start,
            period_end=period_end,
        )


def _parse_row(
    seq: int,
    section: str,
    rm: re.Match,
    card4: str,
    card_account_name: str,
    statement_date: date,
) -> ParsedRow | None:
    tx_date_raw, _, _, desc_raw, tran_amt_raw, sett_amt_raw = rm.groups()
    desc = desc_raw.replace("\n", " ").strip()

    try:
        tx_date = _yymmdd_to_date(tx_date_raw)
    except ValueError:
        return None  # 日期解析失败则跳过

    occurred_at = datetime(tx_date.year, tx_date.month, tx_date.day)

    try:
        amount = Decimal(tran_amt_raw.replace(",", "")).quantize(Decimal("0.01"))
        sett_amount = Decimal(sett_amt_raw.replace(",", "")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None

    source_order_id = _make_order_id(card4, tx_date_raw, tran_amt_raw, seq)

    raw_dict = {
        "section": section,
        "tx_date": tx_date_raw,
        "card": card4,
        "description": desc,
        "tran_amt": tran_amt_raw,
        "sett_amt": sett_amt_raw,
    }

    if section == "还款":
        # 信用卡还款：transfer，来源不明，to = 本张信用卡
        return ParsedRow(
            row_index=seq,
            occurred_at=occurred_at,
            amount=amount,
            direction="income",  # 正向：钱流入信用卡 = 还款
            counter_party=card_account_name,
            product_desc=desc,
            payment_method=None,  # 来源未知
            source_order_id=source_order_id,
            source_status="还款成功",
            source_category="信用借还",
            raw=raw_dict,
        )

    if section == "退货":
        # 信用卡退货：入账为信用卡收入；如支付宝/微信退款已存在，由导入服务去重。
        return ParsedRow(
            row_index=seq,
            occurred_at=occurred_at,
            amount=amount,
            direction="income",
            counter_party=None,
            product_desc=desc,
            payment_method=card_account_name,
            source_order_id=source_order_id,
            source_status="退款成功",
            raw=raw_dict,
        )

    # 消费段
    # 信用卡消费：支付宝/财付通等渠道也先解析为信用卡消费，后续按账户指纹去重。
    # 描述格式："跨行二维码支付 中国石化"  → merchant = "中国石化"
    parts = desc.split(None, 1)
    if len(parts) == 2:
        pay_type, merchant = parts
    else:
        pay_type, merchant = desc, None

    return ParsedRow(
        row_index=seq,
        occurred_at=occurred_at,
        amount=amount,
        direction="expense",
        counter_party=merchant,
        product_desc=pay_type,
        payment_method=card_account_name,
        source_order_id=source_order_id,
        source_status="交易成功",
        raw=raw_dict,
    )
