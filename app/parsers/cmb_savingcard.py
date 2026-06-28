"""招商银行储蓄卡交易流水 PDF 解析器。

支持格式：招行交易流水 PDF（pypdf 提取文本）

数据行格式：
  记账日期 货币 交易金额 联机余额 交易摘要 对手信息
  YYYY-MM-DD CNY ±AMOUNT BALANCE TX_TYPE COUNTER_PARTY

金额：负数 = 支出，正数 = 收入。

分类规则：
  代发工资 / 代发奖金           → income
  银证转账(第三方存管)          → neutral（证券账户转入转出，不入主表）
  付汇扣客户户口 / 国际结算解付款项 → neutral（外汇配对抵消）
  银联代收/银联快捷支付 含"还款"  → source_status='还款成功', source_category='信用借还'
  快捷支付 含"白条/信贷/还款"    → source_status='还款成功', source_category='信用借还'
  其余正金额                   → income
  其余负金额                   → expense

source_order_id 合成键：
  cmb_savingcard-CARD4-YYYYMMDD-ABS_AMOUNT-ROW_IDX
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pypdf

from app.parsers.base import BaseParser, ParseError, ParseResult, ParsedRow

_PERIOD_RE = re.compile(
    r"(\d{4}-\d{2}-\d{2})\s*--\s*(\d{4}-\d{2}-\d{2})"
)
_ACCOUNT_RE = re.compile(r"账号：(\d{4})\*+(\d{4})")

# 页头模式（多页账单中每页重复出现）
_PAGE_HEADER_RE = re.compile(
    r"\n\d+/\d+\n.*?对手信息\n.*?Counter Party\n",
    re.DOTALL,
)
# 同一行可能出现的简短页码如 "1/3"
_PAGE_NUM_INLINE_RE = re.compile(r"\s+\d+/\d+\s+记账日期.*?Counter Party", re.DOTALL)

# 数据行：YYYY-MM-DD CNY ±amount balance [rest…]
_ROW_RE = re.compile(
    r"(\d{4}-\d{2}-\d{2})\s+CNY\s+"
    r"(-?[\d,]+\.\d{2})\s+"         # transaction amount
    r"([\d,]+\.\d{2})\s+"          # online balance（联机余额，期末对账用）
    r"(.+?)(?=\n\d{4}-\d{2}-\d{2}\s+CNY|\n[-—]+|\Z)",
    re.DOTALL,
)

# 证券账户转入转出 → 按金额方向记录（不再跳过，否则储蓄卡余额对不上）
# 原来标 neutral 的类型现在正常记录：负数=支出，正数=收入
_SECURITIES_TX_TYPES = {"银证转账(第三方存管)", "付汇扣客户户口", "国际结算解付款项"}

# 信用还款触发词
_REPAYMENT_TX_TYPES = {"银联代收", "银联快捷支付"}
_REPAYMENT_CP_KEYWORDS = ("还款", "白条", "信贷")

# 工资相关
_SALARY_TX_TYPES = {"代发工资", "代发奖金"}


def _clean_text(text: str) -> str:
    """移除重复的页头（每翻一页出现一次）。"""
    # 去掉形如 "2/3\n记账日期 ... Counter Party\n" 的段落
    text = _PAGE_HEADER_RE.sub("\n", text)
    # 去掉行内混入的页码和列头
    text = _PAGE_NUM_INLINE_RE.sub("", text)
    return text


def _make_order_id(card4: str, date_str: str, amount: Decimal, seq: int) -> str:
    clean_date = date_str.replace("-", "")
    abs_amt = str(amount.copy_abs()).replace(".", "")
    return f"cmb_savingcard-{card4}-{clean_date}-{abs_amt}-{seq}"


class CmbSavingcardParser(BaseParser):
    channel = "cmb_savingcard"

    def parse(self, file_path: Path) -> ParseResult:
        try:
            reader = pypdf.PdfReader(str(file_path))
        except Exception as exc:
            raise ParseError(f"无法读取招行储蓄卡 PDF：{exc}") from exc

        raw_text = "\n".join(page.extract_text() or "" for page in reader.pages)
        full_text = _clean_text(raw_text)

        # 账期
        m = _PERIOD_RE.search(full_text)
        if not m:
            raise ParseError("未找到招行储蓄卡账期（YYYY-MM-DD -- YYYY-MM-DD）")
        period_start = datetime.strptime(m.group(1), "%Y-%m-%d").date()
        period_end = datetime.strptime(m.group(2), "%Y-%m-%d").date()

        # 卡号后四位
        am = _ACCOUNT_RE.search(full_text)
        card4 = am.group(2) if am else "未知"

        parsed: list[ParsedRow] = []
        closing_balance: Decimal | None = None
        closing_date: date | None = None
        for seq, rm in enumerate(_ROW_RE.finditer(full_text)):
            row = _parse_row(seq, rm, card4)
            if row is None:
                continue
            parsed.append(row)
            # 记录最晚一行的联机余额作为期末对账余额
            try:
                bal = Decimal(rm.group(3).replace(",", "")).quantize(Decimal("0.01"))
            except (InvalidOperation, ValueError):
                bal = None
            row_date = row.occurred_at.date()
            if bal is not None and (closing_date is None or row_date >= closing_date):
                closing_balance = bal
                closing_date = row_date

        return ParseResult(
            channel=self.channel,
            rows=parsed,
            period_start=period_start,
            period_end=period_end,
            statement_balance=closing_balance,
            statement_balance_date=closing_date,
            statement_account_name=f"招商银行储蓄卡({card4})" if closing_balance is not None else None,
        )


def _parse_row(seq: int, rm: re.Match, card4: str) -> ParsedRow | None:
    date_str, amount_raw, _balance_raw, rest = rm.groups()
    # 标准化空白（移除跨行 / 页码残留）
    rest = " ".join(rest.split())

    try:
        occurred_at = datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        return None

    try:
        amount = Decimal(amount_raw.replace(",", "")).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None

    # 拆分交易摘要（无空格）与对手方（可有空格）
    parts = rest.split(" ", 1)
    tx_type = parts[0].strip()
    counter_party: str | None = parts[1].strip() if len(parts) > 1 else None

    card_account = f"招商银行储蓄卡({card4})"
    abs_amount = amount.copy_abs()
    order_id = _make_order_id(card4, date_str, amount, seq)
    raw_dict = {
        "date": date_str,
        "amount": amount_raw,
        "tx_type": tx_type,
        "counter_party": counter_party or "",
    }

    # 证券转账 / 外汇——按金额方向记录（保留余额可核对）
    if tx_type in _SECURITIES_TX_TYPES:
        direction = "income" if amount >= Decimal("0") else "expense"
        src_cat = "投资理财" if "银证" in tx_type else None
        return ParsedRow(
            row_index=seq,
            occurred_at=occurred_at,
            amount=abs_amount,
            direction=direction,
            counter_party=counter_party,
            product_desc=tx_type,
            payment_method=card_account,
            source_order_id=order_id,
            source_status=tx_type,
            source_category=src_cat,
            raw=raw_dict,
        )

    # 信用还款 → _handle_repayment
    is_repayment = (
        tx_type in _REPAYMENT_TX_TYPES
        and counter_party
        and any(kw in counter_party for kw in _REPAYMENT_CP_KEYWORDS)
    ) or (
        tx_type == "快捷支付"
        and counter_party
        and any(kw in counter_party for kw in _REPAYMENT_CP_KEYWORDS)
    )
    if is_repayment:
        return ParsedRow(
            row_index=seq,
            occurred_at=occurred_at,
            amount=abs_amount,
            direction="expense",
            counter_party=counter_party,
            product_desc=tx_type,
            payment_method=card_account,
            source_order_id=order_id,
            source_status="还款成功",
            source_category="信用借还",
            raw=raw_dict,
        )

    # 方向由金额符号决定
    if amount >= Decimal("0"):
        direction = "income"
        # 工资来源标记，供归类器使用
        src_cat = "代发工资" if tx_type in _SALARY_TX_TYPES else None
    else:
        direction = "expense"
        src_cat = None

    return ParsedRow(
        row_index=seq,
        occurred_at=occurred_at,
        amount=abs_amount,
        direction=direction,
        counter_party=counter_party,
        product_desc=tx_type,
        payment_method=card_account,
        source_order_id=order_id,
        source_status="交易成功",
        source_category=src_cat,
        raw=raw_dict,
    )
