"""重建后应用少数无法规则化的一次性人工修正（幂等）。

这些是账单/渠道数据本身推不出、需人工判断的个案，重建（删库重导）后会丢失，
故集中在此脚本，由 rebuild_ledger 自动调用，也可单独运行：

  uv run python scripts/apply_manual_fixes.py

个案：
- C6 借呗放款：支付宝「借呗Pro放款至银行卡」5 万实际进了招行储蓄卡。
  渠道记成「待确认→借呗Pro」，改为「借呗Pro→招行」，并删掉招行侧重复入账。
- C12 闲鱼收入：一笔 7.13 闲鱼转账收入落到待确认账户，实际进支付宝余额。
"""

from __future__ import annotations

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, or_, select  # noqa: E402

from app.core.db import get_session  # noqa: E402
from app.models import Account, Transaction  # noqa: E402


def apply_manual_fixes() -> None:
    with next(get_session()) as s:
        ids = {a.name: a.id for a in s.scalars(select(Account))}
        pend = ids.get("待确认账户")
        cmb = ids.get("招商银行")
        jie = ids.get("借呗Pro")
        zfb = ids.get("支付宝")
        n = 0

        # C6：待确认→借呗Pro 5 万 → 借呗Pro→招行；删招行侧重复入账
        if pend and jie and cmb:
            t = s.scalars(
                select(Transaction).where(
                    Transaction.from_account_id == pend,
                    Transaction.to_account_id == jie,
                    Transaction.amount == Decimal("50000"),
                )
            ).first()
            if t is not None:
                t.from_account_id, t.to_account_id = jie, cmb
                t.note = "借呗Pro放款进招行"
                dup = s.scalars(
                    select(Transaction).where(
                        Transaction.account_id == cmb,
                        Transaction.type == "income",
                        Transaction.amount == Decimal("50000"),
                        func.date(Transaction.occurred_at) == "2025-12-01",
                    )
                ).all()
                for x in dup:
                    s.delete(x)
                n += 1

        # C12：待确认 7.13 闲鱼收入 → 支付宝
        if pend and zfb:
            for x in s.scalars(
                select(Transaction).where(
                    Transaction.account_id == pend,
                    Transaction.type == "income",
                    Transaction.amount == Decimal("7.13"),
                )
            ).all():
                x.account_id = zfb
                n += 1

        s.commit()

        remain = 0
        if pend:
            remain = s.scalar(
                select(func.count()).where(
                    or_(
                        Transaction.account_id == pend,
                        Transaction.from_account_id == pend,
                        Transaction.to_account_id == pend,
                    )
                )
            )
        print(f"人工修正已应用（{n} 项）；待确认账户剩余 {remain} 笔")


if __name__ == "__main__":
    apply_manual_fixes()
