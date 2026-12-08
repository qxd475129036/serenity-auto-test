from __future__ import annotations

import time
from time import monotonic

from pydantic import BaseModel, ConfigDict
from playwright.sync_api import Error as PlaywrightError

from ..errors import StepTimeout
from ..locator import Target
from ._util import perform, resolve_or_timeout, short
from .base import StepContext

ACTION = "fill"
LABEL = "输入"
RETRY_SAFE = False

# 普通输入框填入后连续观察多久，确认值没被页面异步重置。
_STABLE_PROBES = 5
_STABLE_INTERVAL = 0.05  # 5 × 50ms = 250ms

# jquery-simple-combobox 的特征类名；命中则走专属路径。
_SCOMBOBOX_CONTAINER = ".scombobox"
_SCOMBOBOX_DISPLAY = ".scombobox-display"
_SCOMBOBOX_HIDDEN = ".scombobox-value"

# 在页面里执行：等选项加载完成 → 写入 → 校验隐藏值。
# 对应源码机制：
#   - 加载完成（fill 数据）时会清空 display/value（jquery.scombobox.js L220）
#   - 真正提交的是隐藏的 .scombobox-value，且只在 blur 时按文本匹配写入（L839-861）
#   - Playwright fill 不触发 blur，所以这里显式 blur / 调插件 val，并校验隐藏值。
_SCOMBOBOX_APPLY_JS = r"""
async (el, arg) => {
  const text = arg.text;
  const deadline = Date.now() + arg.timeoutMs;
  const c = el.closest ? el.closest('%s') : null;
  if (!c) return { ok: false, detail: 'not-scombobox' };
  const display = c.querySelector('%s');
  if (!display) return { ok: false, detail: 'no-display' };

  // 1) 等待控件加载完成：选项从无到有
  while (Date.now() < deadline) {
    const opts = c.querySelectorAll('select option');
    const items = c.querySelectorAll('.scombobox-list p');
    if (opts.length > 0 || items.length > 0) break;
    await new Promise(r => setTimeout(r, 50));
  }

  // 2) 写入：优先用插件 val（按显示文本反查 option value），失败则 fill + blur
  const $ = window.jQuery || window.$;
  const want = String(text).trim();
  let applied = false;
  if ($ && typeof $(c).scombobox === 'function') {
    let value = null;
    $(c).find('select option').each(function () {
      if ($(this).text().trim() === want) { value = this.value; return false; }
    });
    if (value !== null) {
      $(c).scombobox('val', value);
      applied = true;
    }
  }
  if (!applied) {
    display.focus();
    display.value = text;
    display.dispatchEvent(new Event('input', { bubbles: true }));
    display.blur();
  }

  // 3) 校验隐藏值是否真的写入（blur 处理是同步的，给一个 tick 保险）
  await new Promise(r => setTimeout(r, 30));
  const hidden = c.querySelector('%s');
  const hiddenVal = hidden ? hidden.value : '';
  const displayVal = display.value;
  if (hiddenVal === '') {
    // 选项已加载但隐藏值仍为空 → 文本与选项不匹配（确定性失败，无需重试）
    const optsCount = c.querySelectorAll('select option').length;
    return {
      ok: false,
      detail: optsCount > 0 ? 'no-match' : 'hidden-empty',
      display: displayVal,
      hidden: hiddenVal,
    };
  }
  return { ok: true, display: displayVal, hidden: hiddenVal };
}
""" % (_SCOMBOBOX_CONTAINER, _SCOMBOBOX_DISPLAY, _SCOMBOBOX_HIDDEN)


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Target
    value: str | int | float | bool
    clear: bool = True


def run(step, ctx: StepContext) -> None:  # type: ignore[no-untyped-def]
    params: Params = step.params
    text = str(params.value)
    if params.clear:
        _fill_clear(params.target, text, ctx)
    else:
        perform(
            "追加输入",
            params.target,
            ctx,
            lambda resolved: _type_and_commit(
                resolved.first, text, ctx.timeout_ms
            ),
        )
    ctx.log(f"已输入: {short(text)}")


def _fill_and_commit(locator, text: str, timeout_ms: int) -> None:  # type: ignore[no-untyped-def]
    locator.fill(text, timeout=timeout_ms)
    _commit_change(locator, timeout_ms)


def _type_and_commit(locator, text: str, timeout_ms: int) -> None:  # type: ignore[no-untyped-def]
    locator.press_sequentially(text, timeout=timeout_ms)
    _commit_change(locator, timeout_ms)


def _commit_change(locator, timeout_ms: int) -> None:  # type: ignore[no-untyped-def]
    """失焦触发浏览器原生 change 事件。

    Playwright 的 fill 只派发 input，不派发 change；而日期选择器等控件
    依赖 change 把显示文本解析成内部值。blur 让浏览器自己派发原生 change
    （isTrusted=true），比手工 dispatchEvent 更贴近真实操作、兼容性更好。
    """
    try:
        locator.blur(timeout=timeout_ms)
    except PlaywrightError:
        # 元素不可聚焦或已被卸载时没有 change 语义，交给后续校验判断。
        pass


