"""导入 API。"""

from __future__ import annotations

import tempfile
from dataclasses import asdict
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_session
from app.models import ImportBatch
from app.parsers.base import ParseError
from app.schemas.import_ import (
    ConfirmRequest,
    ImportBatchOut,
    ImportResultOut,
    PreviewResultOut,
)
from app.services.import_service import (
    confirm_import,
    import_file,
    preview_file,
    revert_batch,
)

router = APIRouter(prefix="/api/imports", tags=["imports"])


def _parse_date_param(value: str | None) -> date | None:
    if not value or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail=f"日期格式应为 YYYY-MM-DD：{value!r}"
        ) from exc


@router.post("/preview", response_model=PreviewResultOut)
async def upload_preview(
    file: UploadFile = File(...),
    date_from: str | None = Form(None),
    date_to: str | None = Form(None),
    session: Session = Depends(get_session),
) -> PreviewResultOut:
    """上传账单文件，返回预览数据（不写库）。

    可选 date_from / date_to（YYYY-MM-DD）：只导入该日期闭区间内的交易，
    超出的记为 filtered(date_out_of_range)。用于按截止日分段导入。
    """
    original_name = file.filename or "未命名文件"
    content = await file.read()
    df = _parse_date_param(date_from)
    dt = _parse_date_param(date_to)
    try:
        result = preview_file(session, content, original_name, date_from=df, date_to=dt)
    except ParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # dataclass → dict → Pydantic
    rows_out = [asdict(r) for r in result.rows]
    return PreviewResultOut(
        session_id=result.session_id,
        channel=result.channel,
        source_file_name=result.source_file_name,
        period_start=result.period_start,
        period_end=result.period_end,
        raw_rows=result.raw_rows,
        will_create=result.will_create,
        will_deduplicate=result.will_deduplicate,
        will_filter=result.will_filter,
        will_refund_merge=result.will_refund_merge,
        will_unmatched_refund=result.will_unmatched_refund,
        will_change=result.will_change,
        new_accounts=result.new_accounts,
        rows=rows_out,
    )


@router.post("/confirm", response_model=ImportResultOut)
def confirm_import_route(
    payload: ConfirmRequest,
    session: Session = Depends(get_session),
) -> ImportResultOut:
    """用预览 session_id 正式提交导入，并应用用户的类目/账户修改。"""
    try:
        result = confirm_import(session, payload.session_id, payload.overrides)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ImportResultOut(**asdict(result))


@router.post("", response_model=ImportResultOut)
async def upload_import(
    file: UploadFile = File(...),
    session: Session = Depends(get_session),
) -> ImportResultOut:
    """直接导入（跳过预览，兼容旧接口）。"""
    original_name = file.filename or "未命名文件"
    suffix = Path(original_name).suffix or ".dat"
    content = await file.read()

    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)

    try:
        result = import_file(session, tmp_path, original_name)
    except ParseError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        tmp_path.unlink(missing_ok=True)

    return ImportResultOut(**asdict(result))


@router.get("", response_model=list[ImportBatchOut])
def list_batches(
    session: Session = Depends(get_session),
) -> list[ImportBatchOut]:
    """导入批次历史。"""
    batches = session.scalars(
        select(ImportBatch).order_by(ImportBatch.imported_at.desc())
    ).all()
    out: list[ImportBatchOut] = []
    for b in batches:
        item = ImportBatchOut.model_validate(b)
        item.period_start = (
            b.period_start.isoformat() if b.period_start else None
        )
        item.period_end = b.period_end.isoformat() if b.period_end else None
        out.append(item)
    return out


@router.post("/{batch_id}/revert")
def revert_import(
    batch_id: int, session: Session = Depends(get_session)
) -> dict:
    """回滚整批导入。"""
    try:
        return revert_batch(session, batch_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
