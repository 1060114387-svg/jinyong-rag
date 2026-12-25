"""便捷启动脚本：python run.py

监听地址与端口可用环境变量 APP_HOST / APP_PORT 覆盖（默认 127.0.0.1:8010，
避开常用的 8000）；APP_RELOAD=0 可关闭热重载。
"""
from __future__ import annotations

import os

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=os.getenv("APP_HOST", "127.0.0.1"),
        port=int(os.getenv("APP_PORT", "8010")),
        reload=os.getenv("APP_RELOAD", "1") != "0",
    )
