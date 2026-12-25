"""首次部署时拒绝空密码，运行配置与密钥隔离。"""
import secrets

import pytest
import yaml

from app.core import config
from app.main import _initial_admin_password


@pytest.mark.parametrize("value", [None, "short", " " * 20, "汉" * 25])
def test_require_bootstrap_password(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("INITIAL_ADMIN_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", value)
    with pytest.raises(RuntimeError, match="INITIAL_ADMIN_PASSWORD"):
        _initial_admin_password()


def test_public_defaults_are_offline_and_do_not_persist_secrets(tmp_path, monkeypatch):
    original = config.DEFAULTS_PATH.read_bytes()
    settings = yaml.safe_load(original)
    assert not settings["llm"]["enabled"]
    assert not settings["llm"].get("api_key")
    assert not settings["app"].get("secret_key")
    path = tmp_path / "storage" / "config.yaml"
    values = {name: secrets.token_hex(24) for name in ("LLM_API_KEY", "APP_SECRET_KEY", "INITIAL_ADMIN_PASSWORD")}
    try:
        with monkeypatch.context() as context:
            context.setattr(config, "CONFIG_PATH", path)
            for name, value in values.items():
                context.setenv(name, value)
            assert _initial_admin_password() == values["INITIAL_ADMIN_PASSWORD"]
            cfg = config.update_config({"retrieval": {"default_top_k": 8}})
            assert cfg.get("llm.api_key") == values["LLM_API_KEY"]
            assert cfg.get("app.secret_key") == values["APP_SECRET_KEY"]
            assert cfg.get("retrieval.default_top_k") == 8
            saved = path.read_text(encoding="utf-8")
            assert all(value not in saved for value in values.values())
            assert config.DEFAULTS_PATH.read_bytes() == original
    finally:
        config.reload_settings()
