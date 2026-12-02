from __future__ import annotations

from time import monotonic
from typing import Literal

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import expect
from pydantic import BaseModel, ConfigDict

from ..errors import LocatorInvalid, LocatorTimeout, StepFailure, StepTimeout
from ..locator import Target, wait_absent
from ._util import resolve_or_timeout
from .base import StepContext

ACTION = "wait_for"
LABEL = "等待元素"
RETRY_SAFE = True


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Target
    state: Literal[
        "visible", "hidden", "attached", "detached", "enabled", "disabled"
    ] = "visible"


def run(step, ctx: StepContext) -> None:  # type: ignore[no-untyped-def]
    params: Params = step.params
    deadline = monotonic() + ctx.timeout_ms / 1000

    def remaining_ms() -> int:
        return max(int((deadline - monotonic()) * 1000), 100)

    try:
        if params.state in ("hidden", "detached"):
            wait_absent(ctx.page, params.target, remaining_ms(), state=params.state)
            ctx.log(f"元素已 {params.state}: {params.target.describe()}")
        elif params.state in ("enabled", "disabled"):
            # 等待业务就绪信号：按钮/表单项恢复可用（或进入禁用态），
            # 用于 Vue/React 等框架异步渲染后按钮短暂 disabled 的场景。
            resolved = resolve_or_timeout(
                ctx, params.target, state="attached", timeout_ms=remaining_ms()
            )
            assertion = expect(resolved.first)
            if params.state == "enabled":
                assertion.to_be_enabled(timeout=remaining_ms())
            else:
                assertion.to_be_disabled(timeout=remaining_ms())
            ctx.log(f"元素已 {params.state}（{resolved.strategy}）")
        else:
            resolved = resolve_or_timeout(
                ctx,
                params.target,
                state="attached" if params.state == "attached" else "visible",
                timeout_ms=remaining_ms(),
            )
            ctx.log(f"元素已 {params.state}（{resolved.strategy}）")
    except LocatorTimeout as exc:
        raise StepTimeout(str(exc)) from exc
    except LocatorInvalid as exc:
        raise StepFailure(str(exc)) from exc
    except (AssertionError, PlaywrightTimeoutError) as exc:
        raise StepTimeout(
            f"等待元素 {params.state} 超时（{ctx.timeout_ms / 1000:.1f}s）: "
            f"{params.target.describe()}"
        ) from exc
    except PlaywrightError as exc:
        raise StepFailure(f"等待元素 {params.state} 出错: {exc}") from exc
