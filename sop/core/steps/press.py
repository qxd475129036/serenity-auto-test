from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from ..locator import Target
from ._util import playwright_call, resolve_or_timeout
from .base import StepContext

ACTION = "press"
LABEL = "按键"
# 按键可能触发提交/快捷键等副作用，超时重试可能重复执行
RETRY_SAFE = False


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 注意：参数名不能叫 key，会与步骤级公共字段 key（关键步骤标记）冲突
    value: str = Field(min_length=1)
    target: Target | None = None


def run(step, ctx: StepContext) -> None:  # type: ignore[no-untyped-def]
    params: Params = step.params
    if params.target is not None:
        resolved = resolve_or_timeout(ctx, params.target)
        playwright_call(
            "按键",
            lambda: resolved.first.press(params.value, timeout=ctx.timeout_ms),
            ctx,
        )
        ctx.log(f"在元素上按下 {params.value}")
    else:
        playwright_call("按键", lambda: ctx.page.keyboard.press(params.value), ctx)
        ctx.log(f"页面级按下 {params.value}")