def _fill_clear(target: Target, text: str, ctx: StepContext) -> None:
    deadline = monotonic() + ctx.timeout_ms / 1000
    attempts = 0
    while True:
        attempts += 1
        remaining_ms = max(int((deadline - monotonic()) * 1000), 100)
        resolved = resolve_or_timeout(
            ctx, target, state="visible", timeout_ms=remaining_ms
        )

        if _is_scombobox_display(resolved):
            ok, detail = _apply_scombobox(resolved, text, ctx, deadline)
            if ok:
                ctx.log(f"scombobox 写入成功（隐藏值={short(detail.get('hidden'))}）")
                return
            # 文本与选项不匹配是确定性失败，不必烧完超时
            if detail.get("detail") == "no-match":
                raise StepTimeout(_scombobox_timeout_message(text, ctx, detail))
            if monotonic() >= deadline:
                raise StepTimeout(_scombobox_timeout_message(text, ctx, detail))
            ctx.log(
                f"scombobox 写入未生效（{detail.get('detail')}），"
                f"重新定位后重试（第 {attempts} 次）"
            )
            time.sleep(min(0.05 * attempts, 0.2))
            continue

        # 普通输入框：填入 → 失焦触发 change → 稳定性观察
        perform(
            "输入",
            target,
            ctx,
            lambda r: _fill_and_commit(r.first, text, remaining_ms),
            state="visible",
            timeout_ms=remaining_ms,
        )
        if _value_stays(target, text, ctx, deadline):
            return
        if monotonic() >= deadline:
            current = _read_input_value(
                target, ctx, max(int((deadline - monotonic()) * 1000), 100)
            )
            got = short(current) if current else "空"
            raise StepTimeout(
                f"输入失败：页面在控件加载完成前重置了输入值，在 "
                f"{ctx.timeout_ms / 1000:.1f}s 内未能稳定写入 {short(text)}"
                f"（最后读到 {got}）。建议在该步骤前加一条等待控件加载完成的步骤。"
            )
        ctx.log(
            f"输入的值被页面重置，重新定位后重试（第 {attempts} 次）"
        )
        time.sleep(min(0.05 * attempts, 0.2))


def _is_scombobox_display(resolved) -> bool:  # type: ignore[no-untyped-def]
    try:
        return bool(
            resolved.first.evaluate(
                "el => !!(el.closest && el.closest('%s') && "
                "el.classList && el.classList.contains('%s'))"
                % (_SCOMBOBOX_CONTAINER, _SCOMBOBOX_DISPLAY.lstrip("."))
            )
        )
    except Exception:
        return False


def _apply_scombobox(
    resolved, text: str, ctx: StepContext, deadline: float  # type: ignore[no-untyped-def]
) -> tuple[bool, dict]:
    remaining_ms = max(int((deadline - monotonic()) * 1000), 100)
    try:
        result = resolved.first.evaluate(
            _SCOMBOBOX_APPLY_JS, {"text": text, "timeoutMs": remaining_ms}
        )
    except Exception as exc:
        return False, {"detail": f"evaluate 异常: {exc}"}
    if not isinstance(result, dict):
        return False, {"detail": f"返回值异常: {result!r}"}
    if result.get("ok"):
        return True, result
    return False, result


def _scombobox_timeout_message(text: str, ctx: StepContext, detail: dict) -> str:
    reason = detail.get("detail") or "未知"
    extra = ""
    if reason == "no-match":
        extra = "（选项已加载，但填入文本与任一下拉选项文本都不匹配）"
    elif reason == "hidden-empty":
        extra = "（隐藏值为空，可能选项尚未加载完成）"
    elif reason == "not-scombobox":
        extra = "（未检测到 scombobox 容器）"
    return (
        f"输入失败：scombobox 在 {ctx.timeout_ms / 1000:.1f}s 内未能写入 "
        f"{short(text)}（{reason}）{extra}。请确认：1) 选项已加载完成；"
        f"2) 填入文本与下拉选项文本完全一致。"
    )


def _value_stays(
    target: Target, text: str, ctx: StepContext, deadline: float
) -> bool:
    """确认写入的值在观察窗口内没有被清空。

    严格相等是首选；但日期类控件常在 change 时把输入规范化
    （如 2026-12-08 → 2026/12/08），因此非空即视为已生效，
    只把「被重置为空」当作失败。
    """
    for i in range(_STABLE_PROBES):
        if monotonic() >= deadline:
            return False
        remaining_ms = max(int((deadline - monotonic()) * 1000), 100)
        current = _read_input_value(target, ctx, remaining_ms)
        if current is None:
            return False
        if current != text:
            return bool(current.strip())
        if i < _STABLE_PROBES - 1:
            time.sleep(_STABLE_INTERVAL)
    return True


def _read_input_value(
    target: Target, ctx: StepContext, timeout_ms: int
) -> str | None:
    try:
        resolved = resolve_or_timeout(
            ctx, target, state="visible", timeout_ms=timeout_ms
        )
        return resolved.first.input_value(timeout=timeout_ms)
    except Exception:
        return None
