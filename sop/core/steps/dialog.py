from __future__ import annotations

from typing import Any, Literal

from time import monotonic

from playwright.sync_api import Error as PlaywrightError
from pydantic import BaseModel, ConfigDict, model_validator

from ..errors import StepAssertion, StepFailure, StepTimeout
from ..locator import Target
from ._util import playwright_call, resolve_or_timeout
from .base import StepContext

ACTION = "dialog"
LABEL = "处理对话框"
# 触发点击可能已执行删除/提交等副作用，重试会二次执行
RETRY_SAFE = False


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Target
    decision: Literal["accept", "dismiss"] = "accept"
    message_contains: str | None = None
    prompt_text: str | None = None

    @model_validator(mode="after")
    def _check(self) -> "Params":
        if self.decision == "dismiss" and self.prompt_text is not None:
            raise ValueError("decision 为 dismiss 时不能设置 prompt_text")
        return self


def run(step, ctx: StepContext) -> None:  # type: ignore[no-untyped-def]
    params: Params = step.params
    resolved = resolve_or_timeout(ctx, params.target)

    # 不能用 expect_event + click：对话框会阻塞 click 返回，造成死锁。
    # 正确做法是点击前注册监听，在事件分发时立即处理对话框。
    received: dict[str, Any] = {}

    def on_dialog(dialog_obj) -> None:  # type: ignore[no-untyped-def]
        received["dialog"] = dialog_obj
        try:
            if params.decision == "accept":
                dialog_obj.accept(params.prompt_text)
            else:
                dialog_obj.dismiss()
        except PlaywrightError as exc:
            received["error"] = exc

    ctx.page.on("dialog", on_dialog)
    try:
        playwright_call(
            "触发对话框", lambda: resolved.first.click(timeout=ctx.timeout_ms), ctx
        )
        deadline = monotonic() + ctx.timeout_ms / 1000
        # 事件通常在 click 执行期间分发；轮询等待以覆盖延迟触发的场景
        while "dialog" not in received:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise StepTimeout(
                    f"等待对话框超时（{ctx.timeout_ms / 1000:.1f}s）"
                )
            playwright_call(
                "等待对话框",
                lambda: ctx.page.wait_for_timeout(min(int(remaining * 1000), 100)),
                ctx,
            )
    finally:
        try:
            ctx.page.remove_listener("dialog", on_dialog)
        except PlaywrightError:
            pass

    if "error" in received:
        raise StepFailure(f"处理对话框失败: {received['error']}")

    dialog_obj = received["dialog"]
    message = dialog_obj.message
    ctx.log(f"对话框消息: {message}")
    if params.message_contains and params.message_contains not in message:
        raise StepAssertion(
            f"对话框文本不包含 {params.message_contains!r}（实际: {message!r}）"
        )
    ctx.log(f"对话框已{'接受' if params.decision == 'accept' else '关闭'}")
