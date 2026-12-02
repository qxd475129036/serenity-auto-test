from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from ..locator import Target
from ._util import perform, short
from .base import StepContext

ACTION = "fill"
LABEL = "输入"
RETRY_SAFE = False


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Target
    value: str | int | float | bool
    clear: bool = True


def run(step, ctx: StepContext) -> None:  # type: ignore[no-untyped-def]
    params: Params = step.params
    text = str(params.value)
    if params.clear:
        perform(
            "输入",
            params.target,
            ctx,
            lambda resolved: resolved.first.fill(text, timeout=ctx.timeout_ms),
        )
    else:
        perform(
            "追加输入",
            params.target,
            ctx,
            lambda resolved: resolved.first.press_sequentially(
                text, timeout=ctx.timeout_ms
            ),
        )
    ctx.log(f"已输入: {short(text)}")
