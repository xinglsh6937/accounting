"""项目 API。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import get_session
from app.models import Project, Transaction
from app.schemas.project import ProjectCreate, ProjectOut, ProjectUpdate

router = APIRouter(prefix="/api/projects", tags=["projects"])


@router.get("", response_model=list[ProjectOut])
def list_projects(session: Session = Depends(get_session)) -> list[Project]:
    return list(
        session.scalars(select(Project).order_by(Project.created_at.desc())).all()
    )


@router.post("", response_model=ProjectOut)
def create_project(
    payload: ProjectCreate, session: Session = Depends(get_session)
) -> Project:
    proj = Project(
        name=payload.name,
        start_date=payload.start_date,
        end_date=payload.end_date,
        note=payload.note,
        status="active",
    )
    session.add(proj)
    session.commit()
    session.refresh(proj)
    return proj


@router.put("/{proj_id}", response_model=ProjectOut)
def update_project(
    proj_id: int, payload: ProjectUpdate, session: Session = Depends(get_session)
) -> Project:
    proj = session.get(Project, proj_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(proj, k, v)
    session.commit()
    session.refresh(proj)
    return proj


@router.delete("/{proj_id}", status_code=204)
def delete_project(proj_id: int, session: Session = Depends(get_session)) -> None:
    proj = session.get(Project, proj_id)
    if proj is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    count = session.scalar(
        select(func.count()).where(Transaction.project_id == proj_id)
    )
    if count:
        raise HTTPException(
            status_code=400,
            detail=f"项目下有 {count} 笔交易，请先取消关联后再删除",
        )
    session.delete(proj)
    session.commit()
