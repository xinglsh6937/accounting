"""账户 API。"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_session
from app.models import Account, Category, Transaction
from app.schemas.account import AccountCreate, AccountOut, AccountUpdate
from app.services.balance import compute_all_balances

router = APIRouter(prefix="/api/accounts", tags=["accounts"])


@router.get("", response_model=list[AccountOut])
def list_accounts(session: Session = Depends(get_session)) -> list[AccountOut]:
    """账户列表，含实时余额 + 对账差额。隐藏（inactive）账户不返回。"""
    accounts = session.scalars(
        select(Account)
        .where(Account.status != "inactive")
        .order_by(Account.sort_order, Account.id)
    ).all()
    balances = compute_all_balances(session)
    out: list[AccountOut] = []
    for acc in accounts:
        item = AccountOut.model_validate(acc)
        item.balance = balances.get(acc.id, Decimal("0"))
        if acc.statement_balance is not None:
            # 差额 = 系统余额 - 账单期末余额
            # 资产账户：正值=系统多算了；负值=系统少算了
            # 负债账户：opening_balance 一般为负（欠款），系统余额也是负的；
            #   而 statement_balance 通常账单写正数（应还款额）。统一约定：
            #   用户填写 statement_balance 时按账单原始符号填，差额按相同方向比较
            item.reconcile_diff = item.balance - acc.statement_balance
        out.append(item)
    return out


@router.post("", response_model=AccountOut)
def create_account(
    payload: AccountCreate, session: Session = Depends(get_session)
) -> AccountOut:
    """手动创建账户。"""
    acc = Account(
        name=payload.name,
        account_type=payload.account_type,
        sub_type=payload.sub_type,
        currency=payload.currency,
        opening_balance=payload.opening_balance,
        opening_date=payload.opening_date,
        statement_day=payload.statement_day,
        due_day=payload.due_day,
        credit_limit=payload.credit_limit,
        match_keys=json.dumps(payload.match_keys, ensure_ascii=False),
        note=payload.note,
    )
    session.add(acc)
    session.commit()
    session.refresh(acc)
    return AccountOut.model_validate(acc)


@router.put("/{account_id}", response_model=AccountOut)
def update_account(
    account_id: int,
    payload: AccountUpdate,
    session: Session = Depends(get_session),
) -> AccountOut:
    """更新账户。"""
    acc = session.get(Account, account_id)
    if acc is None:
        raise HTTPException(status_code=404, detail="账户不存在")
    data = payload.model_dump(exclude_unset=True)
    if "match_keys" in data:
        acc.match_keys = json.dumps(data.pop("match_keys"), ensure_ascii=False)
    for key, value in data.items():
        setattr(acc, key, value)
    session.commit()
    session.refresh(acc)
    item = AccountOut.model_validate(acc)
    item.balance = compute_all_balances(session).get(acc.id, Decimal("0"))
    return item


class AdjustRequest(BaseModel):
    target_balance: Decimal
    note: str | None = None


@router.post("/{account_id}/adjust", response_model=AccountOut)
def adjust_balance(
    account_id: int,
    payload: AdjustRequest,
    session: Session = Depends(get_session),
) -> AccountOut:
    """余额调整：创建一笔 adjustment 交易使账户余额等于目标值。"""
    acc = session.get(Account, account_id)
    if acc is None:
        raise HTTPException(status_code=404, detail="账户不存在")

    balances = compute_all_balances(session)
    current = balances.get(account_id, Decimal("0"))
    diff = payload.target_balance - current

    if diff == Decimal("0"):
        item = AccountOut.model_validate(acc)
        item.balance = current
        return item

    adj_cat = session.scalars(
        select(Category).where(Category.name == "余额调整", Category.is_system.is_(True))
    ).first()

    txn = Transaction(
        type="adjustment",
        occurred_at=datetime.now(),
        amount=diff,
        currency="CNY",
        account_id=account_id,
        category_id=adj_cat.id if adj_cat else None,
        note=payload.note or f"余额调整：{current} → {payload.target_balance}",
        source_channel="manual",
        refunded_amount=Decimal("0"),
        status="normal",
    )
    session.add(txn)
    session.commit()
    session.refresh(acc)
    item = AccountOut.model_validate(acc)
    item.balance = payload.target_balance
    return item
