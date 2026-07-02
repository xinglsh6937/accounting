"""按"截止日切割"策略从零重建账本，并打印对账概览。

策略（详见对话记录与 docs）：
  1. 重置库（迁移 + seed）
  2. 随手记：≤cutoff 全量重放；>cutoff 仅保留"账单覆盖不到"的账户（keep-after）
  3. billing-sources：仅导入资金流动账单（支付宝/微信/招行储蓄卡/信用卡），
     只取 >cutoff 的行，避免与随手记重叠
  4. 打印各账户余额、待确认账户明细、疑似重复，供人工对账

用法：
  uv run python scripts/rebuild_ledger.py [--cutoff 2025-10-06] [--sources billing-sources]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from app.core.config import PROJECT_ROOT  # noqa: E402
from app.core.db import get_session  # noqa: E402
from app.models import Account, Transaction  # noqa: E402
from app.parsers.base import ParseError  # noqa: E402
from app.services.balance import compute_all_balances  # noqa: E402
from app.services.import_service import import_file  # noqa: E402

# 截止日之后一律不信随手记，统一以渠道/银行账单为事实——除广发外。
# 广发信用卡 billing-sources 里没有账单，但随手记记的是对的（用户确认），
# 故保留广发在 cutoff 之后的随手记流水（消费 + 还款），最终应还清为 0。
# 随手记里广发的账户名（含旧的「广发无限卡」，已在 seed 归一到 5850）。
KEEP_AFTER: list[str] = ["广发无限卡", "广发银行信用卡(5850)"]

# 只导入能反映资金流动的账单；排除京东/淘宝（订单记录，钱已由支付宝/微信体现）
# 与 _副本 重复文件。按"先渠道账单（含背后账户）后银行账单"的顺序，
# 让信用卡还款的来源账户能被储蓄卡流水补正。
INCLUDE_DIRS = ["支付宝", "微信", "招商银行", "招行信用卡", "农业银行"]


def _run_suishouji(cutoff: date) -> None:
    cmd = [
        sys.executable,
        str(PROJECT_ROOT / "scripts" / "import_suishouji.py"),
        "--replace",
        "--until", cutoff.isoformat(),
        "--keep-after", ",".join(KEEP_AFTER),
    ]
    tail = f"仅 {KEEP_AFTER}" if KEEP_AFTER else "之后全部丢弃（交给渠道/银行账单）"
    print(f"\n=== 导入随手记（≤{cutoff} 全量，{tail}）===")
    r = subprocess.run(cmd, cwd=str(PROJECT_ROOT))
    if r.returncode != 0:
        print("随手记导入失败，终止")
        sys.exit(r.returncode)


def _bill_files(sources: Path) -> list[Path]:
    files: list[Path] = []
    for d in INCLUDE_DIRS:
        sub = sources / d
        if not sub.is_dir():
            continue
        for f in sorted(sub.iterdir()):
            if f.suffix.lower() not in (".csv", ".xlsx", ".pdf"):
                continue
            if "副本" in f.name:
                continue
            files.append(f)
    return files


def _import_bills(sources: Path, cutoff: date) -> None:
    # 账单只取 cutoff 之后（date_from = cutoff+1 天的语义：> cutoff）
    date_from = date.fromordinal(cutoff.toordinal() + 1)
    print(f"\n=== 导入 billing-sources（≥{date_from}）===")
    for f in _bill_files(sources):
        with next(get_session()) as session:
            try:
                res = import_file(session, f, f.name, date_from=date_from)
                print(
                    f"  [{res.channel:<14}] {f.name[:40]:<40} "
                    f"新增 {res.created:<4} 去重 {res.deduplicated:<4} "
                    f"过滤 {res.filtered:<4} 退款 {res.refund_merged}"
                )
                if res.created_accounts:
                    print(f"       ↳ 自动新建账户：{res.created_accounts}")
            except ParseError as exc:
                print(f"  [ERROR] {f.name}: {exc}")


def _seed_category_rules() -> None:
    """在随手记导入后（类目层级已建）载入关键词归类规则。

    init_db 时类目层级尚不存在（行/吃/住… 由随手记导入创建），规则的 target 路径
    解析不到、会全部跳过；须在此重新载入，后续账单导入才能按关键词自动归类。
    """
    from app.core.seed import seed_category_rules

    with next(get_session()) as session:
        n = seed_category_rules(session)
        session.commit()
        print(f"\n关键词归类规则已载入：{n} 条")


def _zero_out_accounts(cutoff: date) -> None:
    """给币种混算等余额无意义的账户补一笔 adjustment 清零。"""
    from app.core.seed import ZERO_OUT_ACCOUNTS
    from app.models import Transaction

    if not ZERO_OUT_ACCOUNTS:
        return
    with next(get_session()) as session:
        balances = compute_all_balances(session)
        for name, reason in ZERO_OUT_ACCOUNTS.items():
            acc = session.scalars(select(Account).where(Account.name == name)).first()
            if acc is None:
                continue
            bal = balances.get(acc.id, Decimal("0"))
            if bal == 0:
                continue
            session.add(
                Transaction(
                    type="adjustment",
                    occurred_at=datetime(cutoff.year, cutoff.month, cutoff.day),
                    amount=-bal,
                    account_id=acc.id,
                    note=reason,
                    source_channel="manual",
                    source_order_id=f"zero_out_{acc.id}",
                    status="normal",
                )
            )
        session.commit()
        print(f"\n已对平清零账户：{list(ZERO_OUT_ACCOUNTS)}")


def _hide_accounts() -> None:
    from app.core.seed import HIDDEN_ACCOUNTS

    if not HIDDEN_ACCOUNTS:
        return
    with next(get_session()) as session:
        n = 0
        for name in HIDDEN_ACCOUNTS:
            acc = session.scalars(select(Account).where(Account.name == name)).first()
            if acc and acc.status != "inactive":
                acc.status = "inactive"
                n += 1
        session.commit()
        if n:
            print(f"\n已隐藏账户（inactive）：{HIDDEN_ACCOUNTS}")


def _reconcile() -> None:
    with next(get_session()) as session:
        balances = compute_all_balances(session)
        accounts = {a.id: a for a in session.scalars(select(Account))}

        print("\n=== 各账户余额（活跃账户）===")
        # 账户活跃区间 + 余额
        rows = session.execute(
            select(
                Transaction.account_id, func.count(), func.max(Transaction.occurred_at)
            )
            .where(Transaction.account_id.isnot(None))
            .group_by(Transaction.account_id)
        ).all()
        last_seen = {aid: (n, last) for aid, n, last in rows}
        printable = sorted(
            balances.items(),
            key=lambda kv: abs(kv[1]),
            reverse=True,
        )
        for aid, bal in printable:
            acc = accounts.get(aid)
            if acc is None or bal == 0 and aid not in last_seen:
                continue
            n, last = last_seen.get(aid, (0, None))
            last_s = last.date().isoformat() if last else "—"
            flag = "  ⚠️待确认" if acc.sub_type == "pending" else ""
            print(f"  {acc.name[:20]:<20} {acc.sub_type or '':<14} ¥{bal:>14,.2f}  (笔数 {n}, 末 {last_s}){flag}")

        # 对账：系统计算余额 vs 账单期末余额
        print("\n=== 对账（系统余额 vs 账单期末余额）===")
        recon = [a for a in accounts.values() if a.statement_balance is not None]
        if not recon:
            print("  （暂无账户带账单期末余额）")
        for a in sorted(recon, key=lambda x: x.name):
            sysbal = balances.get(a.id, Decimal("0"))
            diff = sysbal - a.statement_balance
            mark = "✅" if abs(diff) < Decimal("0.01") else "❌"
            print(
                f"  {mark} {a.name[:18]:<18} 系统 ¥{sysbal:>12,.2f}  "
                f"账单 ¥{a.statement_balance:>12,.2f} ({a.statement_balance_date})  "
                f"差 ¥{diff:>12,.2f}"
            )

        # 待确认账户明细
        pending = session.scalars(
            select(Account).where(Account.sub_type == "pending")
        ).first()
        if pending:
            cnt = session.scalar(
                select(func.count()).where(
                    (Transaction.account_id == pending.id)
                    | (Transaction.from_account_id == pending.id)
                    | (Transaction.to_account_id == pending.id)
                )
            )
            print(f"\n=== 待确认账户：{cnt} 笔需人工指认 ===")

        # 疑似重复：同账户/同日/同方向/同额，跨来源 >1 条
        print("\n=== 疑似重复（同账户+日期+方向+金额，跨来源多条）===")
        dup = session.execute(
            select(
                Transaction.account_id,
                func.date(Transaction.occurred_at),
                Transaction.type,
                Transaction.amount,
                func.count(),
                func.count(func.distinct(Transaction.source_channel)),
            )
            .where(Transaction.type.in_(("expense", "income")))
            .group_by(
                Transaction.account_id,
                func.date(Transaction.occurred_at),
                Transaction.type,
                Transaction.amount,
            )
            .having(func.count() > 1)
        ).all()
        multi_source = [d for d in dup if d[5] > 1]
        print(f"  组数：{len(dup)}（其中跨来源 {len(multi_source)} 组）")
        for aid, d, t, amt, n, srcn in multi_source[:15]:
            acc = accounts.get(aid)
            print(f"    {acc.name[:16] if acc else aid:<16} {d} {t} ¥{amt} ×{n} (来源数 {srcn})")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--cutoff", default="2025-10-06")
    p.add_argument("--sources", default=str(PROJECT_ROOT / "billing-sources"))
    args = p.parse_args()
    cutoff = datetime.strptime(args.cutoff, "%Y-%m-%d").date()
    sources = Path(args.sources)

    db_path = PROJECT_ROOT / "data" / "ledger.db"
    if db_path.exists():
        db_path.unlink()
        print(f"已删除 {db_path}")
    print("初始化数据库（迁移 + seed）…")
    r = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts" / "init_db.py")],
        cwd=str(PROJECT_ROOT),
    )
    if r.returncode != 0:
        sys.exit(r.returncode)

    _run_suishouji(cutoff)
    _seed_category_rules()
    _import_bills(sources, cutoff)
    # 先应用人工修正（含删除广发手动合并条目），再对平清零，否则广发对不平
    from scripts.apply_manual_fixes import apply_manual_fixes
    apply_manual_fixes()
    _zero_out_accounts(cutoff)
    _hide_accounts()
    _reconcile()
    print("\n✓ 重建完成")


if __name__ == "__main__":
    main()
