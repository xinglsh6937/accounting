"""类目表（两级）。详见 docs/data-model.md §2.2。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Category(Base):
    """收支类目。一级 parent_id 为 NULL，二级指向一级。"""

    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("categories.id", ondelete="CASCADE")
    )
    # 'expense' | 'income' | 'both'
    applies_to: Mapped[str] = mapped_column(String, nullable=False)
    # 系统内置类目（未分类等），不可删除
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    note: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "applies_to IN ('expense','income','both')", name="applies_to_valid"
        ),
        UniqueConstraint("parent_id", "name", name="parent_name"),
    )
