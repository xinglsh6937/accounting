"""验证账户指纹去重的各种场景。

覆盖：
  1. 同账户同金额同日 → 去重
  2. 同金额但账户不同 → 不去重（不同真实交易）
  3. 同账户同金额不同日 → 不去重
  4. 信用卡走支付宝消费（两份账单都包含此交易，都解析到信用卡账户）→ 去重
  5. 还款：储蓄→信用卡转账，信用卡收到 income → 去重收款侧
  6. 还款：储蓄账户的支出侧 → 不被转账误吃
  7. N 笔同金额对 M 笔历史 → 只去重 min(N,M) 笔

用法：
    uv run python scripts/verify_dedup.py
"""
from __future__ import annotations

import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.db import SessionLocal  # noqa: E402
from app.models import Account, Transaction  # noqa: E402
from app.parsers.base import ParsedRow, ParseResult  # noqa: E402
from app.services.import_service import _ImportRunner  # noqa: E402


def _row(idx: int, dt: datetime, amount: Decimal, direction: str,
         payment_method: str, order_id: str | None = None) -> ParsedRow:
    return ParsedRow(
        row_index=idx,
        occurred_at=dt,
        amount=amount,
        direction=direction,
        counter_party=f"商户{idx}",
        product_desc=None,
        payment_method=payment_method,
        source_order_id=order_id or f"T{idx}",
        source_merchant_order_id=None,
        source_category=None,
        source_status="支付成功",
        raw={},
    )


def _seed_existing(session, account_id, dt, amount, type_, channel="seed"):
    """在 DB 里直接造一笔历史交易。"""
    txn = Transaction(
        type=type_,
        occurred_at=dt,
        amount=amount,
        refunded_amount=Decimal("0"),
        currency="CNY",
        account_id=account_id,
        source_channel=channel,
        status="normal",
    )
    session.add(txn)
    session.flush()
    return txn


def _seed_transfer(session, from_id, to_id, dt, amount, channel="seed"):
    txn = Transaction(
        type="transfer",
        occurred_at=dt,
        amount=amount,
        refunded_amount=Decimal("0"),
        currency="CNY",
        from_account_id=from_id,
        to_account_id=to_id,
        source_channel=channel,
        status="normal",
    )
    session.add(txn)
    session.flush()
    return txn


def _run(session, channel, rows):
    parse = ParseResult(
        channel=channel,
        period_start=rows[0].occurred_at.date(),
        period_end=rows[-1].occurred_at.date(),
        rows=rows,
    )
    runner = _ImportRunner(session, channel, "test.csv", parse, collect_preview=True)
    return runner.run(), runner._preview_rows


