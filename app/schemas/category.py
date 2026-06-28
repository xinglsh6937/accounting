"""类目相关 schema。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class CategoryOut(BaseModel):
    """类目输出。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    parent_id: int | None = None
    applies_to: str
    is_system: bool
    sort_order: int


class CategoryCreate(BaseModel):
    """创建类目。"""

    name: str
    parent_id: int | None = None
    applies_to: str = "expense"   # 'expense' | 'income' | 'both'
    sort_order: int = 0


class CategoryUpdate(BaseModel):
    """更新类目（全部可选）。"""

    name: str | None = None
    applies_to: str | None = None
    sort_order: int | None = None
