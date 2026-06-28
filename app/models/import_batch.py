"""导入批次表。详见 docs/data-model.md §2.6。"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ImportBatch(Base):
    """一次文件导入的记录，支持整批回滚。"""

    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_channel: Mapped[str] = mapped_column(String, nullable=False)
    source_file_name: Mapped[str] = mapped_column(String, nullable=False)
    # 信用卡 PDF 时表示导给哪张卡
    source_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("accounts.id")
    )

    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.now()
    )

    raw_rows_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    deduplicated_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    filtered_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    refund_merged_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    unmatched_refund_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )

    # 'committed' | 'reverted'
    status: Mapped[str] = mapped_column(
        String, nullable=False, default="committed"
    )
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(String)

    __table_args__ = (
        CheckConstraint(
            "status IN ('committed','reverted')", name="status_valid"
        ),
        Index("idx_batch_imported_at", "imported_at"),
        Index("idx_batch_channel", "source_channel"),
    )
