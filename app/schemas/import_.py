"""导入相关 schema。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class ImportResultOut(BaseModel):
    """一次导入的结果摘要。"""

    batch_id: int
    channel: str
    source_file_name: str
    period_start: str | None = None
    period_end: str | None = None
    raw_rows: int
    created: int
    deduplicated: int
    filtered: int
    refund_merged: int
    unmatched_refund: int
    created_accounts: list[str]


class ImportBatchOut(BaseModel):
    """导入批次。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    source_channel: str
    source_file_name: str
    period_start: str | None = None
    period_end: str | None = None
    imported_at: datetime
    raw_rows_count: int
    created_count: int
    deduplicated_count: int
    filtered_count: int
    refund_merged_count: int
    unmatched_refund_count: int
    status: str


class AiCategorizeResult(BaseModel):
    """AI 批量归类结果。"""

    available: bool
    processed: int
    updated: int
    message: str | None = None


class PreviewRowOut(BaseModel):
    """预览页一行。"""

    row_index: int
    action: str
    reason: str | None = None
    change_kind: str | None = None
    linked_transaction_id: int | None = None
    tx_type: str | None = None
    occurred_at: str
    amount: str
    counter_party: str | None = None
    product_desc: str | None = None
    account_id: int | None = None
    account_name: str | None = None
    from_account_id: int | None = None
    from_account_name: str | None = None
    to_account_id: int | None = None
    to_account_name: str | None = None
    category_id: int | None = None
    category_name: str | None = None
    note: str | None = None
    discounts: str | None = None


class PreviewResultOut(BaseModel):
    """preview 接口返回值。"""

    session_id: str
    channel: str
    source_file_name: str
    period_start: str | None = None
    period_end: str | None = None
    raw_rows: int
    will_create: int
    will_deduplicate: int
    will_filter: int
    will_refund_merge: int
    will_unmatched_refund: int
    will_change: int = 0
    new_accounts: list[str]
    rows: list[PreviewRowOut]


class ConfirmRequest(BaseModel):
    """confirm 接口请求体。"""

    session_id: str
    overrides: list[dict] = []  # [{"row_index": int, "category_id"?: int, "account_id"?: int}]
