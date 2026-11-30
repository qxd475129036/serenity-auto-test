from __future__ import annotations

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from pydantic import BaseModel, ConfigDict, Field

from ..errors import StepFailure, StepTimeout
from ..locator import Target
from ._util import playwright_call, resolve_or_timeout
from .base import StepContext

ACTION = "new_tab"
LABEL = "打开并接管新标签"
# 点击可能已触发新页面，重试会打开多个标签
RETRY_SAFE = False


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    target: Target
    as_: str | None = Field(default=None, alias="as", min_length=1)


def run(step, ctx: StepContext) -> None:  # type: ignore[no-untyped-def]
    params: Params = step.params
    resolved = resolve_or_timeout(ctx, params.target)
    try:
        with ctx.page.context.expect_page(timeout=ctx.timeout_ms) as page_info:
            resolved.first.click(timeout=ctx.timeout_ms)
        new_page = page_info.value
    except PlaywrightTimeoutError as exc:
        raise StepTimeout(
            f"等待新标签页超时（{ctx.timeout_ms / 1000:.1f}s）"
        ) from exc
    except PlaywrightError as exc:
        raise StepFailure(f"打开新标签页失败: {exc}") from exc

    playwright_call(
        "等待新页面加载",
        lambda: new_page.wait_for_load_state(timeout=ctx.timeout_ms),
        ctx,
    )
    # 接管新页面：后续步骤、自动截图与失败证据都作用于它
    ctx.use_page(new_page)
    if params.as_:
        ctx.set_var(params.as_, {"url": new_page.url, "title": new_page.title()})
    ctx.log(f"已接管新标签页: {new_page.url}")
