"""
导入随手记历史账单。

用法：
  uv run python scripts/import_suishouji.py [--xlsx PATH] [--replace] [--dry-run]

功能：
  1. 用随手记的一级/二级分类替换现有非系统类目（系统类目保留）
  2. 按需创建账户（已存在的按名称匹配，不重复创建）
  3. 按需创建项目
  4. 导入所有会影响余额的历史流水

已有随手记流水时，使用 --replace 删除旧的随手记导入结果并重建，避免
类目重建后旧流水被跳过造成分类或余额不一致。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

# 确保能 import app.*
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import openpyxl
from sqlalchemy import delete, select

from app.core.db import get_session
from app.models import Account, Category, Project, Transaction

# ─── 账户类型映射 ─────────────────────────────────────────────────────────────

ACCOUNT_TYPE_MAP: dict[str, tuple[str, str]] = {
    # name → (account_type, sub_type)
    "招商银行":   ("asset",     "saving_card"),
    "招行Young卡": ("liability", "credit_card"),
    "中国工商银行": ("asset",   "saving_card"),
    "交通银行":   ("asset",     "saving_card"),
    "北京银行":   ("asset",     "saving_card"),
    "华夏银行":   ("asset",     "saving_card"),
    "农行精粹白": ("liability", "credit_card"),   # 农行精粹白信用卡
    "广发无限卡": ("liability", "credit_card"),
    "花呗":       ("liability", "huabei"),
    "京东白条":   ("liability", "jd_baitiao"),
    "支付宝":     ("asset",     "alipay_balance"),
    "余额宝":     ("asset",     "alipay_balance"),
    "微信":       ("asset",     "wechat_change"),
    "现金":       ("asset",     "other"),
    "日元":       ("asset",     "other"),
    "百度钱包":   ("asset",     "other"),
    "华泰证券":   ("asset",     "other"),
    "平安证券":   ("asset",     "other"),
    "华宝证券":   ("asset",     "other"),
    "蛋卷基金":   ("asset",     "other"),
    "天天基金":   ("asset",     "other"),
    "你财富":     ("asset",     "other"),
    "应收款项":   ("asset",     "other"),
    "欠债":       ("liability", "other"),
    "bui费":      ("liability", "other"),
}

BALANCE_SHEETS = [
    "支出",
    "转账",
    "收入",
    "退款",
    "余额变更",
    "负债变更",
    "收债",
    "借出",
    "还债",
    "借入",
    "免债",
]

CATEGORY_SHEET_TYPES = {
    "支出": "expense",
    "退款": "expense",
    "收入": "income",
    "免债": "income",
}


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--xlsx", default=Path(__file__).resolve().parents[1] / "随手记账单.xlsx")
    p.add_argument("--replace", action="store_true", help="删除已有随手记流水后完整重建")
    p.add_argument("--dry-run", action="store_true", help="只分析，不写库")
    p.add_argument(
        "--until",
        default=None,
        help="截止日 YYYY-MM-DD：此日(含)之后的流水默认丢弃，交给原始账单重建；"
             "仅 --keep-after 指定的账户在此日之后仍保留随手记原样",
    )
    p.add_argument(
        "--keep-after",
        default="",
        help="逗号分隔的账户名：这些账户因原始账单覆盖不到，在 --until 之后仍保留随手记流水",
    )
    return p.parse_args()


def _parse_cutoff(value: str | None) -> date | None:
    if not value:
        return None
    return datetime.strptime(value.strip(), "%Y-%m-%d").date()


def _load_wb(xlsx_path: Path) -> openpyxl.Workbook:
    return openpyxl.load_workbook(str(xlsx_path), read_only=True, data_only=True)


def _clean(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_datetime(value) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        text = value.strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                pass
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            pass
    return datetime.now()


def _parse_amount(value, *, absolute: bool) -> Decimal | None:
    try:
        amount = Decimal(str(value))
    except Exception:
        return None
    return abs(amount) if absolute else amount


# ─── Step 1: 替换类目 ─────────────────────────────────────────────────────────

def _collect_categories(wb: openpyxl.Workbook) -> dict[str, dict]:
    """
    返回: { parent_name: { applies_to: str, children: [str] } }
    """
    cat_sheets: dict[str, set] = defaultdict(set)
    cat_children: dict[str, list[str]] = defaultdict(list)

    for sheet_name, txn_type in CATEGORY_SHEET_TYPES.items():
        if sheet_name not in wb.sheetnames:
            continue
        ws = wb[sheet_name]
        for row in list(ws.iter_rows(values_only=True))[1:]:
            if not row or not row[2]:
                continue
            cat1 = _clean(row[2])
            cat2 = _clean(row[3])
            if not cat1:
                continue
            cat_sheets[cat1].add(txn_type)
            if cat2 and cat2 not in cat_children[cat1]:
                cat_children[cat1].append(cat2)

    result: dict[str, dict] = {}
    for cat1, types in cat_sheets.items():
        applies_to = "both" if len(types) > 1 else list(types)[0]
        result[cat1] = {"applies_to": applies_to, "children": cat_children[cat1]}
    return result


def rebuild_categories(session, cat_map: dict[str, dict], dry_run: bool) -> dict[str, int]:
    """删除现有非系统类目，按随手记数据重建。返回 {name: id} 映射（含二级）。"""
    # 删除所有非系统类目（二级先删，否则外键报错）
    if not dry_run:
        from app.models import CategoryRule

        # 取所有非系统类目的 id
        non_sys_ids = [
            c.id for c in session.scalars(
                select(Category).where(Category.is_system.is_(False))
            )
        ]
        if non_sys_ids:
            # 1. 清空 transactions.category_id 引用
            from sqlalchemy import update as sa_update
            session.execute(
                sa_update(Transaction)
                .where(Transaction.category_id.in_(non_sys_ids))
                .values(category_id=None)
            )
            # 2. 删除 category_rules 里引用这些类目的规则
            session.execute(
                delete(CategoryRule).where(
                    CategoryRule.target_category_id.in_(non_sys_ids)
                )
            )
            session.flush()

            # 4. 先删子类目
            session.execute(
                delete(Category).where(
                    Category.is_system.is_(False),
                    Category.parent_id.isnot(None),
                )
            )
            session.flush()
            # 5. 再删一级
            session.execute(
                delete(Category).where(
                    Category.is_system.is_(False),
                    Category.parent_id.is_(None),
                )
            )
            session.flush()

    name_to_id: dict[str, int] = {}
    sort_order = 0

    for parent_name, info in sorted(cat_map.items()):
        sort_order += 10
        if dry_run:
            print(f"  [DRY] 类目: {parent_name} ({info['applies_to']})")
            for child in info["children"]:
                print(f"       └─ {child}")
            continue

        parent = Category(
            name=parent_name,
            parent_id=None,
            applies_to=info["applies_to"],
            is_system=False,
            sort_order=sort_order,
        )
        session.add(parent)
        session.flush()
        name_to_id[parent_name] = parent.id

        for i, child_name in enumerate(info["children"]):
            child = Category(
                name=child_name,
                parent_id=parent.id,
                applies_to=info["applies_to"],
                is_system=False,
                sort_order=(i + 1) * 10,
            )
            session.add(child)
            session.flush()
            name_to_id[f"{parent_name}/{child_name}"] = child.id

    # 系统类目也加进映射
    for c in session.scalars(select(Category).where(Category.is_system.is_(True))):
        name_to_id[c.name] = c.id

    print(f"  类目：{len(cat_map)} 个一级，共 {sum(len(v['children']) for v in cat_map.values())} 个二级")
    return name_to_id


# ─── Step 2: 账户 ─────────────────────────────────────────────────────────────

def _collect_accounts(wb: openpyxl.Workbook) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for sheet_name in BALANCE_SHEETS:
        if sheet_name not in wb.sheetnames:
            continue
        ws = wb[sheet_name]
        for row in list(ws.iter_rows(values_only=True))[1:]:
            if not row:
                continue
            for idx in (4, 5):
                if len(row) <= idx:
                    continue
                name = _clean(row[idx])
                if name and name not in seen:
                    seen.add(name)
                    names.append(name)
    return names


def upsert_accounts(session, names: list[str], dry_run: bool) -> dict[str, int]:
    existing = {a.name: a.id for a in session.scalars(select(Account))}
    name_to_id: dict[str, int] = dict(existing)

    # 别名归一：随手记里的账户名若已登记为某 canonical 账户的 match_key，
    # 直接指向该账户，避免重建出碎片账户（如「广发无限卡」→「广发银行信用卡(5850)」）。
    for acc in session.scalars(select(Account)):
        for key in json.loads(acc.match_keys or "[]"):
            name_to_id.setdefault(key, acc.id)

    created = 0
    fake_id = -1
    for name in names:
        if name in name_to_id:
            continue
        account_type, sub_type = ACCOUNT_TYPE_MAP.get(name, ("asset", "other"))
        if dry_run:
            print(f"  [DRY] 账户: {name} ({account_type}/{sub_type})")
            name_to_id[name] = fake_id
            fake_id -= 1
            continue
        acc = Account(
            name=name,
            account_type=account_type,
            sub_type=sub_type,
            currency="CNY",
            opening_balance=Decimal("0"),
            status="active",
            sort_order=0,
            match_keys="[]",
        )
        session.add(acc)
        session.flush()
        name_to_id[name] = acc.id
        created += 1

    print(f"  账户：{len(names)} 个，新建 {created} 个，已有 {len(names) - created} 个")
    return name_to_id


# ─── Step 3: 项目 ─────────────────────────────────────────────────────────────

def _collect_projects(wb: openpyxl.Workbook) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    for sheet_name in BALANCE_SHEETS:
        if sheet_name not in wb.sheetnames:
            continue
        ws = wb[sheet_name]
        for row in list(ws.iter_rows(values_only=True))[1:]:
            if not row or not row[11]:
                continue
            name = _clean(row[11])
            if name and name not in seen:
                seen.add(name)
                names.append(name)
    return names


def upsert_projects(session, names: list[str], dry_run: bool) -> dict[str, int]:
    existing = {p.name: p.id for p in session.scalars(select(Project))}
    name_to_id: dict[str, int] = dict(existing)

    created = 0
    fake_id = -1
    for name in names:
        if name in existing:
            continue
        if dry_run:
            print(f"  [DRY] 项目: {name}")
            name_to_id[name] = fake_id
            fake_id -= 1
            continue
        proj = Project(name=name, status="finished")
        session.add(proj)
        session.flush()
        name_to_id[name] = proj.id
        created += 1

    print(f"  项目：{len(names)} 个，新建 {created} 个，已有 {len(names) - created} 个")
    return name_to_id


# ─── Step 4: 导入流水 ─────────────────────────────────────────────────────────

def _make_note(member: str | None, raw_note: str | None) -> str | None:
    """将成员和原始备注合并为 note 字段。"""
    parts = []
    if member and member not in ("xing6937", "本人", "记账人"):
        parts.append(f"[{member}]")
    if raw_note:
        parts.append(str(raw_note).strip())
    return " ".join(parts) or None


def _category_id(cat_map: dict[str, int], cat1_raw: str | None, cat2_raw: str | None) -> int | None:
    if cat1_raw and cat2_raw:
        category_id = cat_map.get(f"{cat1_raw}/{cat2_raw}")
        if category_id is not None:
            return category_id
    if cat1_raw:
        return cat_map.get(cat1_raw)
    return None


def _add_transaction(
    session,
    *,
    type_: str,
    occurred_at: datetime,
    amount: Decimal,
    account_id: int | None = None,
    from_account_id: int | None = None,
    to_account_id: int | None = None,
    category_id: int | None = None,
    project_id: int | None = None,
    counter_party: str | None = None,
    note: str | None = None,
    order_id: str,
    dry_run: bool,
) -> bool:
    if amount == 0:
        return False
    if dry_run:
        return True
    txn = Transaction(
        type=type_,
        occurred_at=occurred_at,
        amount=amount,
        refunded_amount=Decimal("0"),
        currency="CNY",
        account_id=account_id,
        from_account_id=from_account_id,
        to_account_id=to_account_id,
        category_id=category_id,
        project_id=project_id,
        counter_party=counter_party,
        note=note,
        source_channel="suishouji",
        source_order_id=order_id,
        status="normal",
    )
    session.add(txn)
    return True


def import_transactions(
    session,
    wb: openpyxl.Workbook,
    cat_map: dict[str, int],
    acc_map: dict[str, int],
    proj_map: dict[str, int],
    dry_run: bool,
    cutoff: date | None = None,
    keep_after: set[str] | None = None,
) -> None:
    # 已有的 suishouji source_order_id，用于幂等去重
    existing_ids: set[str] = set(
        session.scalars(
            select(Transaction.source_order_id).where(
                Transaction.source_channel == "suishouji",
                Transaction.source_order_id.isnot(None),
            )
        )
    )
    keep_after = keep_after or set()

    total_new = 0
    total_skip = 0
    total_skip_cutoff = 0

    for sheet_name in BALANCE_SHEETS:
        if sheet_name not in wb.sheetnames:
            continue
        ws = wb[sheet_name]
        rows = list(ws.iter_rows(values_only=True))[1:]
        sheet_new = 0

        for idx, row in enumerate(rows):
            if not row or row[0] is None:
                continue

            # 列：类型 日期 一级分类 二级分类 账户1 账户2 账户币种 金额 成员 商家 项目分类 项目 记账人 备注 [图片]
            cat1_raw = _clean(row[2])
            cat2_raw = _clean(row[3])
            acc1_name = _clean(row[4])
            acc2_name = _clean(row[5])
            amount_raw = row[7]
            member = _clean(row[8])
            merchant = _clean(row[9])
            proj_name = _clean(row[11])
            note_raw = _clean(row[13])

            # 幂等 ID
            order_id = f"suishouji_{sheet_name}_{idx}"
            if order_id in existing_ids:
                total_skip += 1
                continue

            occurred_at = _parse_datetime(row[1])

            # 截止日切割：cutoff 之后的流水只保留"保留组"账户，其余交给原始账单
            if cutoff is not None and occurred_at.date() > cutoff:
                involved = {n for n in (acc1_name, acc2_name) if n}
                if not (involved & keep_after):
                    total_skip_cutoff += 1
                    continue

            amount_abs = _parse_amount(amount_raw, absolute=True)
            amount_signed = _parse_amount(amount_raw, absolute=False)
            if amount_abs is None or amount_signed is None:
                continue

            category_id = _category_id(cat_map, cat1_raw, cat2_raw)
            account1_id = acc_map.get(acc1_name) if acc1_name else None
            account2_id = acc_map.get(acc2_name) if acc2_name else None

            project_id = proj_map.get(proj_name) if proj_name else None
            note = _make_note(member, note_raw)

            created = False
            if sheet_name == "支出":
                if account1_id is None:
                    continue
                # 随手记「支出」表里负数金额表示退款/冲正/平账（钱回到账户），
                # 需按真实方向落账为 income，否则会被当成又一笔支出，符号翻倍出错。
                created = _add_transaction(
                    session,
                    type_="income" if amount_signed < 0 else "expense",
                    occurred_at=occurred_at,
                    amount=amount_abs,
                    account_id=account1_id,
                    category_id=category_id,
                    project_id=project_id,
                    counter_party=merchant,
                    note=note,
                    order_id=order_id,
                    dry_run=dry_run,
                )
            elif sheet_name in ("收入", "退款", "免债"):
                if account1_id is None:
                    continue
                # 退款、免债在余额上都是账户增加，金额取绝对值。
                # 「收入」表里负数金额表示补税等真实支出（钱离开账户），按支出落账。
                created = _add_transaction(
                    session,
                    type_="expense"
                    if sheet_name == "收入" and amount_signed < 0
                    else "income",
                    occurred_at=occurred_at,
                    amount=amount_abs,
                    account_id=account1_id,
                    category_id=category_id,
                    project_id=project_id,
                    counter_party=merchant,
                    note=note,
                    order_id=order_id,
                    dry_run=dry_run,
                )
            elif sheet_name in ("转账", "借出", "收债", "借入", "还债"):
                if account1_id is None or account2_id is None:
                    continue
                created = _add_transaction(
                    session,
                    type_="transfer",
                    occurred_at=occurred_at,
                    amount=amount_abs,
                    from_account_id=account1_id,
                    to_account_id=account2_id,
                    project_id=project_id,
                    counter_party=merchant,
                    note=note,
                    order_id=order_id,
                    dry_run=dry_run,
                )
            elif sheet_name in ("余额变更", "负债变更"):
                if account1_id is None:
                    continue
                created = _add_transaction(
                    session,
                    type_="adjustment",
                    occurred_at=occurred_at,
                    amount=amount_signed,
                    account_id=account1_id,
                    category_id=category_id,
                    project_id=project_id,
                    counter_party=merchant,
                    note=note,
                    order_id=order_id,
                    dry_run=dry_run,
                )

            if not created:
                continue

            sheet_new += 1
            total_new += 1

        if not dry_run:
            session.flush()
        print(f"  {sheet_name}：新导入 {sheet_new} 笔")

    msg = f"  流水合计：新导入 {total_new} 笔，跳过（已存在）{total_skip} 笔"
    if cutoff is not None:
        msg += f"，跳过（{cutoff} 后交给账单）{total_skip_cutoff} 笔"
    print(msg)


# ─── 主入口 ───────────────────────────────────────────────────────────────────

def main() -> None:
    args = _parse_args()
    xlsx_path = Path(args.xlsx)
    dry_run: bool = args.dry_run
    cutoff = _parse_cutoff(args.until)
    keep_after = {n.strip() for n in args.keep_after.split(",") if n.strip()}
    if cutoff is not None:
        print(f"截止日切割：≤{cutoff} 全量保留；>{cutoff} 仅保留账户 {sorted(keep_after) or '（无）'}")

    if not xlsx_path.exists():
        print(f"文件不存在: {xlsx_path}")
        sys.exit(1)

    print(f"加载账单: {xlsx_path}")
    wb = _load_wb(xlsx_path)

    print("\n[1/4] 分析类目…")
    cat_data = _collect_categories(wb)

    print("[2/4] 分析账户…")
    acc_names = _collect_accounts(wb)

    print("[3/4] 分析项目…")
    proj_names = _collect_projects(wb)

    print(f"\n共 {len(cat_data)} 个一级类目，{len(acc_names)} 个账户，{len(proj_names)} 个项目")

    if dry_run:
        print("\n[DRY RUN] 以下变更将被执行：")
        with next(get_session()) as session:
            cat_map = rebuild_categories(session, cat_data, dry_run=True)
            acc_map = upsert_accounts(session, acc_names, dry_run=True)
            proj_map = upsert_projects(session, proj_names, dry_run=True)
            import_transactions(
                session, wb, cat_map, acc_map, proj_map, dry_run=True,
                cutoff=cutoff, keep_after=keep_after,
            )
        return

    with next(get_session()) as session:
        existing_suishouji = session.scalar(
            select(Transaction.id)
            .where(Transaction.source_channel == "suishouji")
            .limit(1)
        )
        if existing_suishouji is not None and not args.replace:
            print(
                "\n已存在随手记导入流水。为避免旧导入和新规则混用，"
                "请加 --replace 完整重建：\n"
                "  uv run python scripts/import_suishouji.py --xlsx 随手记账单.xlsx --replace"
            )
            sys.exit(1)

        if args.replace:
            deleted = session.query(Transaction).filter(
                Transaction.source_channel == "suishouji"
            ).delete(synchronize_session=False)
            session.flush()
            print(f"\n[0/4] 删除旧随手记流水：{deleted} 笔")

        print("\n[1/4] 重建类目…")
        cat_map = rebuild_categories(session, cat_data, dry_run=False)

        print("[2/4] 创建账户…")
        acc_map = upsert_accounts(session, acc_names, dry_run=False)

        print("[3/4] 创建项目…")
        proj_map = upsert_projects(session, proj_names, dry_run=False)

        print("[4/4] 导入流水…")
        import_transactions(
            session, wb, cat_map, acc_map, proj_map, dry_run=False,
            cutoff=cutoff, keep_after=keep_after,
        )

        session.commit()

    print("\n✓ 导入完成")


if __name__ == "__main__":
    main()