def main():
    with SessionLocal() as session:
        # 找 2 个真实账户用
        accounts = list(session.scalars(select(Account)).all())
        acc_savings = next(a for a in accounts if a.name == "招商银行")
        acc_credit = next(a for a in accounts if a.name == "农行精粹白")

        dt = datetime(2030, 6, 1, 12, 0, 0)
        dt2 = datetime(2030, 6, 2, 12, 0, 0)

        print(f"测试账户：储蓄={acc_savings.name}({acc_savings.id})  "
              f"信用卡={acc_credit.name}({acc_credit.id})\n")

        # ── 场景 1: 同账户同金额同日 → 去重
        print("【场景 1】同账户同金额同日 → 去重")
        sp = session.begin_nested()
        try:
            _seed_existing(session, acc_savings.id, dt, Decimal("100"), "expense")
            r, _ = _run(session, "alipay", [
                _row(0, dt, Decimal("100"), "expense", acc_savings.name),
            ])
            ok = r.deduplicated == 1 and r.created == 0
            print(f"  created={r.created} dedup={r.deduplicated}  {'✓' if ok else '✗'}")
        finally:
            sp.rollback()

        # ── 场景 2: 不同账户同金额 → 不去重
        print("\n【场景 2】同金额不同账户 → 不去重")
        sp = session.begin_nested()
        try:
            _seed_existing(session, acc_savings.id, dt, Decimal("100"), "expense")
            r, _ = _run(session, "alipay", [
                _row(0, dt, Decimal("100"), "expense", acc_credit.name),
            ])
            ok = r.deduplicated == 0 and r.created == 1
            print(f"  created={r.created} dedup={r.deduplicated}  {'✓' if ok else '✗'}")
        finally:
            sp.rollback()

        # ── 场景 3: 同账户同金额不同日 → 不去重
        print("\n【场景 3】同账户同金额不同日 → 不去重")
        sp = session.begin_nested()
        try:
            _seed_existing(session, acc_savings.id, dt, Decimal("100"), "expense")
            r, _ = _run(session, "alipay", [
                _row(0, dt2, Decimal("100"), "expense", acc_savings.name),
            ])
            ok = r.deduplicated == 0 and r.created == 1
            print(f"  created={r.created} dedup={r.deduplicated}  {'✓' if ok else '✗'}")
        finally:
            sp.rollback()

        # ── 场景 4: 信用卡走支付宝消费 → 两份账单去重（都解析到信用卡账户）
        print("\n【场景 4】信用卡走支付宝消费 → 去重")
        sp = session.begin_nested()
        try:
            # 第一份账单（支付宝）已入库，账户=信用卡
            _seed_existing(session, acc_credit.id, dt, Decimal("38.5"), "expense", channel="alipay")
            # 第二份账单（农行信用卡）含同一笔
            r, _ = _run(session, "abc_creditcard", [
                _row(0, dt, Decimal("38.5"), "expense", acc_credit.name),
            ])
            ok = r.deduplicated == 1 and r.created == 0
            print(f"  created={r.created} dedup={r.deduplicated}  {'✓' if ok else '✗'}")
        finally:
            sp.rollback()

        # ── 场景 5: 还款转账 → 信用卡 income 应被转账收款侧去重
        print("\n【场景 5】储蓄→信用卡 转账后，信用卡 income 应去重")
        sp = session.begin_nested()
        try:
            _seed_transfer(session, acc_savings.id, acc_credit.id, dt, Decimal("1000"))
            # 之后导入信用卡账单的还款收入
            r, _ = _run(session, "abc_creditcard", [
                _row(0, dt, Decimal("1000"), "income", acc_credit.name),
            ])
            ok = r.deduplicated == 1 and r.created == 0
            print(f"  created={r.created} dedup={r.deduplicated}  {'✓' if ok else '✗'}")
        finally:
            sp.rollback()

        # ── 场景 6: 储蓄→信用卡转账后，储蓄账户同金额合法支出 → 不被转账误吃
        print("\n【场景 6】储蓄→信用卡 转账后，储蓄账户同金额合法支出 → 正常创建（不被转账误吃）")
        sp = session.begin_nested()
        try:
            _seed_transfer(session, acc_savings.id, acc_credit.id, dt, Decimal("1000"))
            r, _ = _run(session, "alipay", [
                _row(0, dt, Decimal("1000"), "expense", acc_savings.name),
            ])
            ok = r.deduplicated == 0 and r.created == 1
            print(f"  created={r.created} dedup={r.deduplicated}  {'✓' if ok else '✗'}")
        finally:
            sp.rollback()

        # ── 场景 7: N=3 笔同金额对 M=1 笔历史
        print("\n【场景 7】3 笔同金额新流水 vs 1 笔历史 → 1 dedup + 2 create")
        sp = session.begin_nested()
        try:
            _seed_existing(session, acc_savings.id, dt, Decimal("30"), "expense")
            r, _ = _run(session, "alipay", [
                _row(0, dt, Decimal("30"), "expense", acc_savings.name),
                _row(1, dt, Decimal("30"), "expense", acc_savings.name),
                _row(2, dt, Decimal("30"), "expense", acc_savings.name),
            ])
            ok = r.deduplicated == 1 and r.created == 2
            print(f"  created={r.created} dedup={r.deduplicated}  {'✓' if ok else '✗'}")
        finally:
            sp.rollback()

        print("\n全部场景验证完毕。")


if __name__ == "__main__":
    main()
