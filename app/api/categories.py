"""类目 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_session
from app.models import Category
from app.schemas.category import CategoryCreate, CategoryOut, CategoryUpdate

router = APIRouter(prefix="/api/categories", tags=["categories"])


@router.get("", response_model=list[CategoryOut])
def list_categories(
    session: Session = Depends(get_session),
) -> list[Category]:
    """类目列表（扁平，前端按 parent_id 组装成两级树）。"""
    return list(
        session.scalars(
            select(Category).order_by(
                Category.sort_order, Category.id
            )
        ).all()
    )


@router.post("", response_model=CategoryOut)
def create_category(
    payload: CategoryCreate, session: Session = Depends(get_session)
) -> Category:
    """新建类目。一级类目 parent_id=null，二级传父类目 id。"""
    if payload.parent_id is not None:
        parent = session.get(Category, payload.parent_id)
        if parent is None:
            raise HTTPException(status_code=404, detail="父类目不存在")
        if parent.parent_id is not None:
            raise HTTPException(status_code=400, detail="不支持三级类目")
    cat = Category(
        name=payload.name,
        parent_id=payload.parent_id,
        applies_to=payload.applies_to,
        sort_order=payload.sort_order,
        is_system=False,
    )
    session.add(cat)
    session.commit()
    session.refresh(cat)
    return cat


@router.put("/{cat_id}", response_model=CategoryOut)
def update_category(
    cat_id: int,
    payload: CategoryUpdate,
    session: Session = Depends(get_session),
) -> Category:
    """更新类目名称 / applies_to / sort_order。"""
    cat = session.get(Category, cat_id)
    if cat is None:
        raise HTTPException(status_code=404, detail="类目不存在")
    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(cat, k, v)
    session.commit()
    session.refresh(cat)
    return cat


@router.delete("/{cat_id}", status_code=204)
def delete_category(
    cat_id: int, session: Session = Depends(get_session)
) -> None:
    """删除类目（系统内置类目不可删除）。"""
    cat = session.get(Category, cat_id)
    if cat is None:
        raise HTTPException(status_code=404, detail="类目不存在")
    if cat.is_system:
        raise HTTPException(status_code=400, detail="系统类目不可删除")
    session.delete(cat)
    session.commit()
