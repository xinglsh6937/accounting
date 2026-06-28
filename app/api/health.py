"""健康检查端点。"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["system"])


@router.get("/health")
def health() -> dict[str, str]:
    """存活检查。"""
    return {"status": "ok"}
