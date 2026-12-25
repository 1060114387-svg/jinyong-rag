"""pytest 测试环境：每次运行独享临时数据库和存储目录。

conftest 会在收集测试之前执行，因此这里先把 app.core.config 的配置路径
指向一份测试专用配置，再让后续 import 的应用模块读取到隔离后的配置。
只读入配置作为模板，测试的配置更新、数据库和向量写入均在临时目录。
"""

from __future__ import annotations

import os
import secrets
import tempfile
from pathlib import Path

import yaml

_runtime = tempfile.TemporaryDirectory(prefix="jinyong-test-")
_RUNTIME_DIR = Path(_runtime.name)

for _sub in ("uploads", "versions", "chroma", "models"):
    (_RUNTIME_DIR / _sub).mkdir(parents=True, exist_ok=True)

from app.core import config as app_config

_raw = yaml.safe_load(app_config.DEFAULTS_PATH.read_text(encoding="utf-8"))
_database_url = f"sqlite:///{(_RUNTIME_DIR / 'test.db').as_posix()}"
_raw.setdefault("database", {})["url"] = _database_url
_storage = _raw.setdefault("storage", {})
_storage["upload_dir"] = str(_RUNTIME_DIR / "uploads")
_storage["version_dir"] = str(_RUNTIME_DIR / "versions")
_storage["chroma_dir"] = str(_RUNTIME_DIR / "chroma")
_raw.setdefault("embedding", {})["cache_dir"] = str(_RUNTIME_DIR / "models")
_raw.setdefault("llm", {})["enabled"] = False

_test_config = _RUNTIME_DIR / "config.test.yaml"
_test_config.write_text(yaml.safe_dump(_raw, allow_unicode=True, sort_keys=False), encoding="utf-8")

# env override 优先级高于 yaml，显式指向测试配置，防止开发机上的真实环境变量把测试带到真实库。
os.environ["DATABASE_URL"] = _database_url
os.environ["INITIAL_ADMIN_PASSWORD"] = secrets.token_urlsafe(24)
os.environ["APP_SECRET_KEY"] = secrets.token_hex(32)
os.environ["LLM_ENABLED"] = "false"
os.environ["LLM_API_KEY"] = ""
app_config.CONFIG_PATH = _test_config
app_config.reload_settings()


def pytest_sessionfinish(session, exitstatus):
    # Windows 必须先释放 SQLite 和本地向量库的文件句柄，再清理本次临时目录。
    from app.core.database import engine
    from app.rag import chroma_client

    engine.dispose()
    if chroma_client._client is not None:
        chroma_client._client.close()
    _runtime.cleanup()
