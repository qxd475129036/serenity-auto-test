from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from ..locator import Target
from ._util import playwright_call, resolve_or_timeout
from .base import StepContext

ACTION = "hover"
LABEL = "悬停"
# 悬停只触发展示类交互，不修改业务数据，可安全重试
RETRY_SAFE = True


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Target


def run(step, ctx: StepContext) -> None:  # type: ignore[no-untyped-def]
    params: Params = step.params
    resolved = resolve_or_timeout(ctx, params.target)
    playwright_call(
        "悬停", lambda: resolved.first.hover(timeout=ctx.timeout_ms), ctx
    )
    ctx.log("悬停完成")
