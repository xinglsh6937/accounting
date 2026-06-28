"""初始化数据库：应用 Alembic 迁移 + seed 系统数据。

幂等：可重复运行。

用法：
    uv run python scripts/init_db.py
"""

from __future__ import annotations

import sys
from pathlib import Path

# 让脚本直接运行时能 import app.*
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

from app.core.config import PROJECT_ROOT  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.core.seed import seed_all  # noqa: E402


def run_migrations() -> None:
    """升级数据库到最新迁移。"""
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "alembic"))
    command.upgrade(cfg, "head")


def main() -> None:
    print("[1/2] 应用数据库迁移 ...")
    run_migrations()

    print("[2/2] 写入 seed 数据 ...")
    with SessionLocal() as session:
        result = seed_all(session)
        session.commit()

    print(
        f"完成：新增类目 {result['categories']} 条，"
        f"账户 {result['accounts']} 个，"
        f"项目 {result['projects']} 个，"
        f"关键词规则 {result['rules']} 条。"
    )
    db_path = Path(PROJECT_ROOT / "data" / "ledger.db")
    print(f"数据库：{db_path}")


if __name__ == "__main__":
    main()
