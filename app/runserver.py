"""开发服务器启动入口：python -m app.runserver。"""

from __future__ import annotations

import uvicorn

from app.core.config import settings


def main() -> None:
    """启动 uvicorn 开发服务器。"""
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=settings.port,
        reload=True,
    )


if __name__ == "__main__":
    main()
