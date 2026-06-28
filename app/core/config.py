"""应用配置。从环境变量 / .env 读取。"""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# 项目根目录：app/core/config.py -> 上溯两级
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"


class Settings(BaseSettings):
    """全局设置。"""

    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # SQLite 数据库文件
    database_url: str = f"sqlite:///{DATA_DIR / 'ledger.db'}"

    # 服务端口
    port: int = 9000

    # AI 归类用的 Anthropic API Key（M1 起需要）
    anthropic_api_key: str | None = None
    # AI 归类用的模型，可按需覆盖
    anthropic_model: str = "claude-haiku-4-5"


settings = Settings()
