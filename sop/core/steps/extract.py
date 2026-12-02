from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..errors import StepFailure
from ..locator import Locator, Target
from ._util import perform, short
from .base import StepContext

ACTION = "extract"
LABEL = "提取数据"
RETRY_SAFE = True


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    target: Target
    as_: str = Field(alias="as", min_length=1)
    attr: Literal["inner_text", "text", "html", "value", "attribute"] = "inner_text"
    attribute: str | None = None
    all: bool = False
    # 标记为敏感值后，该变量会登记到脱敏器，后续日志/报告统一显示 ***
    secret: bool = False

    @model_validator(mode="after")
    def _check(self) -> "Params":
        if self.attr == "attribute" and not self.attribute:
            raise ValueError("attr=attribute 时必须提供 attribute 名称")
        return self


def _read_one(locator, params: Params) -> Any:  # type: ignore[no-untyped-def]
    if params.attr == "inner_text":
        return locator.inner_text()
    if params.attr == "text":
        return locator.text_content()
    if params.attr == "html":
        return locator.inner_html()
    if params.attr == "value":
        return locator.input_value()
    return locator.get_attribute(params.attribute or "")


def _read_all(locator: Locator, params: Params) -> list[Any]:
    if params.attr == "inner_text":
        return locator.all_inner_texts()
    if params.attr == "text":
        return locator.all_text_contents()
    return [_read_one(locator.nth(i), params) for i in range(locator.count())]


def run(step, ctx: StepContext) -> None:  # type: ignore[no-untyped-def]
    params: Params = step.params

    def read(resolved) -> Any:  # type: ignore[no-untyped-def]
        if params.all:
            return _read_all(resolved.locator, params)
        return _read_one(resolved.first, params)

    try:
        value: Any = perform(
            "提取",
            params.target,
            ctx,
            read,
            state="attached",
            multiple=params.all,
        )
    except StepFailure:
        raise
    except Exception as exc:
        raise StepFailure(f"提取失败: {exc}") from exc

    if params.secret:
        for item in value if isinstance(value, list) else [value]:
            ctx.redactor.add(str(item))

    ctx.set_var(params.as_, value)
    if params.secret:
        preview = f"{len(value)} 项（已脱敏）" if params.all else "***"
    else:
        preview = f"{len(value)} 项" if params.all else short(value)
    ctx.log(f"变量 {params.as_} = {preview}")
