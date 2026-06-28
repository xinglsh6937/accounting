"""完全重置：删除数据库文件，重新初始化，再导入随手记历史数据。

用法：
    uv run python scripts/reset_all.py          # 有确认提示
    uv run python scripts/reset_all.py --yes    # 直接执行
    uv run python scripts/reset_all.py --skip-suishouji  # 只重建结构，不重新导入历史流水
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import PROJECT_ROOT  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="完全重置数据库")
    parser.add_argument("--yes", "-y", action="store_true", help="跳过确认提示")
    parser.add_argument("--skip-suishouji", action="store_true",
                        help="只重建结构和 seed，不重新导入随手记历史流水")
    args = parser.parse_args()

    db_path = PROJECT_ROOT / "data" / "ledger.db"
    suishouji_xlsx = PROJECT_ROOT / "随手记账单.xlsx"

    if not args.yes:
        reimport_note = (
            f"\n  然后重新导入随手记历史数据（{suishouji_xlsx}）。"
            if not args.skip_suishouji else ""
        )
        answer = input(
            f"⚠️  即将删除 {db_path} 并完全重建。\n"
            f"  重建 seed：类目、账户、项目、渠道映射。"
            f"{reimport_note}\n"
            "确认？[y/N] "
        ).strip().lower()
        if answer != "y":
            print("已取消。")
            return

    # Step 1: 删除旧库
    if db_path.exists():
        db_path.unlink()
        print(f"已删除 {db_path}")

    # Step 2: 重新 init（迁移 + seed）
    print("\n[1/2] 初始化数据库（迁移 + seed）…")
    r = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts" / "init_db.py")],
        cwd=str(PROJECT_ROOT),
    )
    if r.returncode != 0:
        print("init_db.py 失败，终止。")
        sys.exit(r.returncode)

    # Step 3: 重新导入随手记历史
    if not args.skip_suishouji:
        if not suishouji_xlsx.exists():
            print(f"\n[2/2] 跳过：随手记账单不存在 {suishouji_xlsx}")
        else:
            print(f"\n[2/2] 重新导入随手记历史数据（{suishouji_xlsx}）…")
            r = subprocess.run(
                [sys.executable,
                 str(PROJECT_ROOT / "scripts" / "import_suishouji.py"),
                 "--xlsx", str(suishouji_xlsx)],
                cwd=str(PROJECT_ROOT),
            )
            if r.returncode != 0:
                print("import_suishouji.py 失败。")
                sys.exit(r.returncode)
    else:
        print("\n[2/2] 已跳过随手记导入（--skip-suishouji）。")

    print("\n✅ 重置完成。")


if __name__ == "__main__":
    main()
