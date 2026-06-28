"""关键词归类规则 API + 对历史「未分类」流水重新归类。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.db import get_session
from app.models import Category, CategoryRule, Transaction
from app.services.categorizer import Categorizer

router = APIRouter(prefix="/api/category-rules", tags=["category-rules"])


class RuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    keyword: str
    match_field: str
    target_category_id: int
    target_category_name: str | None = None
    priority: int
    note: str | None = None


class RuleCreate(BaseModel):
    keyword: str
    match_field: str = "any"           # counter_party | product_desc | any
    target_category_id: int
    priority: int = 0
    note: str | None = None


class RuleUpdate(BaseModel):
    keyword: str | None = None
    match_field: str | None = None
    target_category_id: int | None = None
    priority: int | None = None
    note: str | None = None


def _enrich(r: CategoryRule, cat_names: dict[int, str]) -> RuleOut:
    out = RuleOut.model_validate(r)
    out.target_category_name = cat_names.get(r.target_category_id)
    return out


def _cat_names(session: Session) -> dict[int, str]:
    return {c.id: c.name for c in session.scalars(select(Category)).all()}


@router.get("", response_model=list[RuleOut])
def list_rules(session: Session = Depends(get_session)) -> list[RuleOut]:
    rules = session.scalars(
        select(CategoryRule).order_by(
            CategoryRule.priority.desc(), CategoryRule.id
        )
    ).all()
    names = _cat_names(session)
    return [_enrich(r, names) for r in rules]


@router.post("", response_model=RuleOut)
def create_rule(
    payload: RuleCreate, session: Session = Depends(get_session)
) -> RuleOut:
    if payload.match_field not in ("counter_party", "product_desc", "any"):
        raise HTTPException(status_code=422, detail="match_field 必须为 counter_party / product_desc / any")
    if not payload.keyword.strip():
        raise HTTPException(status_code=422, detail="keyword 不能为空")
    r = CategoryRule(
        keyword=payload.keyword.strip(),
        match_field=payload.match_field,
        target_category_id=payload.target_category_id,
        priority=payload.priority,
        note=payload.note,
    )
    session.add(r)
    session.commit()
    session.refresh(r)
    return _enrich(r, _cat_names(session))


@router.put("/{rule_id}", response_model=RuleOut)
def update_rule(
    rule_id: int,
    payload: RuleUpdate,
    session: Session = Depends(get_session),
) -> RuleOut:
    r = session.get(CategoryRule, rule_id)
    if r is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    data = payload.model_dump(exclude_unset=True)
    if "match_field" in data and data["match_field"] not in ("counter_party", "product_desc", "any"):
        raise HTTPException(status_code=422, detail="match_field 非法")
    for k, v in data.items():
        setattr(r, k, v)
    session.commit()
    session.refresh(r)
    return _enrich(r, _cat_names(session))


@router.delete("/{rule_id}", status_code=204)
def delete_rule(rule_id: int, session: Session = Depends(get_session)) -> None:
    r = session.get(CategoryRule, rule_id)
    if r is None:
        raise HTTPException(status_code=404, detail="规则不存在")
    session.delete(r)
    session.commit()


# ─── 按类目分组：多关键词 → 同一类目的便捷管理 ──────────────────────────────


class GroupedRuleItem(BaseModel):
    """组内的单个关键词条目。"""
    id: int | None = None
    keyword: str
    match_field: str = "any"
    priority: int = 0
    note: str | None = None


class RuleGroupOut(BaseModel):
    target_category_id: int
    target_category_name: str | None = None
    keywords: list[GroupedRuleItem]


class RuleGroupReplace(BaseModel):
    """原子替换某类目下的全部规则。"""
    keywords: list[GroupedRuleItem]


@router.get("/grouped", response_model=list[RuleGroupOut])
def list_grouped(session: Session = Depends(get_session)) -> list[RuleGroupOut]:
    """按目标类目分组的规则。同类目下按 priority DESC、keyword 排序。"""
    rules = session.scalars(
        select(CategoryRule).order_by(
            CategoryRule.target_category_id,
            CategoryRule.priority.desc(),
            CategoryRule.keyword,
        )
    ).all()
    names = _cat_names(session)
    by_cat: dict[int, list[GroupedRuleItem]] = {}
    for r in rules:
        by_cat.setdefault(r.target_category_id, []).append(
            GroupedRuleItem(
                id=r.id,
                keyword=r.keyword,
                match_field=r.match_field,
                priority=r.priority,
                note=r.note,
            )
        )
    return [
        RuleGroupOut(
            target_category_id=cid,
            target_category_name=names.get(cid),
            keywords=items,
        )
        for cid, items in by_cat.items()
    ]


@router.put("/by-category/{category_id}", response_model=RuleGroupOut)
def replace_group(
    category_id: int,
    payload: RuleGroupReplace,
    session: Session = Depends(get_session),
) -> RuleGroupOut:
    """原子替换某类目下的全部关键词规则。"""
    cat = session.get(Category, category_id)
    if cat is None:
        raise HTTPException(status_code=404, detail="类目不存在")

    # 校验
    for k in payload.keywords:
        if not k.keyword.strip():
            raise HTTPException(status_code=422, detail="存在空关键词")
        if k.match_field not in ("counter_party", "product_desc", "any"):
            raise HTTPException(status_code=422, detail=f"非法 match_field: {k.match_field}")

    # 删除该类目下的旧规则
    session.execute(
        delete(CategoryRule).where(CategoryRule.target_category_id == category_id)
    )

    # 去重（同一关键词 + match_field 只留一条）
    seen: set[tuple[str, str]] = set()
    items: list[GroupedRuleItem] = []
    for k in payload.keywords:
        kw = k.keyword.strip()
        key = (kw, k.match_field)
        if key in seen:
            continue
        seen.add(key)
        r = CategoryRule(
            keyword=kw,
            match_field=k.match_field,
            target_category_id=category_id,
            priority=k.priority,
            note=k.note,
        )
        session.add(r)
        session.flush()
        items.append(GroupedRuleItem(
            id=r.id, keyword=r.keyword, match_field=r.match_field,
            priority=r.priority, note=r.note,
        ))

    session.commit()
    return RuleGroupOut(
        target_category_id=category_id,
        target_category_name=cat.name,
        keywords=items,
    )


@router.delete("/by-category/{category_id}", status_code=204)
def delete_group(
    category_id: int, session: Session = Depends(get_session)
) -> None:
    """删除某类目下的全部规则。"""
    session.execute(
        delete(CategoryRule).where(CategoryRule.target_category_id == category_id)
    )
    session.commit()


# ─── 对未分类流水重跑规则 ────────────────────────────────────────────────────

class ReapplyResult(BaseModel):
    scanned: int
    updated: int


@router.post("/reapply-unclassified", response_model=ReapplyResult)
def reapply_unclassified(
    session: Session = Depends(get_session),
) -> ReapplyResult:
    """对当前类目为「未分类」或 NULL 的流水重新跑关键词规则。"""
    categorizer = Categorizer(session)

    unclassified_id = categorizer.unclassified_id
    txns = session.scalars(
        select(Transaction).where(
            (Transaction.category_id == unclassified_id)
            | (Transaction.category_id.is_(None)),
            Transaction.type.in_(("expense", "income")),
        )
    ).all()

    updated = 0
    for txn in txns:
        new_id, _ = categorizer.categorize(txn.counter_party, txn.product_desc)
        if new_id != unclassified_id and new_id != txn.category_id:
            txn.category_id = new_id
            updated += 1

    session.commit()
    return ReapplyResult(scanned=len(txns), updated=updated)
