"""交易 API。"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.core.db import get_session
from app.models import Account, Category, Project, Transaction
from app.schemas.import_ import AiCategorizeResult
from app.schemas.transaction import (
    TransactionCreate,
    TransactionList,
    TransactionOut,
    TransactionUpdate,
)
from app.services.ai_inference import ai_categorize_pending

router = APIRouter(prefix="/api/transactions", tags=["transactions"])


def _enrich(
    txn: Transaction,
    accounts: dict[int, str],
    categories: dict[int, str],
    projects: dict[int, str],
) -> TransactionOut:
    item = TransactionOut.model_validate(txn)
    item.net_amount = txn.amount - txn.refunded_amount
    item.account_name = accounts.get(txn.account_id) if txn.account_id else None
    item.from_account_name = (
        accounts.get(txn.from_account_id) if txn.from_account_id else None
    )
    item.to_account_name = (
        accounts.get(txn.to_account_id) if txn.to_account_id else None
    )
    item.category_name = (
        categories.get(txn.category_id) if txn.category_id else None
    )
    item.project_name = (
        projects.get(txn.project_id) if txn.project_id else None
    )
    return item


def _name_maps(
    session: Session,
) -> tuple[dict[int, str], dict[int, str], dict[int, str]]:
    accounts = {
        a.id: a.name for a in session.scalars(select(Account)).all()
    }
    categories = {
        c.id: c.name for c in session.scalars(select(Category)).all()
    }
    projects = {
        p.id: p.name for p in session.scalars(select(Project)).all()
    }
    return accounts, categories, projects


@router.get("", response_model=TransactionList)
def list_transactions(
    session: Session = Depends(get_session),
    account_id: int | None = None,
    category_id: int | None = None,
    type: str | None = None,
    project_id: int | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    keyword: str | None = None,
    daifu: bool | None = None,
    sort: str | None = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> TransactionList:
    """交易分页列表，支持多条件筛选。daifu=true 仅看带"亲友代付"标记的代付支出。"""
    conditions = []
    if daifu:
        conditions.append(Transaction.note == "亲友代付")
    if account_id is not None:
        conditions.append(
            or_(
                Transaction.account_id == account_id,
                Transaction.from_account_id == account_id,
                Transaction.to_account_id == account_id,
            )
        )
    if category_id is not None:
        conditions.append(Transaction.category_id == category_id)
    if type is not None:
        conditions.append(Transaction.type == type)
    if project_id is not None:
        conditions.append(Transaction.project_id == project_id)
    if start_date is not None:
        conditions.append(
            Transaction.occurred_at >= datetime.combine(start_date, time.min)
        )
    if end_date is not None:
        conditions.append(
            Transaction.occurred_at
            < datetime.combine(end_date + timedelta(days=1), time.min)
        )
    if keyword:
        like = f"%{keyword}%"
        conditions.append(
            or_(
                Transaction.counter_party.like(like),
                Transaction.product_desc.like(like),
            )
        )

    base = select(Transaction)
    if conditions:
        base = base.where(and_(*conditions))

    total = session.scalar(
        select(func.count()).select_from(base.subquery())
    )
    net_amount = Transaction.amount - Transaction.refunded_amount
    if sort == "amount_asc":
        order_by = [net_amount.asc(), Transaction.id.desc()]
    elif sort == "amount_desc":
        order_by = [net_amount.desc(), Transaction.id.desc()]
    else:
        order_by = [Transaction.occurred_at.desc(), Transaction.id.desc()]
    rows = session.scalars(
        base.order_by(*order_by).limit(limit).offset(offset)
    ).all()

    accounts, categories, projects = _name_maps(session)
    items = [_enrich(t, accounts, categories, projects) for t in rows]
    return TransactionList(
        items=items, total=total or 0, limit=limit, offset=offset
    )


@router.post("/manual", response_model=TransactionOut)
def create_manual_transaction(
    payload: TransactionCreate,
    session: Session = Depends(get_session),
) -> TransactionOut:
    """手动记一笔（收入 / 支出 / 转账）。"""
    if payload.type not in ("expense", "income", "transfer"):
        raise HTTPException(status_code=422, detail="type 只支持 expense / income / transfer")

    if payload.type == "transfer":
        if not payload.from_account_id or not payload.to_account_id:
            raise HTTPException(status_code=422, detail="转账需要 from_account_id 和 to_account_id")
        txn = Transaction(
            type="transfer",
            occurred_at=payload.occurred_at,
            amount=payload.amount,
            currency="CNY",
            from_account_id=payload.from_account_id,
            to_account_id=payload.to_account_id,
            project_id=payload.project_id,
            counter_party=payload.counter_party,
            note=payload.note,
            source_channel="manual",
            refunded_amount=0,
            status="normal",
        )
    else:
        if not payload.account_id:
            raise HTTPException(status_code=422, detail="收支需要 account_id")
        txn = Transaction(
            type=payload.type,
            occurred_at=payload.occurred_at,
            amount=payload.amount,
            currency="CNY",
            account_id=payload.account_id,
            category_id=payload.category_id,
            project_id=payload.project_id,
            counter_party=payload.counter_party,
            note=payload.note,
            source_channel="manual",
            refunded_amount=0,
            status="normal",
        )
    session.add(txn)
    session.commit()
    session.refresh(txn)
    accounts, categories, projects = _name_maps(session)
    return _enrich(txn, accounts, categories, projects)


@router.post("/ai-categorize", response_model=AiCategorizeResult)
def ai_categorize(
    session: Session = Depends(get_session),
) -> AiCategorizeResult:
    """对所有"未分类"交易触发 AI 批量归类。"""
    result = ai_categorize_pending(session)
    session.commit()
    return AiCategorizeResult(**result)


@router.get("/{transaction_id}", response_model=TransactionOut)
def get_transaction(
    transaction_id: int, session: Session = Depends(get_session)
) -> TransactionOut:
    """单笔交易。"""
    txn = session.get(Transaction, transaction_id)
    if txn is None:
        raise HTTPException(status_code=404, detail="交易不存在")
    accounts, categories, projects = _name_maps(session)
    return _enrich(txn, accounts, categories, projects)


@router.put("/{transaction_id}", response_model=TransactionOut)
def update_transaction(
    transaction_id: int,
    payload: TransactionUpdate,
    session: Session = Depends(get_session),
) -> TransactionOut:
    """编辑交易。改类目就改这一笔，不自动写入任何规则——批量归类靠关键词规则。"""
    txn = session.get(Transaction, transaction_id)
    if txn is None:
        raise HTTPException(status_code=404, detail="交易不存在")

    data = payload.model_dump(exclude_unset=True)
    for key, value in data.items():
        setattr(txn, key, value)

    session.commit()
    session.refresh(txn)
    accounts, categories, projects = _name_maps(session)
    return _enrich(txn, accounts, categories, projects)


class BatchCategoryUpdate(BaseModel):
    ids: list[int]
    category_id: int | None = None


@router.post("/batch-category")
def batch_update_category(
    payload: BatchCategoryUpdate,
    session: Session = Depends(get_session),
) -> dict:
    """批量修改类目。"""
    rows = session.scalars(
        select(Transaction).where(Transaction.id.in_(payload.ids))
    ).all()
    for txn in rows:
        txn.category_id = payload.category_id
    session.commit()
    return {"updated": len(rows)}


