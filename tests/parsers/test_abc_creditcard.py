"""农行信用卡 PDF 解析器单元测试。

使用真实样本文件：samples/creditcard/abc/*.pdf
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.parsers.abc_creditcard import AbcCreditcardParser

_SAMPLE_DIR = Path(__file__).resolve().parents[2] / "samples" / "creditcard" / "abc"


def _jan_file() -> Path:
    files = [f for f in _SAMPLE_DIR.glob("*.pdf") if "01月" in f.name]
    if not files:
        pytest.skip("no ABC Jan PDF found")
    return files[0]


def _all_files() -> list[Path]:
    files = list(_SAMPLE_DIR.glob("*.pdf"))
    if not files:
        pytest.skip("no ABC PDF found")
    return files


# ---------------------------------------------------------------------------
# 基础解析（1 月账单）
# ---------------------------------------------------------------------------


def test_parse_channel() -> None:
    result = AbcCreditcardParser().parse(_jan_file())
    assert result.channel == "abc_creditcard"


def test_parse_period_jan() -> None:
    result = AbcCreditcardParser().parse(_jan_file())
    assert result.period_start == date(2025, 12, 11)
    assert result.period_end == date(2026, 1, 10)


def test_parse_row_count_jan() -> None:
    result = AbcCreditcardParser().parse(_jan_file())
    # 1 还款 + 7 退货 + 154 消费（含支付宝/财付通）= 162
    assert len(result.rows) == 162


# ---------------------------------------------------------------------------
# 完整入账规则
# ---------------------------------------------------------------------------


def test_alipay_wechat_rows_are_expense() -> None:
    """含支付宝/财付通的消费行也应入信用卡账户，重复由导入层去重。"""
    result = AbcCreditcardParser().parse(_jan_file())
    secondary_expenses = [
        r for r in result.rows
        if r.direction == "expense" and r.source_status == "交易成功"
        and ("支付宝" in (r.counter_party or "") or "财付通" in (r.counter_party or ""))
    ]
    assert len(secondary_expenses) > 100  # 样本中绝大多数是网上消费


def test_refund_rows_are_income() -> None:
    """退货行应作为信用卡收入进入导入层，重复由导入层去重。"""
    result = AbcCreditcardParser().parse(_jan_file())
    refund_income = [r for r in result.rows if r.source_status == "退款成功"]
    # Jan 账单有 7 条退货
    assert len(refund_income) == 7
    assert all(r.direction == "income" for r in refund_income)


# ---------------------------------------------------------------------------
# POS 直刷
# ---------------------------------------------------------------------------


def test_all_consumption_rows_are_expense() -> None:
    """所有消费行 → expense。"""
    result = AbcCreditcardParser().parse(_jan_file())
    expenses = [r for r in result.rows if r.direction == "expense"]
    # Jan 账单：154 条消费
    assert len(expenses) == 154


def test_pos_counter_party_extracted() -> None:
    result = AbcCreditcardParser().parse(_jan_file())
    pos = [r for r in result.rows if r.direction == "expense"]
    merchants = {r.counter_party for r in pos}
    assert "中国石化" in merchants


def test_pos_payment_method_is_card() -> None:
    result = AbcCreditcardParser().parse(_jan_file())
    pos = [r for r in result.rows if r.direction == "expense"]
    assert all(r.payment_method == "农业银行信用卡(0933)" for r in pos)


# ---------------------------------------------------------------------------
# 还款（transfer）
# ---------------------------------------------------------------------------


def test_repayment_row() -> None:
    """还款行 → income, source_category='信用借还', counter_party=信用卡账户。"""
    result = AbcCreditcardParser().parse(_jan_file())
    repay = [r for r in result.rows if r.source_category == "信用借还"]
    assert len(repay) == 1
    r = repay[0]
    assert r.direction == "income"
    assert r.source_status == "还款成功"
    assert r.counter_party == "农业银行信用卡(0933)"
    assert r.amount == Decimal("42904.95")
    assert r.payment_method is None  # 还款来源未知


# ---------------------------------------------------------------------------
# source_order_id 唯一
# ---------------------------------------------------------------------------


def test_source_order_ids_are_unique() -> None:
    for f in _all_files():
        result = AbcCreditcardParser().parse(f)
        ids = [r.source_order_id for r in result.rows if r.source_order_id]
        assert len(ids) == len(set(ids)), f"{f.name}: duplicate source_order_ids"


# ---------------------------------------------------------------------------
# 渠道识别
# ---------------------------------------------------------------------------


def test_detect_channel_by_filename() -> None:
    from app.parsers.detect import detect_channel

    f = _jan_file()
    assert detect_channel(f, f.name) == "abc_creditcard"
