"""步骤上下文与公共字段。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from playwright.sync_api import Page

from ..evidence import Evidence, Shot
from ..redact import Redactor
from ..template import TemplateContext

# 步骤对象里除动作私有参数外的公共字段
STEP_COMMON_FIELDS = {
    "action",
    "name",
    "timeout",
    "retries",
    "retry_on_timeout",
    "optional",
    "key",
    "when",
    "foreach",
    "foreach_as",
}


@dataclass
class StepContext:
    page: Page
    env: dict[str, Any]
    template: TemplateContext
    evidence: Evidence
    project_root: Path
    timeout_ms: int
    step: Any
    redactor: Redactor
    # 多标签动作切换页面时由引擎注入；动作内部通过 use_page 更新当前页面
    page_callback: Callable[[Page], None] | None = None
    logs: list[str] = field(default_factory=list)
    shots: list[Shot] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    strategies: list[str] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)
    detail: str | None = None

    @property
    def variables(self) -> dict[str, Any]:
        return self.template.data["vars"]

    def log(self, message: object) -> None:
        self.logs.append(self.redactor.text(message))

    def warn(self, message: object) -> None:
        text = self.redactor.text(message)
        if text not in self.warnings:
            self.warnings.append(text)

    def record_locator(self, strategy: str, target: Any) -> None:
        describe = getattr(target, "describe", None)
        self.strategies.append(strategy)
        self.targets.append(describe() if callable(describe) else str(target))

    def use_page(self, page: Page) -> None:
        """多标签动作接管/切换当前页面；引擎通过回调同步后续步骤与证据采集。"""
        self.page = page
        if self.page_callback is not None:
            self.page_callback(page)

    def set_var(self, name: str, value: Any) -> None:
        self.template.set_var(name, value)

    def shot(self, label: str, *, full_page: bool = False) -> Shot:
        shot = self.evidence.shot(self.page, label, full_page=full_page)
        self.shots.append(shot)
        self.log(f"截图: {shot.path.name}")
        return shot
