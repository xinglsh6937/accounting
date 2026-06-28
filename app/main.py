"""FastAPI 应用入口。"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.accounts import router as accounts_router
from app.api.categories import router as categories_router
from app.api.category_rules import router as category_rules_router
from app.api.health import router as health_router
from app.api.imports import router as imports_router
from app.api.projects import router as projects_router
from app.api.stats import router as stats_router
from app.api.transactions import router as transactions_router

app = FastAPI(title="个人记账系统", version="0.1.0")

_FRONTEND_DIST = Path(__file__).resolve().parents[1] / "frontend" / "dist"

# 开发期前端用 Vite dev server（不同端口），放开 CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(accounts_router)
app.include_router(categories_router)
app.include_router(projects_router)
app.include_router(transactions_router)
app.include_router(imports_router)
app.include_router(stats_router)
app.include_router(category_rules_router)

# 前端静态资源：必须在所有 API 路由之后挂载（/ 是 catch-all）
if _FRONTEND_DIST.exists():
    app.mount(
        "/",
        StaticFiles(directory=_FRONTEND_DIST, html=True),
        name="frontend",
    )
