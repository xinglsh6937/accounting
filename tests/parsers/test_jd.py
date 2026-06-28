"""京东交易流水解析器单元测试。

使用真实样本文件：samples/电商/京东交易流水(...).csv
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.parsers.jd import JdParser

_SAMPLE_DIR = Path(__file__).resolve().parents[2] / "samples" / "电商"


def _sample_file() -> Path:
    files = list(_SAMPLE_DIR.glob("京东*.csv"))
    if not files:
        pytest.skip("no JD sample file found")
    return files[0]


# ---------------------------------------------------------------------------
# 基础解析
# ---------------------------------------------------------------------------


def test_parse_row_count() -> None:
    result = JdParser().parse(_sample_file())
    # 文件头部标注 19 笔记录
    assert len(result.rows) == 19


def test_parse_channel() -> None:
    result = JdParser().parse(_sample_file())
    assert result.channel == "jd"


def test_parse_period() -> None:
    result = JdParser().parse(_sample_file())
    assert result.period_start == date(2026, 1, 1)
    assert result.period_end == date(2026, 5, 17)


# ---------------------------------------------------------------------------
# 过滤规则
# ---------------------------------------------------------------------------


def test_wechat_paid_rows_are_neutral() -> None:
    """微信支付的行应标为 neutral，避免与微信账单重复。"""
    result = JdParser().parse(_sample_file())
    wechat_rows = [r for r in result.rows if "微信" in (r.payment_method or "")]
    assert all(r.direction == "neutral" for r in wechat_rows)
    # 样本中 6 行是微信支付（4 支出 + 1 退款 + 1 已全额退款原始行）
    assert len(wechat_rows) == 6


def test_fully_refunded_originals_are_neutral() -> None:
    """'不计收支 + 交易成功' 的原始行（已全额退款）应为 neutral。"""
    result = JdParser().parse(_sample_file())
    # Row 2 (招行信用卡, 已全额退款 in amount) should be neutral
    cc_neutral = [
        r for r in result.rows
        if r.direction == "neutral" and r.payment_method == "招商银行信用卡(1291)"
    ]
    assert len(cc_neutral) >= 1


def test_zero_amount_rows_are_neutral() -> None:
    """金额为 0.00 的行（预授权解冻等）应为 neutral。"""
    result = JdParser().parse(_sample_file())
    zero_rows = [r for r in result.rows if r.amount == Decimal("0")]
    assert all(r.direction == "neutral" for r in zero_rows)


# ---------------------------------------------------------------------------
# 正常支出
# ---------------------------------------------------------------------------


def test_expense_count() -> None:
    result = JdParser().parse(_sample_file())
    expenses = [r for r in result.rows if r.direction == "expense"]
    # 农行信用卡(3) + 招行信用卡(3) + 白条(2 incl 还款) = 8
    assert len(expenses) == 8


def test_direct_credit_card_expense() -> None:
    result = JdParser().parse(_sample_file())
    abc_expenses = [
        r for r in result.rows
        if r.direction == "expense" and "农业银行信用卡" in (r.payment_method or "")
    ]
    assert len(abc_expenses) == 3


def test_amount_stripped_of_suffix() -> None:
    """'60.70(已全额退款)' 应解析为 Decimal('60.70')。"""
    result = JdParser().parse(_sample_file())
    amounts = [r.amount for r in result.rows]
    assert Decimal("60.70") in amounts


# ---------------------------------------------------------------------------
# 退款
# ---------------------------------------------------------------------------


def test_refund_row() -> None:
    """不计收支 + 退款成功 → direction='income', source_status='退款成功'。"""
    result = JdParser().parse(_sample_file())
    refund_rows = [
        r for r in result.rows
        if r.source_status == "退款成功" and r.direction == "income"
    ]
    # 1 条招商信用卡退款（非微信支付退款）
    assert len(refund_rows) == 1


# ---------------------------------------------------------------------------
# 白条还款
# ---------------------------------------------------------------------------


def test_baitiao_repayment() -> None:
    """白条还款行应有 source_status='还款成功'。"""
    result = JdParser().parse(_sample_file())
    repay = [r for r in result.rows if r.source_status == "还款成功"]
    assert len(repay) == 1
    assert repay[0].counter_party == "京东白条"
    assert repay[0].payment_method == "招商银行储蓄卡(2293)"


# ---------------------------------------------------------------------------
# 渠道识别
# ---------------------------------------------------------------------------


def test_detect_channel_by_filename() -> None:
    from app.parsers.detect import detect_channel

    f = _sample_file()
    assert detect_channel(f, f.name) == "jd"
