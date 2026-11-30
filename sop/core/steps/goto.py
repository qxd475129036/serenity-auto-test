from __future__ import annotations

from typing import Literal

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from pydantic import BaseModel, ConfigDict

from ..errors import StepFailure, StepTimeout
from ._util import absolute_url
from .base import StepContext

ACTION = "goto"
LABEL = "打开页面"
RETRY_SAFE = True


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str
    wait_until: Literal["commit", "domcontentloaded", "load", "networkidle"] = "load"
    # 断言 HTTP 状态码；命中非预期状态直接失败且不重试
    expect_status: int | list[int] | None = None
    # 任意 4xx/5xx 都直接失败；默认只给出黄色警告
    fail_on_http_error: bool = False

    @property
    def expected_statuses(self) -> list[int]:
        if self.expect_status is None:
            return []
        if isinstance(self.expect_status, int):
            return [self.expect_status]
        return list(self.expect_status)


def run(step, ctx: StepContext) -> None:  # type: ignore[no-untyped-def]
    params: Params = step.params
    url = absolute_url(params.url, ctx.env)
    ctx.log(f"打开 {url}（wait_until={params.wait_until}）")
    try:
        response = ctx.page.goto(
            url, wait_until=params.wait_until, timeout=ctx.timeout_ms
        )
    except PlaywrightTimeoutError as exc:
        raise StepTimeout(f"页面打开超时（{ctx.timeout_ms / 1000:.1f}s）: {url}") from exc
    except PlaywrightError as exc:
        raise StepFailure(f"页面打开失败: {url}（{exc}）") from exc

    if response is None:
        return

    status = response.status
    ctx.log(f"HTTP {status}")
    expected = params.expected_statuses
    if expected and status not in expected:
        raise StepFailure(
            f"HTTP 状态 {status} 不符合预期 {expected}: {url}"
        )
    if status >= 400:
        if params.fail_on_http_error:
            raise StepFailure(f"HTTP 状态 {status} >= 400: {url}")
        # 有些 SPA 会对深链接返回 404，但前端仍能正常渲染，
        # 因此默认只告警，页面是否正确交给后续 assert 判断。
        message = f"页面返回 HTTP {status}，如非预期请在 goto 上设置 expect_status"
        ctx.warn(message)
        ctx.log("HTTP 状态 >= 400，继续由后续断言校验页面内容")
