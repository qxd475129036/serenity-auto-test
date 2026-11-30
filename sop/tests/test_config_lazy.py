from __future__ import annotations

from pathlib import Path

import pytest

from core.config import load_env_config
from core.errors import ConfigError


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "env.test.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_unused_missing_env_does_not_break_loading(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("SOP_MISSING_PASSWORD", raising=False)
    path = _write(
        tmp_path,
        """
name: test
base_url: https://example.com
vars:
  username: admin
  password: ${SOP_MISSING_PASSWORD}
""",
    )
    config = load_env_config(path)
    values = config.template_values()
    assert values["username"] == "admin"
    # 未使用密码时，连脱敏器都不应报错
    assert config.redactor().text("nothing") == "nothing"
    with pytest.raises(ConfigError, match="SOP_MISSING_PASSWORD"):
        values["password"]


def test_default_value_syntax(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("SOP_OPTIONAL", raising=False)
    path = _write(
        tmp_path,
        """
name: test
vars:
  optional: ${SOP_OPTIONAL:-fallback}
""",
    )
    values = load_env_config(path).template_values()
    assert values["optional"] == "fallback"


def test_explicit_secret_marker(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """
name: test
secrets: [session]
vars:
  session: abc123
  username: admin
""",
    )
    config = load_env_config(path)
    assert config.template_values()["session"] == "abc123"
    assert config.redactor().text("cookie=abc123") == "cookie=***"


def test_auto_secret_is_registered_when_resolved_late(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("SOP_DB_PASSWORD", "s3cret-value")
    path = _write(
        tmp_path,
        """
name: test
vars:
  auth: ${SOP_DB_PASSWORD}
""",
    )
    config = load_env_config(path)
    redactor = config.redactor()
    assert redactor.text("x s3cret-value") == "x s3cret-value"
    # 真正解析后才登记为敏感值
    assert config.template_values()["auth"] == "s3cret-value"
    assert redactor.text("x s3cret-value") == "x ***"
