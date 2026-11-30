"""执行引擎：启动浏览器、逐步执行、重试、截图与失败证据。"""

from __future__ import annotations

import traceback
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Any, Callable

from pydantic import ValidationError
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .config import EnvConfig
from .errors import ConfigError
from .console import Console
from .errors import (
    LocatorInvalid,
    StepAmbiguity,
    StepAssertion,
    StepFailure,
    StepTimeout,
    TemplateError,
)
from .evidence import Evidence
from .models import Flow, Step
from .redact import Redactor
from .result import FlowResult, StepResult, write_result
from .steps import StepContext, registry
from .template import TemplateContext


@dataclass
class RunOptions:
    headed: bool = False
    shots: str = "key"
    trace: bool = False
    browser: str | None = None
    timeout: float | None = None
    capture_dom: bool = True


def _resolve_path(value: str, project_root: Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else project_root / path


def _short_error(message: str, limit: int = 300) -> str:
    line = " ".join(str(message).split())
    return line[:limit] + ("…" if len(line) > limit else "")


def _render_params(step: Step, template: TemplateContext):  # type: ignore[no-untyped-def]
    raw = step.params.model_dump(by_alias=True)
    rendered = template.render(raw)
    return type(step.params).model_validate(rendered)


class BrowserSession:
    """复用 Playwright 与浏览器实例；每个流程仍新建独立 context。

    使用 ``--workers`` 并行时不要复用：sync Playwright 不是线程安全的，
    进程池里每个进程各自持有自己的 BrowserSession。
    """

    def __init__(
        self,
        browser_name: str,
        *,
        headless: bool,
        slow_mo: int,
        test_id_attribute: str,
        playwright: Any | None = None,
    ) -> None:
        self.browser_name = browser_name
        self.headless = headless
        self.test_id_attribute = test_id_attribute
        if playwright is None:
            self._owns_manager = True
            self._manager = sync_playwright()
            self.playwright = self._manager.start()
        else:
            # 复用外部 playwright（测试场景），关闭时只关自己的 browser
            self._owns_manager = False
            self._manager = None
            self.playwright = playwright
        self.playwright.selectors.set_test_id_attribute(test_id_attribute)
        browser_type = getattr(self.playwright, browser_name, None)
        if browser_type is None:
            self.close()
            raise StepFailure(f"不支持的浏览器: {browser_name}")
        try:
            self.browser = browser_type.launch(headless=headless, slow_mo=slow_mo)
        except Exception:
            self.playwright.stop()
            raise

    def new_context(self, **kwargs: Any):  # type: ignore[no-untyped-def]
        return self.browser.new_context(**kwargs)

    def close(self) -> None:
        try:
            self.browser.close()
        except Exception:
            pass
        if self._owns_manager:
            try:
                self.playwright.stop()
            except Exception:
                pass


class FlowRunner:
    def __init__(
        self,
        project_root: Path,
        env_config: EnvConfig,
        options: RunOptions,
        console: Console | None = None,
        *,
        session: BrowserSession | None = None,
    ) -> None:
        self.project_root = project_root
        self.env = env_config
        self.options = options
        self.console = console or Console()
        self.session = session

    # ---- 浏览器 ----
    def _new_context(self, session: BrowserSession, flow: Flow, warnings: list[str]):  # type: ignore[no-untyped-def]
        kwargs: dict[str, Any] = {
            "viewport": self.env.browser.viewport_dict(),
            "locale": self.env.browser.locale,
        }
        state_value = flow.storage_state or self.env.storage_state
        if state_value:
            state_path = _resolve_path(state_value, self.project_root)
            if state_path.exists():
                kwargs["storage_state"] = str(state_path)
            else:
                warnings.append(f"storage_state 文件不存在，已忽略: {state_path}")
        return session.new_context(**kwargs)

    def _save_storage(self, context, flow: Flow, warnings: list[str]) -> None:  # type: ignore[no-untyped-def]
        value = flow.save_storage_state or self.env.save_storage_state
        if not value:
            return
        path = _resolve_path(value, self.project_root)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            context.storage_state(path=str(path))
            self.console.line(self.console.dim(f"  已保存登录态: {path}"))
        except Exception as exc:
            warnings.append(f"保存 storage_state 失败: {exc}")

    # ---- 单步 ----
    def _classify(self, exc: Exception, redactor: Redactor) -> tuple[bool, str, str]:
        """返回 (是否可重试, 摘要错误, 完整错误详情)。"""
        detail = getattr(exc, "detail", None) or traceback.format_exc()
        if isinstance(exc, (StepTimeout, PlaywrightTimeoutError)):
            return True, redactor.text(f"超时: {_short_error(exc)}"), redactor.text(detail)
        if isinstance(exc, (StepAssertion, StepFailure, StepAmbiguity, LocatorInvalid)):
            return False, redactor.text(_short_error(exc)), redactor.text(detail)
        if isinstance(exc, PlaywrightError):
            return (
                False,
                redactor.text(f"Playwright 错误: {_short_error(exc)}"),
                redactor.text(detail),
            )
        return (
            False,
            redactor.text(f"{type(exc).__name__}: {_short_error(exc)}"),
            redactor.text(detail),
        )

    def _capture_auto_shot(
        self, page: Page, evidence: Evidence, step: Step, shots: list
    ) -> None:
        policy = self.options.shots
        if step.action == "screenshot":
            return
        if policy == "every" or (policy == "key" and step.key):
            shots.append(evidence.shot(page, step.title))

    def _run_step(
        self,
        index: int,
        total: int,
        step: Step,
        flow: Flow,
        page: Page,
        evidence: Evidence,
        template: TemplateContext,
        redactor: Redactor,
        remaining_s: float,
        *,
        label: str | None = None,
        display_index: int | None = None,
        page_callback: Callable[[Page], None] | None = None,
    ) -> StepResult:
        label = label or step.title
        action_label = self._label(step.action)
        self.console.begin_step(display_index or index, total, step.action, label)

        step_budget = min(step.timeout or flow.default_step_timeout, remaining_s)
        step_deadline = monotonic() + step_budget
        retries = step.retries if step.retries is not None else flow.retries
        module = registry.get(step.action)
        retry_safe = bool(getattr(module, "RETRY_SAFE", False))
        retry_enabled = (
            step.retry_on_timeout if step.retry_on_timeout is not None else retry_safe
        )

        started = monotonic()
        status = "passed"
        error: str | None = None
        error_detail: str | None = None
        attempts = 0
        logs: list[str] = []
        warnings: list[str] = []
        strategies: list[str] = []
        targets: list[str] = []
        shots: list = []
        failure = None

        rendered_step: Step | None = None
        try:
            rendered_step = step.model_copy(
                update={"params": _render_params(step, template)}
            )
        except (TemplateError, ValidationError, ConfigError) as exc:
            status = "failed"
            error = redactor.text(f"参数渲染失败: {exc}")
            error_detail = redactor.text(traceback.format_exc())

        # 记录最后一次执行的上下文：证据采集需要动作后的当前页面（多标签切换）
        last_ctx: StepContext | None = None
        if rendered_step is not None:
            for attempt in range(1, retries + 2):
                left = step_deadline - monotonic()
                if left <= 0.05:
                    status = "failed"
                    error = f"步骤超时（预算已用尽，{step_budget:.1f}s）"
                    break
                attempts = attempt
                timeout_ms = max(int(left * 1000), 100)
                ctx = StepContext(
                    page=page,
                    env=template.data["env"],
                    template=template,
                    evidence=evidence,
                    project_root=self.project_root,
                    timeout_ms=timeout_ms,
                    step=rendered_step,
                    redactor=redactor,
                    page_callback=page_callback,
                )
                last_ctx = ctx
                try:
                    registry.run(rendered_step, ctx)
                    logs.extend(ctx.logs)
                    shots.extend(ctx.shots)
                    warnings.extend(item for item in ctx.warnings if item not in warnings)
                    strategies.extend(ctx.strategies)
                    targets.extend(ctx.targets)
                    status = "passed"
                    error = None
                    error_detail = None
                    break
                except Exception as exc:  # noqa: BLE001 - 统一归类
                    logs.extend(ctx.logs)
                    shots.extend(ctx.shots)
                    warnings.extend(item for item in ctx.warnings if item not in warnings)
                    strategies.extend(ctx.strategies)
                    targets.extend(ctx.targets)
                    retryable, message, detail = self._classify(exc, redactor)
                    if (
                        retryable
                        and retry_enabled
                        and attempt <= retries
                        and step_deadline - monotonic() > 0.05
                    ):
                        logs.append(f"第 {attempt} 次尝试超时，准备重试: {message}")
                        continue
                    if retryable and not retry_enabled:
                        logs.append(
                            "动作默认不允许超时重试；如确认无副作用，"
                            "可在步骤上设置 retry_on_timeout: true"
                        )
                    status = "failed"
                    error = message
                    error_detail = detail
                    break

        if status == "failed" and step.optional:
            status = "warn"

        evidence_page = last_ctx.page if last_ctx is not None else page
        if status == "passed":
            try:
                # 多标签动作可能已切换页面，证据应采集自动作后的当前页面
                self._capture_auto_shot(evidence_page, evidence, step, shots)
            except Exception as exc:
                logs.append(f"自动截图失败: {exc}")
        elif status in ("failed", "warn"):
            try:
                failure = evidence.capture_failure(evidence_page, label, index)
                if failure.viewport:
                    shots.append(failure.viewport)
                if failure.full_page:
                    shots.append(failure.full_page)
            except Exception as exc:
                logs.append(f"失败现场采集失败: {exc}")

        for message in warnings:
            self.console.warn(message)

        duration = monotonic() - started
        result = StepResult(
            index=index,
            action=step.action,
            action_label=action_label,
            name=label,
            status=status,
            duration=duration,
            attempts=attempts,
            error=error,
            error_detail=error_detail,
            logs=logs,
            warnings=warnings,
            strategies=strategies,
            targets=targets,
            shots=shots,
            failure=failure,
        )

        if status == "passed":
            self.console.step_ok(duration, attempts)
        elif status == "warn":
            self.console.step_warn(duration, _short_error(error or ""))
        else:
            self.console.step_fail(duration, _short_error(error or ""))
        return result

    def _label(self, action: str) -> str:
        try:
            return str(getattr(registry.get(action), "LABEL", action))
        except Exception:
            return action

    def _skip_result(
        self, index: int, step: Step, reason: str, total: int = 0
    ) -> StepResult:
        self.console.step_skip(index, total, step.action, step.title)
        return StepResult(
            index=index,
            action=step.action,
            action_label=self._label(step.action),
            name=step.title,
            status="skipped",
            attempts=0,
            logs=[reason],
        )

    def _append_skipped(self, flow: Flow, results: list[StepResult], reason: str) -> None:
        total = len(flow.steps)
        done_indexes = {result.index for result in results}
        for index, step in enumerate(flow.steps, start=1):
            if index in done_indexes:
                continue
            self.console.step_skip(index, total, step.action, step.title)
            results.append(
                StepResult(
                    index=index,
                    action=step.action,
                    action_label=self._label(step.action),
                    name=step.title,
                    status="skipped",
                    attempts=0,
                    logs=[reason],
                )
            )

    # ---- 条件与循环 ----
    def _when_holds(
        self, when: Any, template: TemplateContext, page: Page
    ) -> tuple[bool, str]:
        if when.var is not None:
            exists = template.has(when.var)
            value = template.lookup(when.var) if exists else None
            if when.exists is not None and exists != when.exists:
                return False, f"变量 {when.var} {'存在' if exists else '不存在'}"
            if not exists and when.exists is None:
                return False, f"变量 {when.var} 不存在"
            if when.equals is not None and value != template.render(when.equals):
                return False, f"变量 {when.var} 不等于期望值"
            if when.not_equals is not None and value == template.render(when.not_equals):
                return False, f"变量 {when.var} 等于排除值"
            if when.contains is not None and str(when.contains) not in str(value):
                return False, f"变量 {when.var} 不包含 {when.contains!r}"
            if when.truthy is not None and bool(value) != when.truthy:
                return (
                    False,
                    f"变量 {when.var} 真假值为 {bool(value)}，期望 {when.truthy}",
                )
        if when.url_contains:
            expected = str(template.render(when.url_contains))
            if expected not in page.url:
                return False, f"当前 URL 不包含 {expected!r}"
        if when.visible is not None or when.hidden is not None:
            from .locator import resolve

            target = when.visible if when.visible is not None else when.hidden
            visible = True
            try:
                resolve(page, target, 600)
            except Exception:
                visible = False
            if when.visible is not None and not visible:
                return False, "期望元素可见但未找到"
            if when.hidden is not None and visible:
                return False, "期望元素隐藏但实际可见"
        return True, "条件满足"

    def _foreach_items(
        self, step: Step, template: TemplateContext
    ) -> list[Any] | None:
        raw = step.foreach
        if raw is None:
            return None
        if isinstance(raw, str):
            if "{{" in raw:
                value = template.render(raw)
            elif template.has(raw):
                value = template.lookup(raw)
            else:
                value = template.render("{{" + raw + "}}")
        else:
            value = template.render(raw)
        if value is None:
            return []
        if isinstance(value, dict):
            return list(value.values())
        if isinstance(value, (list, tuple)):
            return list(value)
        return [value]

    # ---- 整条流程 ----
    def run(
        self,
        flow: Flow,
        run_dir: Path,
        *,
        data: dict[str, Any] | None = None,
        data_index: int | None = None,
        data_total: int | None = None,
        name: str | None = None,
    ) -> FlowResult:
        started_at = datetime.now()
        started = monotonic()
        env_values = self.env.template_values()
        redactor = self.env.redactor()
        evidence = Evidence(
            run_dir,
            self.options.shots,
            redactor,
            capture_dom=self.options.capture_dom,
        )
        template = TemplateContext(
            {"env": env_values, "vars": {}, "data": data or {}}
        )
        results: list[StepResult] = []
        warnings: list[str] = []
        error: str | None = None
        error_detail: str | None = None
        trace_path: Path | None = None
        failed = False
        budget = self.options.timeout or flow.timeout
        browser_name = self.options.browser or flow.browser
        display_name = name or flow.name
        if data_index is not None and data_total:
            display_name = f"{display_name} [#{data_index}/{data_total}]"

        result = FlowResult(
            name=display_name,
            description=flow.description,
            status="running",
            started_at=started_at,
            duration=0.0,
            env=self.env.name,
            base_url=env_values.get("base_url") or "",
            headed=self.options.headed,
            shots_policy=self.options.shots,
            browser=browser_name,
            steps=results,
            console_errors=evidence.console_errors,
            warnings=warnings,
            run_dir=run_dir,
        )

        def persist() -> None:
            result.duration = monotonic() - started
            try:
                write_result(result)
            except OSError as exc:
                warnings.append(f"写入 result.json 失败: {exc}")

        persist()

        owned_session: BrowserSession | None = None
        session = self.session
        context = None
        try:
            if session is None:
                owned_session = BrowserSession(
                    browser_name,
                    headless=not self.options.headed,
                    slow_mo=self.env.browser.slow_mo,
                    test_id_attribute=self.env.browser.test_id_attribute,
                )
                session = owned_session

            context = self._new_context(session, flow, warnings)
            tracing = False
            page = context.new_page()
            evidence.bind_console(page)
            # 多标签动作通过 use_page 切换当前页面；后续步骤、when 条件与证据都跟随它
            current: dict[str, Page] = {"page": page}
            bound_pages: set[Page] = {page}

            def switch_page(new_page: Page) -> None:
                if new_page not in bound_pages:
                    evidence.bind_console(new_page)
                    bound_pages.add(new_page)
                current["page"] = new_page

            if self.options.trace:
                context.tracing.start(screenshots=True, snapshots=True, sources=True)
                tracing = True

            deadline = started + budget
            total_steps = len(flow.steps)
            for step_index, step in enumerate(flow.steps, start=1):
                remaining = deadline - monotonic()
                if remaining <= 0.1:
                    error = f"整场超时（{budget:.0f}s）"
                    failed = True
                    break

                if step.when is not None:
                    try:
                        allowed, reason = self._when_holds(
                            step.when, template, current["page"]
                        )
                    except Exception as exc:
                        allowed, reason = False, f"when 条件求值失败: {exc}"
                    if not allowed:
                        results.append(
                            self._skip_result(
                                step_index,
                                step,
                                f"when 未满足：{reason}",
                                total_steps,
                            )
                        )
                        persist()
                        continue

                try:
                    items = self._foreach_items(step, template)
                except Exception as exc:
                    results.append(
                        StepResult(
                            index=step_index,
                            action=step.action,
                            action_label=self._label(step.action),
                            name=step.title,
                            status="failed",
                            error=redactor.text(f"foreach 展开失败: {exc}"),
                            error_detail=redactor.text(traceback.format_exc()),
                        )
                    )
                    failed = True
                    error = results[-1].error
                    error_detail = results[-1].error_detail
                    persist()
                    break

                iterations = items if items is not None else [None]
                if items is not None and not items:
                    results.append(
                        self._skip_result(step_index, step, "foreach 数据为空，已跳过")
                    )
                    persist()
                    continue

                iteration_failed = False
                for iteration, item in enumerate(iterations, start=1):
                    label = step.title
                    if len(iterations) > 1:
                        label = f"{step.title}（{iteration}/{len(iterations)}）"
                    if item is not None:
                        template.set_var(step.foreach_as, item)
                    try:
                        step_result = self._run_step(
                            step_index,
                            total_steps,
                            step,
                            flow,
                            current["page"],
                            evidence,
                            template,
                            redactor,
                            deadline - monotonic(),
                            label=label,
                            display_index=step_index,
                            page_callback=switch_page,
                        )
                    finally:
                        if item is not None:
                            template.unset_var(step.foreach_as)
                    results.append(step_result)
                    persist()
                    if step_result.status == "failed":
                        failed = True
                        error = step_result.error
                        error_detail = step_result.error_detail
                        iteration_failed = True
                        break
                if iteration_failed:
                    break

            if not failed:
                self._save_storage(context, flow, warnings)

            if tracing:
                trace_path = run_dir / "trace.zip"
                try:
                    context.tracing.stop(path=str(trace_path))
                except Exception as exc:
                    warnings.append(f"保存 trace 失败: {exc}")
                    trace_path = None
        except Exception as exc:
            failed = True
            error = redactor.text(f"{type(exc).__name__}: {_short_error(exc)}")
            error_detail = redactor.text(traceback.format_exc())
        finally:
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
            if owned_session is not None:
                owned_session.close()

        self._append_skipped(flow, results, "因前序失败未执行")
        evidence.write_console()

        result.status = "failed" if failed else "passed"
        result.duration = monotonic() - started
        result.trace_path = trace_path
        result.error = error
        result.error_detail = error_detail
        persist()
        return result
