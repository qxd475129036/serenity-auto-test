"""环境配置加载。

configs/env.<name>.yaml 中可用 `${ENV_VAR}` 或 `${ENV_VAR:-默认值}` 引用进程环境变量。

解析是**按需**的：加载配置不会读取任何环境变量，模板真正访问
``{{env.xxx}}`` 时才解析该变量。因此不使用密码的流程不需要设置密码。

敏感值来源：
- 变量名命中 PASS / SECRET / TOKEN / KEY / CREDENTIAL 的（环境变量名或 vars 键名）；
- 配置里显式列出的 ``secrets: [session, cookie]``（写 vars 的键名）。
这些值会在日志、报告、DOM 快照中统一替换成 ***。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Callable

import yaml
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, ValidationError

from .errors import ConfigError
from .redact import Redactor

_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_SENSITIVE_NAME = re.compile(r"(PASS|SECRET|TOKEN|KEY|CREDENTIAL)", re.IGNORECASE)


class BrowserConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    viewport: list[int] = Field(default_factory=lambda: [1440, 900])
    locale: str = "en-US"
    slow_mo: int = 0
    test_id_attribute: str = "data-testid"

    def viewport_dict(self) -> dict[str, int]:
        return {"width": int(self.viewport[0]), "height": int(self.viewport[1])}


class _LazyEnvDict(dict):
    """按 key 惰性解析的 env 映射，保持 dict 类型以兼容模板查找。"""

    def __init__(self, raw: dict[str, Any], resolver: Callable[[Any], Any]) -> None:
        super().__init__(raw)
        self._resolver = resolver
        self._cache: dict[str, Any] = {}

    def __getitem__(self, key: str) -> Any:
        if key not in self._cache:
            if not dict.__contains__(self, key):
                raise KeyError(key)
            self._cache[key] = self._resolver(key)
        return self._cache[key]

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default

    def values(self):  # type: ignore[no-untyped-def]
        return [self[key] for key in self.keys()]

    def items(self):  # type: ignore[no-untyped-def]
        return [(key, self[key]) for key in self.keys()]


class EnvConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = "default"
    base_url: str | None = None
    vars: dict[str, Any] = Field(default_factory=dict)
    browser: BrowserConfig = Field(default_factory=BrowserConfig)
    storage_state: str | None = None
    save_storage_state: str | None = None
    # 显式声明哪些 vars 键是敏感值（变量名不规范时用，如 session / cookie）
    secrets: list[str] = Field(default_factory=list, exclude=True)

    _source: Path = PrivateAttr(default=Path("configs/env.yaml"))
    _secret_values: list[str] = PrivateAttr(default_factory=list)
    _redactor: Redactor | None = PrivateAttr(default=None)
    _base_cache: str | None = PrivateAttr(default=None)
    _base_ready: bool = PrivateAttr(default=False)

    # ---- 惰性解析 ----
    def _resolve_text(self, text: str) -> str:
        def repl(match: re.Match[str]) -> str:
            var_name = match.group(1)
            default = match.group(2)
            if var_name not in os.environ:
                if default is not None:
                    return default
                raise ConfigError(
                    f"{self._source} 引用了未设置的环境变量 ${{{var_name}}}。"
                    f"请先 export {var_name}=... 再执行，或写成 ${{{var_name}:-默认值}}。"
                )
            resolved = os.environ[var_name]
            if _SENSITIVE_NAME.search(var_name):
                self._remember_secret(resolved)
            return resolved

        return _ENV_REF.sub(repl, text)

    def _resolve_value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self._resolve_text(value) if "${" in value else value
        if isinstance(value, dict):
            return {k: self._resolve_value(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._resolve_value(v) for v in value]
        return value

    def _remember_secret(self, value: str) -> None:
        if value and len(value) >= 2 and value not in self._secret_values:
            self._secret_values.append(value)
            if self._redactor is not None:
                self._redactor.add(value)

    def _collect_known_secrets(self) -> None:
        names = set(self.secrets) | {
            key for key in self.vars if _SENSITIVE_NAME.search(key)
        }
        for name in names:
            if name not in self.vars:
                if name in os.environ:
                    self._remember_secret(os.environ[name])
                continue
            try:
                value = self._resolve_value(self.vars[name])
            except ConfigError:
                # 敏感变量未设置且本流程没用到时，不应阻塞执行
                continue
            for item in _strings(value):
                self._remember_secret(item)

    def _resolved_base_url(self) -> str | None:
        if not self._base_ready:
            self._base_cache = (
                self._resolve_text(self.base_url) if self.base_url else None
            )
            self._base_ready = True
        return self._base_cache

    # ---- 对外接口 ----
    def resolved_vars(self) -> dict[str, Any]:
        """解析全部 vars（录制器 / 测试用）。缺失环境变量会抛 ConfigError。"""
        return {key: self._resolve_value(value) for key, value in self.vars.items()}

    def redactor(self) -> Redactor:
        if self._redactor is None:
            self._collect_known_secrets()
            self._redactor = Redactor(self._secret_values)
        return self._redactor

    def _resolve_env_key(self, key: str) -> Any:
        if key == "name":
            return self.name
        if key == "base_url":
            return self._resolved_base_url()
        if key in self.vars:
            return self._resolve_value(self.vars[key])
        raise KeyError(key)

    def template_values(self) -> dict[str, Any]:
        raw: dict[str, Any] = {"name": self.name, "base_url": self.base_url}
        raw.update(self.vars)
        return _LazyEnvDict(raw, self._resolve_env_key)


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [item for child in value.values() for item in _strings(child)]
    if isinstance(value, list):
        return [item for child in value for item in _strings(child)]
    return []


def load_env_config(path: Path, *, env_name: str | None = None) -> EnvConfig:
    """只做结构校验；``${VAR}`` 留到真正使用变量时再解析。"""
    if not path.exists():
        raise ConfigError(f"环境配置文件不存在: {path}")

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} 不是合法 YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} 顶层必须是映射（key: value）")

    raw.setdefault("name", env_name or path.stem.removeprefix("env."))
    try:
        config = EnvConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"{path} 配置校验失败:\n{exc}") from exc

    config._source = path
    return config
