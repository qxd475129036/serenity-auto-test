"""动作模块共用的小工具（下划线开头，不会被注册为动作）。"""

from __future__ import annotations

import time
from time import monotonic
from typing import Any, Callable, TypeVar

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from ..errors import LocatorInvalid, LocatorTimeout, StepFailure, StepTimeout
from ..locator import Resolved, Target, resolve
from .base import StepContext

T = TypeVar("T")

# 前端框架（Vue/React/jQuery）重渲染时典型的瞬态错误：旧节点被卸载，动作还没落到新节点上。
# 这类错误不是配置问题，重新定位后通常就能成功，因此按可重试处理。
_TRANSIENT_RENDER_MARKERS = (
    "element is detached",
    "element was detached",
    "element is not attached",
    "node is detached",
    "execution context was destroyed",
    "cannot find context with specified id",
    "frame was detached",
)


def is_transient_render_error(exc: BaseException) -> bool:
    message = str(exc).lower()
    return any(marker in message for marker in _TRANSIENT_RENDER_MARKERS)


def resolve_or_timeout(
    ctx: StepContext,
    target: Target,
    *,
    state: str = "visible",
    multiple: bool = False,
    timeout_ms: int | None = None,
) -> Resolved:
    try:
        resolved = resolve(
            ctx.page,
            target,
            ctx.timeout_ms if timeout_ms is None else timeout_ms,
            state=state,
            multiple=multiple,
        )
    except LocatorTimeout as exc:
        raise StepTimeout(str(exc)) from exc
    except LocatorInvalid as exc:
        raise StepFailure(str(exc)) from exc
    ctx.record_locator(resolved.strategy, target)
    ctx.log(f"定位命中: {resolved.strategy}（{target.describe()}）")
    return resolved


def perform(
    description: str,
    target: Target,
    ctx: StepContext,
    action: Callable[[Resolved], T],
    *,
    state: str = "visible",
    multiple: bool = False,
    timeout_ms: int | None = None,
) -> T:
    """定位并执行动作；元素被框架重渲染 detached 时重新定位并在预算内重试。

    重试只发生在动作因「节点已卸载 / 执行上下文被销毁」而明确失败时，
    不会用固定 sleep 或等待全局网络空闲来猜测页面状态。

    timeout_ms 覆盖默认的 ctx.timeout_ms，供外层循环把剩余预算传进来。
    """
    budget = ctx.timeout_ms if timeout_ms is None else timeout_ms
    deadline = monotonic() + budget / 1000
    attempts = 0

    while True:
        remaining_ms = max(int((deadline - monotonic()) * 1000), 100)
        resolved = resolve_or_timeout(
            ctx,
            target,
            state=state,
            multiple=multiple,
            timeout_ms=remaining_ms,
        )
        attempts += 1
        try:
            return action(resolved)
        except PlaywrightTimeoutError as exc:
            raise StepTimeout(
                f"{description}超时（{ctx.timeout_ms / 1000:.1f}s）"
            ) from exc
        except PlaywrightError as exc:
            if not is_transient_render_error(exc):
                raise StepFailure(f"{description}失败: {exc}") from exc
            if monotonic() >= deadline:
                raise StepTimeout(
                    f"{description}超时（{ctx.timeout_ms / 1000:.1f}s）："
                    f"元素重渲染后未能恢复（{exc}）"
                ) from exc
            # 让出执行权后用剩余预算重新解析；下一次 resolve 会拿到新节点。
            time.sleep(min(0.05 * attempts, 0.2))
            ctx.log(
                f"{description}遇到元素重渲染，重新定位后重试"
                f"（已尝试 {attempts} 次）"
            )


def playwright_call(description: str, fn: Callable[[], T], ctx: StepContext) -> T:
    try:
        return fn()
    except PlaywrightTimeoutError as exc:
        raise StepTimeout(f"{description}超时（{ctx.timeout_ms / 1000:.1f}s）") from exc
    except PlaywrightError as exc:
        raise StepFailure(f"{description}失败: {exc}") from exc


def absolute_url(url: str, env: dict[str, Any]) -> str:
    if url.startswith("/"):
        base = str(env.get("base_url") or "").rstrip("/")
        return f"{base}{url}"
    return url


def short(value: Any, limit: int = 120) -> str:
    text = str(value).replace("\n", " ")
    return text if len(text) <= limit else text[:limit] + "…"
