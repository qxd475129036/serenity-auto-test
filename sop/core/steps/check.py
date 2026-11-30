from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from ..locator import Target
from ._util import playwright_call, resolve_or_timeout
from .base import StepContext

ACTION = "check"
LABEL = "勾选"
# 勾选可能触发 change 事件驱动的业务逻辑，默认不重试
RETRY_SAFE = False


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Target
    checked: bool = True


def run(step, ctx: StepContext) -> None:  # type: ignore[no-untyped-def]
    params: Params = step.params
    resolved = resolve_or_timeout(ctx, params.target)
    if params.checked:
        playwright_call(
            "勾选", lambda: resolved.first.check(timeout=ctx.timeout_ms), ctx
        )
        ctx.log("已勾选")
    else:
        playwright_call(
            "取消勾选", lambda: resolved.first.uncheck(timeout=ctx.timeout_ms), ctx
        )
        ctx.log("已取消勾选")
