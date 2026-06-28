"""招行储蓄卡 PDF 解析器单元测试。

使用真实样本文件：samples/savingcard/cmb/*.pdf
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.parsers.cmb_savingcard import CmbSavingcardParser

_SAMPLE_DIR = Path(__file__).resolve().parents[2] / "samples" / "savingcard" / "cmb"


def _sample_file() -> Path:
    files = list(_SAMPLE_DIR.glob("*.pdf"))
    if not files:
        pytest.skip("no CMB saving card PDF found")
    return files[0]


# ---------------------------------------------------------------------------
# 基础解析
# ---------------------------------------------------------------------------


def test_parse_channel() -> None:
    result = CmbSavingcardParser().parse(_sample_file())
    assert result.channel == "cmb_savingcard"


def test_parse_period() -> None:
    result = CmbSavingcardParser().parse(_sample_file())
    assert result.period_start == date(2026, 1, 1)
    assert result.period_end == date(2026, 5, 15)


def test_parse_row_count() -> None:
    result = CmbSavingcardParser().parse(_sample_file())
    assert len(result.rows) == 49


def test_direction_totals() -> None:
    result = CmbSavingcardParser().parse(_sample_file())
    dirs = Counter(r.direction for r in result.rows)
    assert dirs["income"] == 19
    assert dirs["expense"] == 30
    assert dirs["neutral"] == 0


# ---------------------------------------------------------------------------
# 工资 / 奖金收入
# ---------------------------------------------------------------------------


def test_salary_rows_are_income() -> None:
    result = CmbSavingcardParser().parse(_sample_file())
    salary = [r for r in result.rows if r.source_category == "代发工资"]
    # 4 次代发工资 + 1 次代发奖金 = 5，但 source_category 只标工资类
    assert len(salary) >= 4  # 代发工资


def test_salary_counter_party() -> None:
    result = CmbSavingcardParser().parse(_sample_file())
    salary = [r for r in result.rows if r.source_category == "代发工资"]
    employers = {r.counter_party for r in salary}
    assert "北京罗克维尔斯科技有限公司" in employers


# ---------------------------------------------------------------------------
# 储蓄卡内部转账（证券 / 外汇）
# ---------------------------------------------------------------------------


def test_securities_transfers_keep_amount_direction() -> None:
    result = CmbSavingcardParser().parse(_sample_file())
    sec = [r for r in result.rows if "银证转账" in (r.source_status or "")]
    assert len(sec) == 8  # 8 条银证转账
    dirs = Counter(r.direction for r in sec)
    assert dirs["expense"] == 6
    assert dirs["income"] == 2
    assert all(r.source_category == "投资理财" for r in sec)


def test_forex_rows_keep_amount_direction() -> None:
    result = CmbSavingcardParser().parse(_sample_file())
    forex = [r for r in result.rows if r.source_status in ("付汇扣客户户口", "国际结算解付款项")]
    dirs = Counter(r.direction for r in forex)
    assert dirs["expense"] == 3
    assert dirs["income"] == 2


# ---------------------------------------------------------------------------
# 还款行（信用卡 / 白条 / 信贷）
# ---------------------------------------------------------------------------


def test_repayment_rows() -> None:
    """银联代收/银联快捷支付/快捷支付 含还款关键词 → source_status='还款成功'。"""
    result = CmbSavingcardParser().parse(_sample_file())
    repay = [r for r in result.rows if r.source_status == "还款成功"]
    # 广发还款(1) + CMB还款(1) + 白条还款(1) + 支付宝信贷(2) = 5
    assert len(repay) == 5


def test_baitiao_repayment_identified() -> None:
    result = CmbSavingcardParser().parse(_sample_file())
    baitiao = [r for r in result.rows if "白条" in (r.counter_party or "")]
    assert len(baitiao) == 1
    assert baitiao[0].source_status == "还款成功"
    assert baitiao[0].amount == Decimal("99.00")


# ---------------------------------------------------------------------------
# 金额符号
# ---------------------------------------------------------------------------


def test_amounts_are_positive() -> None:
    """所有 ParsedRow 的 amount 应为非负数（符号已转入 direction）。"""
    result = CmbSavingcardParser().parse(_sample_file())
    assert all(r.amount >= Decimal("0") for r in result.rows)


# ---------------------------------------------------------------------------
# source_order_id 唯一
# ---------------------------------------------------------------------------


def test_source_order_ids_are_unique() -> None:
    result = CmbSavingcardParser().parse(_sample_file())
    ids = [r.source_order_id for r in result.rows if r.source_order_id]
    assert len(ids) == len(set(ids))


# ---------------------------------------------------------------------------
# 渠道识别
# ---------------------------------------------------------------------------


def test_detect_channel_by_filename() -> None:
    from app.parsers.detect import detect_channel

    f = _sample_file()
    assert detect_channel(f, f.name) == "cmb_savingcard"
