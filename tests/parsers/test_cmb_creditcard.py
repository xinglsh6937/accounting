"""招行信用卡 PDF 解析器单元测试。

使用真实样本文件：samples/creditcard/cmb/*.pdf
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.parsers.cmb_creditcard import CmbCreditcardParser

_SAMPLE_DIR = Path(__file__).resolve().parents[2] / "samples" / "creditcard" / "cmb"


def _jan_file() -> Path:
    files = [f for f in _SAMPLE_DIR.glob("*.pdf") if "01月" in f.name]
    if not files:
        pytest.skip("no CMB Jan credit card PDF found")
    return files[0]


def _feb_file() -> Path:
    files = [f for f in _SAMPLE_DIR.glob("*.pdf") if "02月" in f.name]
    if not files:
        pytest.skip("no CMB Feb credit card PDF found")
    return files[0]


def _all_files() -> list[Path]:
    files = list(_SAMPLE_DIR.glob("*.pdf"))
    if not files:
        pytest.skip("no CMB credit card PDF found")
    return files


# ---------------------------------------------------------------------------
# 基础解析（1 月账单）
# ---------------------------------------------------------------------------


def test_parse_channel() -> None:
    result = CmbCreditcardParser().parse(_jan_file())
    assert result.channel == "cmb_creditcard"


def test_parse_period_end_is_statement_date() -> None:
    result = CmbCreditcardParser().parse(_jan_file())
    assert result.period_end == date(2026, 1, 12)


def test_jan_transactions_cross_year() -> None:
    """1 月账单含上年 12 月的交易，年份应回退一年。"""
    result = CmbCreditcardParser().parse(_jan_file())
    dec_rows = [r for r in result.rows if r.occurred_at.month == 12]
    assert all(r.occurred_at.year == 2025 for r in dec_rows)


def test_jan_row_count() -> None:
    result = CmbCreditcardParser().parse(_jan_file())
    # 4 笔京东直刷消费
    assert len(result.rows) == 4


# ---------------------------------------------------------------------------
# 完整入账规则
# ---------------------------------------------------------------------------


def test_alipay_rows_are_expense() -> None:
    """含"支付宝"的行也应入信用卡账户，重复由导入层去重。"""
    result = CmbCreditcardParser().parse(_feb_file())
    alipay_expenses = [
        r for r in result.rows
        if r.direction == "expense" and "支付宝" in (r.product_desc or "")
    ]
    assert len(alipay_expenses) > 0


def test_feb_all_rows_are_expense() -> None:
    result = CmbCreditcardParser().parse(_feb_file())
    dirs = Counter(r.direction for r in result.rows)
    assert dirs["neutral"] == 0
    assert dirs["expense"] == 22


# ---------------------------------------------------------------------------
# POS 捡漏
# ---------------------------------------------------------------------------


def test_jd_direct_expense() -> None:
    """'京东支付-...' 不含支付宝/财付通 → expense。"""
    result = CmbCreditcardParser().parse(_jan_file())
    assert all(r.direction == "expense" for r in result.rows)


def test_merchant_extracted_from_description() -> None:
    result = CmbCreditcardParser().parse(_jan_file())
    merchants = {r.counter_party for r in result.rows if r.direction == "expense"}
    assert "学而思京东自营旗舰店" in merchants


def test_payment_method_is_cmb_card() -> None:
    result = CmbCreditcardParser().parse(_jan_file())
    assert all(
        r.payment_method == "招商银行信用卡(1291)"
        for r in result.rows if r.direction == "expense"
    )


# ---------------------------------------------------------------------------
# source_order_id 唯一性
# ---------------------------------------------------------------------------


def test_source_order_ids_are_unique() -> None:
    for f in _all_files():
        result = CmbCreditcardParser().parse(f)
        ids = [r.source_order_id for r in result.rows if r.source_order_id]
        assert len(ids) == len(set(ids)), f"{f.name}: duplicate source_order_ids"


# ---------------------------------------------------------------------------
# 渠道识别
# ---------------------------------------------------------------------------


def test_detect_channel_by_filename() -> None:
    from app.parsers.detect import detect_channel

    f = _jan_file()
    assert detect_channel(f, f.name) == "cmb_creditcard"
