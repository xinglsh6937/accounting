"""项目相关 schema。"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    start_date: date | None = None
    end_date: date | None = None
    status: str
    note: str | None = None


class ProjectCreate(BaseModel):
    name: str
    start_date: date | None = None
    end_date: date | None = None
    note: str | None = None


class ProjectUpdate(BaseModel):
    name: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    status: str | None = None
    note: str | None = None
