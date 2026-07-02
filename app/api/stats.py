"""统计 API。"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, extract, func, or_, select
from sqlalchemy.orm import Session

from app.core.db import get_session
from app.models import Account, Category, Transaction
from app.services.balance import compute_all_balances

router = APIRouter(prefix="/api/stats", tags=["stats"])


def _month_range(year: int, month: int) -> tuple[datetime, datetime]:
    """返回某月的 [start, end) datetime。"""
    start = datetime(year, month, 1)
    if month == 12:
        end = datetime(year + 1, 1, 1)
    else:
        end = datetime(year, month + 1, 1)
    return start, end


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    """把 (year, month) 平移 delta 个月。"""
    idx = year * 12 + (month - 1) + delta
    return idx // 12, idx % 12 + 1


def _latest_data_month(session: Session) -> tuple[int, int] | None:
    """最近一个有收支记录的年月（无数据返回 None）。"""
    row = session.execute(
        select(
            extract("year", Transaction.occurred_at),
            extract("month", Transaction.occurred_at),
        )
        .where(Transaction.type.in_(["expense", "income"]))
        .order_by(Transaction.occurred_at.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    return int(row[0]), int(row[1])


def _daterange_months(start: date, end: date) -> list[tuple[int, int]]:
    """[start, end] 覆盖的逐月 (year, month) 列表（按月，含首尾月）。"""
    out: list[tuple[int, int]] = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        y, m = _shift_month(y, m, 1)
    return out


def _explicit_period(
    start: str | None, end: str | None
) -> tuple[datetime, datetime] | None:
    """把 ISO 日期 start/end（闭区间）解析为 [start00:00, end+1天) 的半开区间。
    只在两者都给出时生效，否则返回 None（交回默认的近 N 月逻辑）。"""
    if not start or not end:
        return None
    s = date.fromisoformat(start)
    e = date.fromisoformat(end)
    if e < s:
        s, e = e, s
    start_dt = datetime(s.year, s.month, s.day)
    end_dt = datetime(e.year, e.month, e.day) + timedelta(days=1)
    return start_dt, end_dt


@router.get("/overview")
def overview(session: Session = Depends(get_session)) -> dict:
    """总览摘要：本月/上月收支，账户余额汇总，待处理提醒。"""
    today = date.today()

    def _sum(type_: str, start: datetime, end: datetime) -> Decimal:
        val = session.scalar(
            select(func.sum(Transaction.amount - Transaction.refunded_amount)).where(
                and_(
                    Transaction.type == type_,
                    Transaction.occurred_at >= start,
                    Transaction.occurred_at < end,
                    Transaction.status != "closed",
                )
            )
        )
        return val or Decimal("0")

    # 参考月：当前月若无数据，回退到最近一个有数据的月份，避免总览全 0。
    cur_start, cur_end = _month_range(today.year, today.month)
    cur_has_data = bool(
        session.scalar(
            select(func.count(Transaction.id)).where(
                and_(
                    Transaction.type.in_(["expense", "income"]),
                    Transaction.occurred_at >= cur_start,
                    Transaction.occurred_at < cur_end,
                )
            )
        )
    )
    if cur_has_data:
        ref_year, ref_month, ref_is_current = today.year, today.month, True
    else:
        latest = _latest_data_month(session)
        if latest is None:
            ref_year, ref_month = today.year, today.month
        else:
            ref_year, ref_month = latest
        ref_is_current = False

    cur_start, cur_end = _month_range(ref_year, ref_month)
    prev_y, prev_m = _shift_month(ref_year, ref_month, -1)
    prev_start, prev_end = _month_range(prev_y, prev_m)

    cur_expense = _sum("expense", cur_start, cur_end)
    cur_income = _sum("income", cur_start, cur_end)
    prev_expense = _sum("expense", prev_start, prev_end)
    prev_income = _sum("income", prev_start, prev_end)

    # 账户余额（隐藏账户不计入总览与净值）
    accounts = session.scalars(
        select(Account)
        .where(Account.status != "inactive")
        .order_by(Account.sort_order, Account.id)
    ).all()
    balances = compute_all_balances(session)
    account_list = [
        {
            "id": acc.id,
            "name": acc.name,
            "account_type": acc.account_type,
            "balance": float(balances.get(acc.id, Decimal("0"))),
        }
        for acc in accounts
    ]
    total_asset = sum(
        b["balance"]
        for b in account_list
        if b["account_type"] == "asset"
    )
    total_liability = sum(
        -b["balance"]
        for b in account_list
        if b["account_type"] == "liability" and b["balance"] < 0
    )

    # 提醒：未分类数量。历史手工数据可能是 NULL，导入数据通常落到系统类目"未分类"。
    unclassified_id = session.scalars(
        select(Category.id).where(
            Category.name == "未分类", Category.is_system.is_(True)
        )
    ).first()
    unclassified_condition = (
        Transaction.category_id.is_(None)
        if unclassified_id is None
        else or_(
            Transaction.category_id.is_(None),
            Transaction.category_id == unclassified_id,
        )
    )
    uncategorized = session.scalar(
        select(func.count(Transaction.id)).where(
            and_(
                unclassified_condition,
                Transaction.type.in_(["expense", "income"]),
            )
        )
    ) or 0

    return {
        "current_month": {
            "year": ref_year,
            "month": ref_month,
            "is_current": ref_is_current,
            "income": float(cur_income),
            "expense": float(cur_expense),
            "net": float(cur_income - cur_expense),
        },
        "previous_month": {
            "year": prev_y,
            "month": prev_m,
            "income": float(prev_income),
            "expense": float(prev_expense),
            "net": float(prev_income - prev_expense),
        },
        "total_asset": float(total_asset),
        "total_liability": float(total_liability),
        "net_worth": float(total_asset - total_liability),
        "accounts": account_list,
        "alerts": {
            "uncategorized": uncategorized,
        },
    }


@router.get("/monthly")
def monthly(
    months: int = Query(default=12, ge=1, le=60),
    start: str | None = None,
    end: str | None = None,
    session: Session = Depends(get_session),
) -> list[dict]:
    """收支数据（用于折线图）。给定 start/end 时用自定义区间，否则近 N 个月。"""
    today = date.today()
    result = []

    if start and end:
        s = date.fromisoformat(start)
        e = date.fromisoformat(end)
        if e < s:
            s, e = e, s
        month_list = _daterange_months(s, e)
    else:
        month_list = [
            _shift_month(today.year, today.month, -i)
            for i in range(months - 1, -1, -1)
        ]

    for year, month in month_list:
        start_r, end_r = _month_range(year, month)

        def _sum(type_: str, lo: datetime = start_r, hi: datetime = end_r) -> Decimal:
            val = session.scalar(
                select(
                    func.sum(Transaction.amount - Transaction.refunded_amount)
                ).where(
                    and_(
                        Transaction.type == type_,
                        Transaction.occurred_at >= lo,
                        Transaction.occurred_at < hi,
                        Transaction.status != "closed",
                    )
                )
            )
            return val or Decimal("0")

        income = _sum("income")
        expense = _sum("expense")
        result.append(
            {
                "year": year,
                "month": month,
                "label": f"{year}-{month:02d}",
                "income": float(income),
                "expense": float(expense),
                "net": float(income - expense),
            }
        )

    return result


@router.get("/categories")
def categories(
    type: str = Query(default="expense"),
    year: int | None = None,
    month: int | None = None,
    session: Session = Depends(get_session),
) -> list[dict]:
    """类目分布（饼图数据）。默认本月 expense。"""
    today = date.today()
    y = year or today.year
    m = month or today.month
    start, end = _month_range(y, m)

    rows = session.execute(
        select(
            Transaction.category_id,
            func.sum(Transaction.amount - Transaction.refunded_amount).label("total"),
        )
        .where(
            and_(
                Transaction.type == type,
                Transaction.occurred_at >= start,
                Transaction.occurred_at < end,
                Transaction.status != "closed",
            )
        )
        .group_by(Transaction.category_id)
        .order_by(func.sum(Transaction.amount - Transaction.refunded_amount).desc())
    ).all()

    # 取类目名称
    categories = {
        c.id: c.name
        for c in session.scalars(select(Category)).all()
    }

    return [
        {
            "category_id": row.category_id,
            "name": categories.get(row.category_id, "未分类"),
            "value": float(row.total),
        }
        for row in rows
    ]


@router.get("/recent_transactions")
def recent_transactions(
    limit: int = Query(default=10, ge=1, le=50),
    session: Session = Depends(get_session),
) -> list[dict]:
    """最近 N 笔交易（总览页用）。"""
    accounts = {
        a.id: a.name
        for a in session.scalars(select(Account)).all()
    }
    categories = {
        c.id: c.name
        for c in session.scalars(select(Category)).all()
    }

    txns = session.scalars(
        select(Transaction)
        .where(Transaction.type.in_(["expense", "income", "transfer"]))
        .order_by(Transaction.occurred_at.desc(), Transaction.id.desc())
        .limit(limit)
    ).all()

    result = []
    for t in txns:
        result.append(
            {
                "id": t.id,
                "type": t.type,
                "occurred_at": t.occurred_at.strftime("%Y-%m-%d"),
                "amount": float(t.amount - t.refunded_amount),
                "counter_party": t.counter_party,
                "product_desc": t.product_desc,
                "category_name": categories.get(t.category_id) if t.category_id else None,
                "account_name": accounts.get(t.account_id) if t.account_id else None,
            }
        )
    return result


@router.get("/net_worth_trend")
def net_worth_trend(
    months: int = Query(default=24, ge=1, le=120),
    start: str | None = None,
    end: str | None = None,
    session: Session = Depends(get_session),
) -> list[dict]:
    """近 N 个月每月末的净资产 / 总资产 / 总负债（用于面积/折线图）。

    只统计活跃账户（隐藏账户如日元/bui费为历史噪声，不计入净值）。
    净资产 = Σ 资产账户余额 −（Σ 负债账户欠款，即余额为负的负债账户取正）。
    """
    accounts = session.scalars(
        select(Account).where(Account.status != "inactive")
    ).all()
    acct_type = {a.id: a.account_type for a in accounts}
    running: dict[int, Decimal] = {
        a.id: Decimal(a.opening_balance or 0) for a in accounts
    }
    valid_ids = set(acct_type)

    # 一次性拉全部交易，按 (account, 年月) 汇总每月净变动
    txns = session.execute(
        select(
            Transaction.type,
            Transaction.occurred_at,
            Transaction.amount,
            Transaction.refunded_amount,
            Transaction.account_id,
            Transaction.from_account_id,
            Transaction.to_account_id,
        ).where(Transaction.status != "closed")
    ).all()

    from collections import defaultdict

    delta: dict[tuple[int, int, int], Decimal] = defaultdict(lambda: Decimal("0"))

    def _add(acc_id: int | None, ym: tuple[int, int], v: Decimal) -> None:
        if acc_id in valid_ids:
            delta[(acc_id, ym[0], ym[1])] += v

    earliest = None
    for t in txns:
        ym = (t.occurred_at.year, t.occurred_at.month)
        if earliest is None or ym < earliest:
            earliest = ym
        amt = Decimal(t.amount or 0)
        ref = Decimal(t.refunded_amount or 0)
        if t.type == "income":
            _add(t.account_id, ym, amt)
        elif t.type == "expense":
            _add(t.account_id, ym, -(amt - ref))
        elif t.type == "transfer":
            _add(t.to_account_id, ym, amt)
            _add(t.from_account_id, ym, -amt)
        elif t.type == "adjustment":
            _add(t.account_id, ym, amt)

    today = date.today()
    if earliest is None:
        earliest = (today.year, today.month)

    # 请求窗口的月份列表：给定 start/end 用自定义区间，否则近 N 月
    if start and end:
        s = date.fromisoformat(start)
        e = date.fromisoformat(end)
        if e < s:
            s, e = e, s
        window = _daterange_months(s, e)
    else:
        window = [
            _shift_month(today.year, today.month, -i)
            for i in range(months - 1, -1, -1)
        ]
    window_set = set(window)

    # 从最早月一路累加到当前月，落在窗口内的记录净值
    start_idx = earliest[0] * 12 + (earliest[1] - 1)
    end_idx = today.year * 12 + (today.month - 1)
    snapshots: dict[tuple[int, int], dict] = {}
    for idx in range(start_idx, end_idx + 1):
        y, m = idx // 12, idx % 12 + 1
        for aid in valid_ids:
            d = delta.get((aid, y, m))
            if d:
                running[aid] += d
        if (y, m) in window_set:
            assets = sum(
                (b for aid, b in running.items() if acct_type[aid] == "asset"),
                Decimal("0"),
            )
            liab = sum(
                (-b for aid, b in running.items()
                 if acct_type[aid] == "liability" and b < 0),
                Decimal("0"),
            )
            snapshots[(y, m)] = {
                "label": f"{y}-{m:02d}",
                "assets": float(assets),
                "liabilities": float(liab),
                "net_worth": float(assets - liab),
            }

    return [snapshots[ym] for ym in window if ym in snapshots]


def _period_from_months(months: int) -> tuple[datetime, datetime]:
    """返回覆盖“近 months 个月（含本月）”的 [start, end) 区间。"""
    today = date.today()
    sy, sm = _shift_month(today.year, today.month, -(months - 1))
    start, _ = _month_range(sy, sm)
    _, end = _month_range(today.year, today.month)
    return start, end


def _resolve_period(
    session: Session,
    months: int,
    year: int | None,
    month: int | None,
) -> tuple[datetime, datetime]:
    """统一的期间解析：指定 year+month 用单月；否则用近 months 月。
    若近 months 月无任何数据，回退到“最近有数据月往前 months 月”。"""
    if year and month:
        return _month_range(year, month)
    start, end = _period_from_months(months)
    has = session.scalar(
        select(func.count(Transaction.id)).where(
            and_(Transaction.occurred_at >= start, Transaction.occurred_at < end)
        )
    )
    if has:
        return start, end
    latest = _latest_data_month(session)
    if latest is None:
        return start, end
    ly, lm = latest
    sy, sm = _shift_month(ly, lm, -(months - 1))
    start, _ = _month_range(sy, sm)
    _, end = _month_range(ly, lm)
    return start, end


@router.get("/category_breakdown")
def category_breakdown(
    type: str = Query(default="expense"),
    months: int = Query(default=12, ge=1, le=120),
    year: int | None = None,
    month: int | None = None,
    start: str | None = None,
    end: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    """一级/二级类目分层汇总，支持下钻。

    区间优先级：start+end（自定义）> year+month（单月）> 近 months 月。
    返回 {period:{start,end}, total, roots:[{category_id,name,value,children:[...]}]}。
    """
    explicit = _explicit_period(start, end)
    if explicit is not None:
        start, end = explicit
    else:
        start, end = _resolve_period(session, months, year, month)

    rows = session.execute(
        select(
            Transaction.category_id,
            func.sum(Transaction.amount - Transaction.refunded_amount),
        )
        .where(
            and_(
                Transaction.type == type,
                Transaction.occurred_at >= start,
                Transaction.occurred_at < end,
                Transaction.status != "closed",
            )
        )
        .group_by(Transaction.category_id)
    ).all()

    cats = {c.id: c for c in session.scalars(select(Category)).all()}

    # 汇总到 (root_id) -> {value, children:{child_id: value}}
    roots: dict[int | None, dict] = {}

    def _root_of(cat_id: int | None) -> tuple[int | None, int | None]:
        """返回 (root_id, leaf_id)。leaf_id 为 None 表示直接挂在根上。"""
        if cat_id is None:
            return None, None
        cat = cats.get(cat_id)
        if cat is None:
            return None, None
        if cat.parent_id is None:
            return cat.id, None
        return cat.parent_id, cat.id

    total = Decimal("0")
    for cat_id, val in rows:
        v = Decimal(val or 0)
        if v == 0:
            continue
        total += v
        root_id, leaf_id = _root_of(cat_id)
        node = roots.setdefault(root_id, {"value": Decimal("0"), "children": {}})
        node["value"] += v
        if leaf_id is not None:
            node["children"][leaf_id] = node["children"].get(leaf_id, Decimal("0")) + v

    def _name(cid: int | None) -> str:
        if cid is None:
            return "未分类"
        c = cats.get(cid)
        return c.name if c else "未分类"

    result_roots = []
    for root_id, node in roots.items():
        children = [
            {
                "category_id": cid,
                "name": _name(cid),
                "value": float(v),
            }
            for cid, v in sorted(
                node["children"].items(), key=lambda kv: kv[1], reverse=True
            )
        ]
        result_roots.append(
            {
                "category_id": root_id,
                "name": _name(root_id),
                "value": float(node["value"]),
                "children": children,
            }
        )
    result_roots.sort(key=lambda r: r["value"], reverse=True)

    return {
        "period": {
            "start": start.date().isoformat(),
            "end": (end.date() - timedelta(days=1)).isoformat(),
        },
        "type": type,
        "total": float(total),
        "roots": result_roots,
    }


@router.get("/top_merchants")
def top_merchants(
    type: str = Query(default="expense"),
    months: int = Query(default=12, ge=1, le=120),
    limit: int = Query(default=12, ge=1, le=50),
    year: int | None = None,
    month: int | None = None,
    start: str | None = None,
    end: str | None = None,
    session: Session = Depends(get_session),
) -> list[dict]:
    """按交易方(counter_party)汇总的 Top 商户/对手方。"""
    explicit = _explicit_period(start, end)
    if explicit is not None:
        start, end = explicit
    else:
        start, end = _resolve_period(session, months, year, month)

    rows = session.execute(
        select(
            Transaction.counter_party,
            func.sum(Transaction.amount - Transaction.refunded_amount).label("total"),
            func.count(Transaction.id),
        )
        .where(
            and_(
                Transaction.type == type,
                Transaction.occurred_at >= start,
                Transaction.occurred_at < end,
                Transaction.status != "closed",
                Transaction.counter_party.isnot(None),
                Transaction.counter_party != "",
            )
        )
        .group_by(Transaction.counter_party)
        .order_by(func.sum(Transaction.amount - Transaction.refunded_amount).desc())
        .limit(limit)
    ).all()

    return [
        {"name": r[0], "value": float(r[1] or 0), "count": int(r[2])}
        for r in rows
    ]


@router.get("/daifu_summary")
def daifu_summary(
    months: int = Query(default=12, ge=1, le=120),
    year: int | None = None,
    month: int | None = None,
    start: str | None = None,
    end: str | None = None,
    session: Session = Depends(get_session),
) -> dict:
    """区间内“代付（老婆）”支出的合计与笔数。代付以交易备注“亲友代付”为标记。"""
    explicit = _explicit_period(start, end)
    if explicit is not None:
        start_dt, end_dt = explicit
    else:
        start_dt, end_dt = _resolve_period(session, months, year, month)

    row = session.execute(
        select(
            func.coalesce(
                func.sum(Transaction.amount - Transaction.refunded_amount), 0
            ),
            func.count(Transaction.id),
        ).where(
            and_(
                Transaction.type == "expense",
                Transaction.note == "亲友代付",
                Transaction.occurred_at >= start_dt,
                Transaction.occurred_at < end_dt,
                Transaction.status != "closed",
            )
        )
    ).first()
    return {"total": float(row[0] or 0), "count": int(row[1] or 0)}
