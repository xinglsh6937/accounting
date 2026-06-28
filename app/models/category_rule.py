"""关键词归类规则表。

用户定义「子串 → 类目」规则。导入时按 priority DESC 顺序查，
匹配 counter_party、product_desc 或两者，命中即用。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class CategoryRule(Base):
    """关键词归类规则：keyword (子串) → category。"""

    __tablename__ = "category_rules"

    id: Mapped[int] = mapped_column(primary_key=True)
    keyword: Mapped[str] = mapped_column(String, nullable=False)
    # 'counter_party' | 'product_desc' | 'any'
    match_field: Mapped[str] = mapped_column(String, nullable=False, default="any")
    target_category_id: Mapped[int] = mapped_column(
        ForeignKey("categories.id"), nullable=False
    )
    # 数字越大越优先（同关键词长短不一时让人工指定优先级）
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    note: Mapped[str | None] = mapped_column(String)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "match_field IN ('counter_party','product_desc','any')",
            name="match_field_valid",
        ),
        Index("idx_category_rules_priority", "priority"),
    )
