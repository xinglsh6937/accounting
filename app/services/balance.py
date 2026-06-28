"""账户余额计算。

公式（详见 docs/data-model.md §2.1）：
  余额 = 期初余额
       + Σ income(account_id)
       - Σ expense净额(account_id)          净额 = amount - refunded_amount
       + Σ transfer(to_account_id)
       - Σ transfer(from_account_id)
       + Σ adjustment(account_id)

M1 直接实时计算，数据量小无性能问题。
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Account, Transaction

_ZERO = Decimal("0")


def compute_all_balances(session: Session) -> dict[int, Decimal]:
    """返回 {account_id: 当前余额}。"""
    accounts = session.scalars(select(Account)).all()
    balances: dict[int, Decimal] = {
        a.id: Decimal(a.opening_balance or 0) for a in accounts
    }

    # 收入
    rows = session.execute(
        select(Transaction.account_id, func.sum(Transaction.amount))
        .where(Transaction.type == "income")
        .group_by(Transaction.account_id)
    ).all()
    for acc_id, total in rows:
        if acc_id is not None:
            balances[acc_id] = balances.get(acc_id, _ZERO) + Decimal(total or 0)

    # 支出（净额）
    rows = session.execute(
        select(
            Transaction.account_id,
            func.sum(Transaction.amount - Transaction.refunded_amount),
        )
        .where(Transaction.type == "expense")
        .group_by(Transaction.account_id)
    ).all()
    for acc_id, total in rows:
        if acc_id is not None:
            balances[acc_id] = balances.get(acc_id, _ZERO) - Decimal(total or 0)

    # 转账转入
    rows = session.execute(
        select(Transaction.to_account_id, func.sum(Transaction.amount))
        .where(Transaction.type == "transfer")
        .group_by(Transaction.to_account_id)
    ).all()
    for acc_id, total in rows:
        if acc_id is not None:
            balances[acc_id] = balances.get(acc_id, _ZERO) + Decimal(total or 0)

    # 转账转出
    rows = session.execute(
        select(Transaction.from_account_id, func.sum(Transaction.amount))
        .where(Transaction.type == "transfer")
        .group_by(Transaction.from_account_id)
    ).all()
    for acc_id, total in rows:
        if acc_id is not None:
            balances[acc_id] = balances.get(acc_id, _ZERO) - Decimal(total or 0)

    # 余额调整
    rows = session.execute(
        select(Transaction.account_id, func.sum(Transaction.amount))
        .where(Transaction.type == "adjustment")
        .group_by(Transaction.account_id)
    ).all()
    for acc_id, total in rows:
        if acc_id is not None:
            balances[acc_id] = balances.get(acc_id, _ZERO) + Decimal(total or 0)

    return balances


def get_balance(session: Session, account_id: int) -> Decimal:
    """单账户余额。"""
    return compute_all_balances(session).get(account_id, _ZERO)
