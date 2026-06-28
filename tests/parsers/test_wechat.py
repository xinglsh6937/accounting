"""微信支付账单解析器单元测试。

使用真实样本文件：samples/wechat/微信支付账单流水文件(...).xlsx
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.parsers.wechat import WechatParser

_SAMPLE_DIR = Path(__file__).resolve().parents[2] / "samples" / "wechat"


def _sample_file() -> Path:
    files = list(_SAMPLE_DIR.glob("*.xlsx"))
    if not files:
        pytest.skip("no wechat sample file found")
    return files[0]


# ---------------------------------------------------------------------------
# 基础解析
# ---------------------------------------------------------------------------


def test_parse_returns_all_rows() -> None:
    result = WechatParser().parse(_sample_file())
    # 文件头部标注 545 笔
    assert len(result.rows) == 545


def test_parse_channel() -> None:
    result = WechatParser().parse(_sample_file())
    assert result.channel == "wechat"


def test_parse_period() -> None:
    result = WechatParser().parse(_sample_file())
    assert result.period_start == date(2026, 1, 1)
    assert result.period_end == date(2026, 5, 17)


def test_parse_direction_totals() -> None:
    result = WechatParser().parse(_sample_file())
    dirs = Counter(r.direction for r in result.rows)
    # 文件头：支出 385，收入 160
    assert dirs["expense"] == 385
    assert dirs["income"] == 160


# ---------------------------------------------------------------------------
# 亲属卡（代付）处理
# ---------------------------------------------------------------------------


def test_proxy_expense_rows() -> None:
    """亲属卡交易 → source_category='亲友代付', direction='expense'."""
    result = WechatParser().parse(_sample_file())
    proxy_expense = [
        r
        for r in result.rows
        if r.source_category == "亲友代付" and r.direction == "expense"
    ]
    # 样本中 147 条 亲属卡交易
    assert len(proxy_expense) == 147


def test_proxy_refund_rows() -> None:
    """亲属卡交易-退款 → source_category='亲友代付', source_status='退款成功'."""
    result = WechatParser().parse(_sample_file())
    proxy_refund = [
        r
        for r in result.rows
        if r.source_category == "亲友代付" and r.source_status == "退款成功"
    ]
    # 样本中 21 条 亲属卡交易-退款
    assert len(proxy_refund) == 21


# ---------------------------------------------------------------------------
# 普通退款行
# ---------------------------------------------------------------------------


def test_generic_refund_rows_have_refund_status() -> None:
    """以 -退款 结尾的交易类型（非亲属卡）→ source_status='退款成功'."""
    result = WechatParser().parse(_sample_file())
    # 总 退款成功 行数 = 亲属卡退款(21) + 普通退款(4)
    refund_rows = [r for r in result.rows if r.source_status == "退款成功"]
    assert len(refund_rows) == 25
    # 其中 4 条不是亲属卡
    non_proxy = [r for r in refund_rows if r.source_category != "亲友代付"]
    assert len(non_proxy) == 4


# ---------------------------------------------------------------------------
# 支付方式处理
# ---------------------------------------------------------------------------


def test_slash_payment_method_becomes_linqian() -> None:
    """支付方式为 '/' 的行（收款存入零钱）应解析为 '零钱'。"""
    result = WechatParser().parse(_sample_file())
    slash_rows = [r for r in result.rows if r.payment_method == "零钱"]
    # 至少有一部分行是零钱支付
    assert len(slash_rows) > 0


def test_credit_card_payment_method_preserved() -> None:
    """信用卡支付方式应原样保留（含卡号括号）。"""
    result = WechatParser().parse(_sample_file())
    abc_rows = [
        r for r in result.rows if "农业银行信用卡(0933)" in (r.payment_method or "")
    ]
    assert len(abc_rows) > 0


# ---------------------------------------------------------------------------
# 字段清洗
# ---------------------------------------------------------------------------


def test_slash_fields_become_none() -> None:
    """原始 '/' 字段值应解析为 None（counter_party / product_desc / merchant_order_id）."""
    result = WechatParser().parse(_sample_file())
    # 亲属卡交易行，商品列通常为 "/"
    proxy_rows = [r for r in result.rows if r.source_category == "亲友代付"]
    slash_product = [r for r in proxy_rows if r.product_desc is None]
    # 大部分代付行商品为 "/"，应被清洗为 None
    assert len(slash_product) > 0


def test_amount_is_decimal() -> None:
    result = WechatParser().parse(_sample_file())
    for r in result.rows:
        assert isinstance(r.amount, Decimal)
        assert r.amount >= Decimal("0")


# ---------------------------------------------------------------------------
# 渠道识别集成
# ---------------------------------------------------------------------------


def test_detect_channel_by_filename() -> None:
    from app.parsers.detect import detect_channel

    f = _sample_file()
    assert detect_channel(f, f.name) == "wechat"
