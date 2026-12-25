"""全局配置加载。

从默认配置或本机 storage/config.yaml 读取配置，提供统一的 settings 单例。
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

# 项目根目录：backend/
BASE_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULTS_PATH = BASE_DIR / "config" / "defaults.yaml"
CONFIG_PATH = BASE_DIR / "storage" / "config.yaml"

ENV_OVERRIDES = {
    "app.secret_key": "APP_SECRET_KEY",
    "database.url": "DATABASE_URL",
    "llm.enabled": "LLM_ENABLED",
    "llm.base_url": "LLM_BASE_URL",
    "llm.api_key": "LLM_API_KEY",
    "llm.model": "LLM_MODEL",
}


class AppConfig(BaseModel):
    """整个配置树的扁平访问对象。"""

    raw: dict[str, Any]

    # 便捷访问方法：cfg.get("app.name") / cfg.get("embedding.default_model")
    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.raw
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


def _load_yaml() -> dict[str, Any]:
    file = CONFIG_PATH if CONFIG_PATH.is_file() else DEFAULTS_PATH
    with file.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    _apply_env_overrides(data)
    return data


def _apply_env_overrides(data: dict[str, Any]) -> None:
    for dotted, env_name in ENV_OVERRIDES.items():
        value = os.getenv(env_name)
        if value is None:
            continue
        if dotted == "llm.enabled" and value.lower() in {"true", "false"}:
            value = value.lower() == "true"
        _set_dotted(data, dotted, value)


def _set_dotted(data: dict[str, Any], dotted: str, value: Any) -> None:
    cur = data
    parts = dotted.split(".")
    for part in parts[:-1]:
        node = cur.get(part)
        if not isinstance(node, dict):
            node = {}
            cur[part] = node
        cur = node
    cur[parts[-1]] = value


def resolve_storage_path(value: str) -> str:
    """把配置中的相对存储路径解析为相对 backend/ 的绝对路径（与启动目录无关）。"""
    path = Path(str(value))
    if not path.is_absolute():
        path = BASE_DIR / path
    return str(path)


def update_config(updates: dict[str, Any]) -> AppConfig:
    """Persist a shallow config tree update to config.yaml and reload settings."""
    file = CONFIG_PATH if CONFIG_PATH.is_file() else DEFAULTS_PATH
    with file.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    _merge_dict(raw, updates)
    with CONFIG_PATH.open("w", encoding="utf-8") as f:
        yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False)
    return reload_settings()


def _merge_dict(target: dict[str, Any], updates: dict[str, Any]) -> None:
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge_dict(target[key], value)
        else:
            target[key] = value


@lru_cache(maxsize=1)
def get_settings() -> AppConfig:
    """返回全局配置单例。"""
    return AppConfig(raw=_load_yaml())


def reload_settings() -> AppConfig:
    """热加载配置（清除缓存后重新读取）。"""
    get_settings.cache_clear()
    return get_settings()
