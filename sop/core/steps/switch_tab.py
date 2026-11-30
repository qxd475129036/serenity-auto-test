from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..errors import StepFailure
from .base import StepContext

ACTION = "switch_tab"
LABEL = "切换标签"
# 切换标签不修改业务数据，可安全重试
RETRY_SAFE = True


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: int | None = Field(default=None, ge=1)
    url_contains: str | None = None
    latest: bool | None = None

    @model_validator(mode="after")
    def _check(self) -> "Params":
        chosen = set(self.model_fields_set) & {"index", "url_contains", "latest"}
        if len(chosen) > 1:
            raise ValueError("index / url_contains / latest 只能设置一个")
        return self


def run(step, ctx: StepContext) -> None:  # type: ignore[no-untyped-def]
    params: Params = step.params
    pages = ctx.page.context.pages
    if params.index is not None:
        if params.index > len(pages):
            raise StepFailure(
                f"标签序号越界: index={params.index}，当前共 {len(pages)} 个标签页"
            )
        target_page = pages[params.index - 1]
        description = f"index={params.index}"
    elif params.url_contains:
        matches = [p for p in pages if params.url_contains in p.url]
        if not matches:
            raise StepFailure(f"没有标签页匹配 url_contains={params.url_contains!r}")
        if len(matches) > 1:
            raise StepFailure(
                f"url_contains={params.url_contains!r} 匹配到 {len(matches)} 个标签页，"
                "请提供更精确的条件"
            )
        target_page = matches[0]
        description = f"url_contains={params.url_contains!r}"
    else:
        target_page = pages[-1]
        description = "latest"

    if target_page is ctx.page:
        ctx.log(f"当前已在目标标签页（{description}）")
        return
    ctx.use_page(target_page)
    ctx.log(f"已切换标签页（{description}）: {target_page.url}")
