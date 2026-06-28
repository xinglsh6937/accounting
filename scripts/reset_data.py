"""清空业务数据，重置为可测试状态。

默认行为（安全模式）：
  - 删除所有非随手记的交易流水（保留 source_channel='suishouji' 的历史数据）
  - 删除所有导入批次和原始导入记录
  - 保留账户、类目、项目、渠道映射

加 --all 参数时：
  - 同上，但同时删除随手记历史流水
  - 账户/类目/项目/渠道映射仍保留（需要彻底重建请用 reset_all.py）

用法：
    uv run python scripts/reset_data.py          # 安全模式，保留随手记历史
    uv run python scripts/reset_data.py --all    # 清空全部流水
    uv run python scripts/reset_data.py --yes    # 跳过确认
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.core.db import SessionLocal  # noqa: E402


def reset(yes: bool = False, all_data: bool = False) -> None:
    if all_data:
        warn = (
            "⚠️  即将清空【全部】交易流水（含随手记历史数据）和导入记录。\n"
            "账户、类目、项目、渠道映射会保留。\n"
        )
    else:
        warn = (
            "⚠️  即将清空非随手记的交易流水和导入记录。\n"
            "随手记历史数据（4150 笔）、账户、类目、项目会保留。\n"
        )

    if not yes:
        answer = input(warn + "确认？[y/N] ").strip().lower()
        if answer != "y":
            print("已取消。")
            return

    with SessionLocal() as session:
        session.execute(text("PRAGMA foreign_keys = OFF"))

        # 清空导入记录（与流水无关，总是全部清）
        for table in ("raw_imports", "import_batches"):
            r = session.execute(text(f"DELETE FROM {table}"))
            print(f"  清空 {table}：{r.rowcount} 行")

        # 清空流水
        if all_data:
            r = session.execute(text("DELETE FROM transactions"))
            print(f"  清空 transactions（全部）：{r.rowcount} 行")
        else:
            r = session.execute(
                text("DELETE FROM transactions WHERE source_channel != 'suishouji'")
            )
            print(f"  清空 transactions（保留随手记）：{r.rowcount} 行删除")
            kept = session.execute(
                text("SELECT COUNT(*) FROM transactions WHERE source_channel = 'suishouji'")
            ).scalar()
            print(f"  随手记历史流水保留：{kept} 笔")

        session.execute(text("PRAGMA foreign_keys = ON"))
        session.commit()

    print("✅ 完成。")


def main() -> None:
    parser = argparse.ArgumentParser(description="清空业务数据（默认保留随手记历史）")
    parser.add_argument("--yes", "-y", action="store_true", help="跳过确认提示")
    parser.add_argument("--all", dest="all_data", action="store_true",
                        help="同时清空随手记历史流水（慎用）")
    args = parser.parse_args()
    reset(yes=args.yes, all_data=args.all_data)


if __name__ == "__main__":
    main()
