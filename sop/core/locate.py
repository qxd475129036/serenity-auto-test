"""``sop locate``：点选页面元素，输出可直接粘贴进 YAML 的 Target。

复用录制器的元素描述与候选策略挑选逻辑，只取一次点击结果，
适合手工写流程时快速拿到稳定定位。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from .config import EnvConfig
from .console import Console
from .errors import FlowError
from .locator import Target
from .recorder import Descriptor, build_init_script, choose_target


@dataclass
class LocateOptions:
    url: str
    browser: str = "chromium"
    storage_state: str | None = None
    headless: bool = False
    timeout: float = 120.0


def locate(
    options: LocateOptions,
    project_root: Path,
    env: EnvConfig,
    console: Console | None = None,
    *,
    playwright: Any = None,
) -> Target:
    if playwright is not None:
        return _locate(playwright, options, project_root, env, console)
    with sync_playwright() as session:
        return _locate(session, options, project_root, env, console)


def _locate(
    playwright: Any,
    options: LocateOptions,
    project_root: Path,
    env: EnvConfig,
    console: Console | None = None,
) -> Target:
    console = console or Console()
    payloads: list[dict[str, Any]] = []

    def on_event(_source: dict[str, Any], payload: Any) -> None:
        if isinstance(payload, dict) and payload.get("type") == "click":
            payloads.append(payload)

    playwright.selectors.set_test_id_attribute(env.browser.test_id_attribute)
    browser_type = getattr(playwright, options.browser, None)
    if browser_type is None:
        raise FlowError(f"不支持的浏览器: {options.browser}")
    browser = browser_type.launch(
        headless=options.headless, slow_mo=env.browser.slow_mo
    )
    kwargs: dict[str, Any] = {
        "viewport": env.browser.viewport_dict(),
        "locale": env.browser.locale,
    }
    state_value = options.storage_state or env.storage_state
    if state_value:
        state_path = Path(state_value)
        if not state_path.is_absolute():
            state_path = project_root / state_path
        if state_path.exists():
            kwargs["storage_state"] = str(state_path)

    context = browser.new_context(**kwargs)
    page = context.new_page()
    page.expose_binding("__sop_emit", on_event)
    page.add_init_script(
        build_init_script(env.browser.test_id_attribute, overlay=False)
    )

    console.header(f"sop locate · {options.url} · {options.browser}")
    console.line("在浏览器里点击目标元素，sop 会输出可粘贴进 YAML 的 Target。")
    page.goto(options.url, wait_until="domcontentloaded", timeout=60_000)

    deadline = time.monotonic() + options.timeout
    try:
        while not payloads:
            page.wait_for_timeout(150)
            if page.is_closed():
                break
            if time.monotonic() >= deadline:
                raise FlowError(f"等待点选元素超时（{options.timeout:.0f}s）")
    except KeyboardInterrupt:
        raise FlowError("已中断") from None
    finally:
        try:
            context.close()
        except PlaywrightError:
            pass
        try:
            browser.close()
        except PlaywrightError:
            pass

    if not payloads:
        raise FlowError("未捕获到点击元素")
    descriptor = Descriptor.from_payload(payloads[-1].get("target") or {})
    return choose_target(descriptor)


def target_yaml(target: Target) -> str:
    data = {"target": target.model_dump(exclude_none=True, exclude_defaults=True, mode="json")}
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=1000).strip()
