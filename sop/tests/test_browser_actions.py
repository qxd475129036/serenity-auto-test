"""press / hover / check / dialog / new_tab / switch_tab / close_tab 动作测试。"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from pydantic import ValidationError

from core.config import EnvConfig
from core.console import Console
from core.engine import BrowserSession, FlowRunner, RunOptions
from core.errors import StepAssertion, StepFailure, StepTimeout
from core.evidence import Evidence
from core.locator import Target
from core.models import Flow
from core.redact import Redactor
from core.steps import (
    close_tab,
    dialog,
    fill as fill_step,
    hover,
    new_tab,
    press,
    switch_tab,
    wait_for,
)
from core.steps import check as check_step
from core.steps._util import perform
from core.steps.base import StepContext
from core.template import TemplateContext

FIXTURE = (Path(__file__).parent / "fixtures" / "page.html").as_uri()
SCOMBOBOX_FIXTURE = (
    Path(__file__).parent / "fixtures" / "scombobox.html"
).as_uri()
DATEPICKER_FIXTURE = (
    Path(__file__).parent / "fixtures" / "datepicker.html"
).as_uri()


def _step(action: str, **params):  # type: ignore[no-untyped-def]
    flow = Flow.model_validate({"name": "f", "steps": [{"action": action, **params}]})
    return flow.steps[0]


def _context(page: Page, step, tmp_path: Path, timeout_ms: int = 5000) -> StepContext:  # type: ignore[no-untyped-def]
    return StepContext(
        page=page,
        env={},
        template=TemplateContext({"env": {}, "vars": {}}),
        evidence=Evidence(tmp_path, "fail", Redactor()),
        project_root=tmp_path,
        timeout_ms=timeout_ms,
        step=step,
        redactor=Redactor(),
    )


def _runner(tmp_path: Path, playwright) -> FlowRunner:  # type: ignore[no-untyped-def]
    # 复用 session 级 playwright，避免同线程启动第二个 sync manager
    session = BrowserSession(
        "chromium",
        headless=True,
        slow_mo=0,
        test_id_attribute="data-test",
        playwright=playwright,
    )
    runner = FlowRunner(
        tmp_path, EnvConfig(name="test"), RunOptions(shots="fail"), Console(),
        session=session,
    )
    return runner, session


# ---- press ----


def test_press_on_element(page: Page, tmp_path: Path) -> None:
    step = _step("press", value="Enter", target={"testid": "press-input"})
    ctx = _context(page, step, tmp_path)
    press.run(step, ctx)
    assert page.locator("#press-log").inner_text() == "key:Enter"


def test_press_page_level(page: Page, tmp_path: Path) -> None:
    step = _step("press", value="Escape")
    ctx = _context(page, step, tmp_path)
    press.run(step, ctx)
    assert page.locator("#page-key-log").inner_text() == "key:Escape"


def test_press_requires_value() -> None:
    with pytest.raises(ValidationError):
        _step("press")


# ---- hover ----


def test_hover_triggers_mouseover(page: Page, tmp_path: Path) -> None:
    step = _step("hover", target={"testid": "hover-target"})
    ctx = _context(page, step, tmp_path)
    hover.run(step, ctx)
    assert page.locator("#hover-log").inner_text() == "hovered"


# ---- check ----


def test_check_and_uncheck(page: Page, tmp_path: Path) -> None:
    ctx = _context(page, _step("check", target={"testid": "agree"}), tmp_path)
    check_step.run(_step("check", target={"testid": "agree"}), ctx)
    assert page.locator("#agree").is_checked()
    check_step.run(_step("check", target={"testid": "agree"}, checked=False), ctx)
    assert not page.locator("#agree").is_checked()


# ---- dialog ----


def test_dialog_accept_confirm(page: Page, tmp_path: Path) -> None:
    step = _step("dialog", target={"testid": "confirm"}, message_contains="confirm")
    ctx = _context(page, step, tmp_path)
    dialog.run(step, ctx)
    assert page.locator("#confirm-result").inner_text() == "accepted"


def test_dialog_dismiss_confirm(page: Page, tmp_path: Path) -> None:
    step = _step("dialog", target={"testid": "confirm"}, decision="dismiss")
    ctx = _context(page, step, tmp_path)
    dialog.run(step, ctx)
    assert page.locator("#confirm-result").inner_text() == "dismissed"


def test_dialog_prompt_accept_with_text(page: Page, tmp_path: Path) -> None:
    step = _step("dialog", target={"testid": "prompt"}, prompt_text="sop")
    ctx = _context(page, step, tmp_path)
    dialog.run(step, ctx)
    assert page.locator("#prompt-result").inner_text() == "name:sop"


def test_dialog_message_mismatch_raises_but_settles(page: Page, tmp_path: Path) -> None:
    step = _step("dialog", target={"testid": "confirm"}, message_contains="不存在的文本")
    ctx = _context(page, step, tmp_path)
    with pytest.raises(StepAssertion):
        dialog.run(step, ctx)
    # 对话框必须已被处理，否则页面会一直阻塞
    assert page.locator("#confirm-result").inner_text() == "accepted"


def test_dialog_missing_times_out(page: Page, tmp_path: Path) -> None:
    step = _step("dialog", target={"testid": "save"})
    ctx = _context(page, step, tmp_path, timeout_ms=600)
    with pytest.raises(StepTimeout):
        dialog.run(step, ctx)


def test_dialog_dismiss_rejects_prompt_text() -> None:
    with pytest.raises(ValidationError):
        _step("dialog", target={"testid": "confirm"}, decision="dismiss", prompt_text="x")


# ---- 多标签 ----


def test_new_tab_takeover_chain(page: Page, tmp_path: Path) -> None:
    ctx = _context(page, _step("new_tab", target={"testid": "open-tab"}), tmp_path)
    new_tab.run(_step("new_tab", target={"testid": "open-tab"}, **{"as": "tabinfo"}), ctx)
    assert ctx.page is not page
    assert "tab.html" in ctx.page.url
    info = ctx.variables["tabinfo"]
    assert "tab.html" in info["url"]
    assert info["title"] == "Tab Page"
    # 后续操作作用于新页面
    assert ctx.page.locator("[data-test=tab-content]").inner_text() == "tab loaded"

    switch_tab.run(_step("switch_tab", index=1), ctx)
    assert ctx.page is page

    switch_tab.run(_step("switch_tab"), ctx)
    assert "tab.html" in ctx.page.url

    close_tab.run(_step("close_tab"), ctx)
    assert ctx.page is page
    assert len(ctx.page.context.pages) == 1


def test_switch_tab_by_url_contains(page: Page, tmp_path: Path) -> None:
    ctx = _context(page, _step("switch_tab", url_contains="tab.html"), tmp_path)
    new_tab.run(_step("new_tab", target={"testid": "open-tab"}), ctx)
    switch_tab.run(_step("switch_tab", index=1), ctx)
    assert ctx.page is page
    switch_tab.run(_step("switch_tab", url_contains="tab.html"), ctx)
    assert "tab.html" in ctx.page.url


def test_switch_tab_index_out_of_range(page: Page, tmp_path: Path) -> None:
    step = _step("switch_tab", index=5)
    ctx = _context(page, step, tmp_path)
    with pytest.raises(StepFailure):
        switch_tab.run(step, ctx)


def test_switch_tab_url_matches_multiple(page: Page, tmp_path: Path) -> None:
    ctx = _context(page, _step("switch_tab", url_contains="tab.html"), tmp_path)
    new_tab.run(_step("new_tab", target={"testid": "open-tab"}), ctx)
    switch_tab.run(_step("switch_tab", index=1), ctx)
    new_tab.run(_step("new_tab", target={"testid": "open-tab"}), ctx)
    switch_tab.run(_step("switch_tab", index=1), ctx)
    step = _step("switch_tab", url_contains="tab.html")
    with pytest.raises(StepFailure):
        switch_tab.run(step, ctx)


def test_switch_tab_rejects_conflicting_selectors() -> None:
    with pytest.raises(ValidationError):
        _step("switch_tab", index=1, url_contains="x")


def test_new_tab_without_new_page_times_out(page: Page, tmp_path: Path) -> None:
    step = _step("new_tab", target={"testid": "save"})
    ctx = _context(page, step, tmp_path, timeout_ms=600)
    with pytest.raises(StepTimeout):
        new_tab.run(step, ctx)


def test_close_last_tab_fails(page: Page, tmp_path: Path) -> None:
    step = _step("close_tab")
    ctx = _context(page, step, tmp_path)
    with pytest.raises(StepFailure):
        close_tab.run(step, ctx)


# ---- 引擎级集成：后续步骤与失败证据跟随当前页面 ----


def test_engine_follows_new_tab_for_subsequent_steps(
    tmp_path: Path, playwright_instance
) -> None:
    flow = Flow.model_validate(
        {
            "name": "tabs",
            "default_step_timeout": 2,
            "steps": [
                {"action": "goto", "url": FIXTURE},
                {"action": "new_tab", "target": {"testid": "open-tab"}},
                {
                    "action": "assert",
                    "target": {"testid": "tab-content"},
                    "text": "tab loaded",
                },
            ],
        }
    )
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    runner, session = _runner(tmp_path, playwright_instance)
    try:
        result = runner.run(flow, run_dir)
    finally:
        session.close()
    assert result.ok, result.error


def test_engine_failure_evidence_uses_current_page(
    tmp_path: Path, playwright_instance
) -> None:
    flow = Flow.model_validate(
        {
            "name": "tabs-fail",
            "default_step_timeout": 2,
            "steps": [
                {"action": "goto", "url": FIXTURE},
                {"action": "new_tab", "target": {"testid": "open-tab"}},
                {
                    "action": "assert",
                    "target": {"testid": "missing-on-tab"},
                    "state": "attached",
                },
            ],
        }
    )
    run_dir = tmp_path / "run2"
    run_dir.mkdir()
    runner, session = _runner(tmp_path, playwright_instance)
    try:
        result = runner.run(flow, run_dir)
    finally:
        session.close()
    assert not result.ok
    failed = result.steps[2]
    assert failed.status == "failed"
    assert failed.failure is not None
    assert failed.failure.html_path is not None
    # 失败现场应采集自新标签页而不是原页面
    assert "Tab Page" in failed.failure.html_excerpt


# ---- 异步渲染时序：等待业务就绪 + 重渲染重试 ----


def test_wait_for_enabled_waits_for_button_ready(
    page: Page, tmp_path: Path
) -> None:
    """按钮先 disabled、稍后恢复可用时，wait_for enabled 应等到真正可用。"""
    page.evaluate(
        """() => {
          const button = document.querySelector('#save-btn');
          button.disabled = true;
          setTimeout(() => { button.disabled = false; }, 200);
        }"""
    )
    step = _step(
        "wait_for", target={"testid": "save"}, state="enabled"
    )
    ctx = _context(page, step, tmp_path)
    wait_for.run(step, ctx)
    assert page.locator("#save-btn").is_enabled()


def test_wait_for_enabled_times_out_when_never_ready(
    page: Page, tmp_path: Path
) -> None:
    page.evaluate(
        "() => { document.querySelector('#save-btn').disabled = true; }"
    )
    step = _step("wait_for", target={"testid": "save"}, state="enabled")
    ctx = _context(page, step, tmp_path, timeout_ms=500)
    with pytest.raises(StepTimeout):
        wait_for.run(step, ctx)


def test_perform_reresolves_after_element_detached(
    page: Page, tmp_path: Path
) -> None:
    """框架重渲染导致节点 detached 时，应重新定位并在同一预算内重试。"""
    ctx = _context(
        page, _step("click", target={"testid": "save"}), tmp_path
    )
    calls = {"count": 0}

    def action(resolved):  # type: ignore[no-untyped-def]
        calls["count"] += 1
        if calls["count"] == 1:
            raise PlaywrightError("Element is detached from DOM")
        return resolved.first.inner_text()

    value = perform("点击", Target(testid="save"), ctx, action)
    assert value == "Save"
    assert calls["count"] == 2
    # 第二次是重新解析得到的定位，而不是复用旧节点
    assert len(ctx.strategies) == 2


def test_perform_does_not_retry_deterministic_errors(
    page: Page, tmp_path: Path
) -> None:
    ctx = _context(
        page, _step("click", target={"testid": "save"}), tmp_path
    )
    calls = {"count": 0}

    def action(resolved):  # type: ignore[no-untyped-def]
        calls["count"] += 1
        raise PlaywrightError("strict mode violation: resolved to 2 elements")

    with pytest.raises(StepFailure):
        perform("点击", Target(testid="save"), ctx, action)
    assert calls["count"] == 1


# ---- fill 值稳定：异步重置的 combobox 类控件 ----


def test_fill_succeeds_when_value_stable(
    page: Page, tmp_path: Path
) -> None:
    step = _step("fill", value="Alice", target={"testid": "username"})
    ctx = _context(page, step, tmp_path, timeout_ms=3000)
    fill_step.run(step, ctx)
    assert page.input_value("#username") == "Alice"


def test_fill_retries_after_value_reset_async(
    page: Page, tmp_path: Path
) -> None:
    """模拟 combobox 加载完成时清空输入框：只重置一次，重试应成功写入。"""
    page.evaluate(
        """() => {
          const el = document.querySelector('#username');
          let reset = true;
          el.addEventListener('input', () => {
            if (reset) {
              reset = false;
              setTimeout(() => { el.value = ''; }, 100);
            }
          });
        }"""
    )
    step = _step("fill", value="hello", target={"testid": "username"})
    ctx = _context(page, step, tmp_path, timeout_ms=4000)
    fill_step.run(step, ctx)
    assert page.input_value("#username") == "hello"


def test_fill_times_out_when_value_keeps_reset(
    page: Page, tmp_path: Path
) -> None:
    """值持续被页面重置时，应在预算内超时失败，而不是默默通过。"""
    page.evaluate(
        """() => {
          const el = document.querySelector('#username');
          el.addEventListener('input', () => {
            setTimeout(() => { el.value = ''; }, 50);
          });
        }"""
    )
    step = _step("fill", value="hello", target={"testid": "username"})
    ctx = _context(page, step, tmp_path, timeout_ms=800)
    with pytest.raises(StepTimeout):
        fill_step.run(step, ctx)


# ---- jquery-simple-combobox 专属路径 ----


def test_fill_scombobox_waits_for_async_options(
    page: Page, tmp_path: Path
) -> None:
    """选项在页面打开 300ms 后才加载：fill 应等到加载完成再写入，隐藏值正确。"""
    page.goto(SCOMBOBOX_FIXTURE)
    step = _step("fill", value="上海", target={"testid": "city"})
    ctx = _context(page, step, tmp_path, timeout_ms=4000)
    fill_step.run(step, ctx)
    # 显示框文本与隐藏提交值都正确
    assert page.input_value(".scombobox-display") == "上海"
    assert page.input_value(".scombobox-value") == "city-1"
    # 模拟提交：拿到的是隐藏值而不是显示文本
    page.click("#submit-btn")
    assert page.evaluate("() => window.__submittedValue") == "city-1"


def test_fill_scombobox_no_match_fails_fast(
    page: Page, tmp_path: Path
) -> None:
    """填入文本与所有选项都不匹配时，应快速失败并给出明确原因，而非烧完超时。"""
    page.goto(SCOMBOBOX_FIXTURE)
    step = _step("fill", value="杭州", target={"testid": "city"})
    ctx = _context(page, step, tmp_path, timeout_ms=4000)
    started = time.monotonic()
    with pytest.raises(StepTimeout) as exc_info:
        fill_step.run(step, ctx)
    elapsed = time.monotonic() - started
    # 确定性失败不应耗满 4s
    assert elapsed < 2.0
    assert "no-match" in str(exc_info.value)


def test_fill_scombobox_plain_input_still_generic(
    page: Page, tmp_path: Path
) -> None:
    """非 scombobox 输入框仍走通用路径，不受专属逻辑影响。"""
    step = _step("fill", value="Bob", target={"testid": "username"})
    ctx = _context(page, step, tmp_path, timeout_ms=3000)
    fill_step.run(step, ctx)
    assert page.input_value("#username") == "Bob"


# ---- 日期选择器：fill 需要触发 change ----


def test_fill_triggers_change_event_for_datepicker(
    page: Page, tmp_path: Path
) -> None:
    """change 是日期控件把显示文本解析成内部值的唯一时机。

    Playwright 的 fill 只派发 input，若不在写入后失焦，
    控件的内部状态会一直是空，提交时值就丢了。
    """
    page.goto(DATEPICKER_FIXTURE)
    step = _step("fill", value="2026-12-08", target={"testid": "date"})
    ctx = _context(page, step, tmp_path, timeout_ms=3000)
    fill_step.run(step, ctx)
    assert page.input_value("#date-input") == "2026-12-08"
    # 内部状态由 change 事件驱动，能拿到值说明 change 真的被触发了
    assert page.input_value("#date-state") == "2026-12-08"


def test_fill_tolerates_value_reformatted_on_change(
    page: Page, tmp_path: Path
) -> None:
    """控件在 change 里把 2026-12-08 规范成 2026/12/08 时不应判失败。"""
    page.goto(DATEPICKER_FIXTURE)
    step = _step("fill", value="2026-12-08", target={"testid": "date-format"})
    ctx = _context(page, step, tmp_path, timeout_ms=3000)
    fill_step.run(step, ctx)
    assert page.input_value("#date-format") == "2026/12/08"


def test_fill_fails_when_change_clears_invalid_value(
    page: Page, tmp_path: Path
) -> None:
    """控件在 change 里判定值非法并清空时，应报错而不是默默成功。"""
    page.goto(DATEPICKER_FIXTURE)
    step = _step("fill", value="1999-01-01", target={"testid": "date-strict"})
    ctx = _context(page, step, tmp_path, timeout_ms=800)
    with pytest.raises(StepTimeout):
        fill_step.run(step, ctx)
