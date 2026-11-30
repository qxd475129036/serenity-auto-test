from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from ..errors import StepFailure
from .base import StepContext

ACTION = "close_tab"
LABEL = "关闭标签"
# 关闭标签不可重复执行
RETRY_SAFE = False


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


def run(step, ctx: StepContext) -> None:  # type: ignore[no-untyped-def]
    pages = ctx.page.context.pages
    if len(pages) <= 1:
        raise StepFailure("只剩最后一个标签页，拒绝关闭（后续步骤将没有可用页面）")
    remaining = [p for p in pages if p is not ctx.page]
    try:
        ctx.page.close()
    except Exception as exc:
        raise StepFailure(f"关闭标签页失败: {exc}") from exc
    ctx.use_page(remaining[-1])
    ctx.log(f"已关闭标签页，切换到: {remaining[-1].url}")
