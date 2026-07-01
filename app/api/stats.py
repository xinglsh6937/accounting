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


@router.get("/overview")
def overview(session: Session = Depends(get_session)) -> dict:
    """总览摘要：本月/上月收支，账户余额汇总，待处理提醒。"""
    today = date.today()
    cur_start, cur_end = _month_range(today.year, today.month)

    if today.month == 1:
        prev_start, prev_end = _month_range(today.year - 1, 12)
    else:
        prev_start, prev_end = _month_range(today.year, today.month - 1)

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
            "year": today.year,
            "month": today.month,
            "income": float(cur_income),
            "expense": float(cur_expense),
            "net": float(cur_income - cur_expense),
        },
        "previous_month": {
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
    session: Session = Depends(get_session),
) -> list[dict]:
    """近 N 个月的收支数据（用于折线图）。"""
    today = date.today()
    result = []

    for i in range(months - 1, -1, -1):
        # 往前推 i 个月
        month = (today.month - 1 - i) % 12 + 1
        year = today.year + ((today.month - 1 - i) // 12)

        start, end = _month_range(year, month)

        def _sum(type_: str) -> Decimal:
            val = session.scalar(
                select(
                    func.sum(Transaction.amount - Transaction.refunded_amount)
                ).where(
                    and_(
                        Transaction.type == type_,
                        Transaction.occurred_at >= start,
                        Transaction.occurred_at < end,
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
