"""sop 命令行入口。"""

from __future__ import annotations

import argparse
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Any

from playwright.sync_api import Error as PlaywrightError

from core import __version__
from core.config import EnvConfig, load_env_config
from core.console import Console
from core.data import load_data
from core.engine import BrowserSession, FlowRunner, RunOptions
from core.errors import ConfigError, FlowError, SopError
from core.evidence import make_run_dir
from core.locate import LocateOptions, locate, target_yaml
from core.models import Flow, load_flow, validate_flow
from core.recorder import RecordOptions, Recorder, default_output
from core.report import EMBED_MODES, LANGS, report_title, write_index, write_report
from core.redact import slugify
from core.result import (
    FlowResult,
    load_result,
    load_results,
    make_failed_result,
    write_result,
)


def _find_project_root(target: Path) -> Path:
    start = target.resolve()
    if start.is_file():
        start = start.parent
    for candidate in [start, *start.parents]:
        if (
            (candidate / "configs").is_dir()
            or (candidate / "flows").is_dir()
            or (candidate / "templates").is_dir()
        ):
            return candidate
    return Path.cwd().resolve()


def _collect_flows(target: Path) -> tuple[list[Path], bool]:
    if target.is_dir():
        files = sorted(
            path
            for path in target.iterdir()
            if path.is_file() and path.suffix.lower() in {".yaml", ".yml"}
        )
        if not files:
            raise FlowError(f"目录中没有 YAML 流程: {target}")
        return files, True
    if target.is_file():
        return [target], False
    raise FlowError(f"流程路径不存在: {target}")


class EnvLoader:
    def __init__(self, project_root: Path, console: Console) -> None:
        self.project_root = project_root
        self.console = console
        self._cache: dict[str, EnvConfig] = {}
        self._warned: set[str] = set()

    def path_for(self, name: str) -> Path:
        return self.project_root / "configs" / f"env.{name}.yaml"

    def get(self, name: str) -> EnvConfig:
        if name in self._cache:
            return self._cache[name]
        path = self.path_for(name)
        if not path.exists():
            if name not in self._warned:
                self.console.warn(
                    f"未找到 {path}，本次不提供任何 env 变量（流程里的 {{{{env.*}}}} 会解析失败）"
                )
                self._warned.add(name)
            config = EnvConfig(name=name)
        else:
            config = load_env_config(path, env_name=name)
        self._cache[name] = config
        return config


def _flow_env_name(flow: Flow, override: str | None) -> str:
    return override or flow.env or "dev"


def _uses_env(step) -> bool:  # type: ignore[no-untyped-def]
    def walk(value: Any) -> bool:
        if isinstance(value, str):
            return "{{" in value and "env." in value
        if isinstance(value, dict):
            return any(walk(item) for item in value.values())
        if isinstance(value, list):
            return any(walk(item) for item in value)
        return False

    return walk(step.params.model_dump(by_alias=True))


def _print_step_plan(flow: Flow, console: Console) -> None:
    console.line(
        f"  流程 {flow.name} — {len(flow.steps)} 步，预算 {flow.timeout:.0f}s，"
        f"重试 {flow.retries} 次"
        + ("，只读（可并行）" if flow.readonly else "")
    )
    for index, step in enumerate(flow.steps, start=1):
        marker = " [key]" if step.key else ""
        optional = " [optional]" if step.optional else ""
        when = " [when]" if step.when is not None else ""
        foreach = " [foreach]" if step.foreach is not None else ""
        console.line(
            f"    {index:>2}. {step.action:<10} {step.title}{marker}{optional}{when}{foreach}"
        )


def _dry_run(
    paths: list[Path], args: argparse.Namespace, project_root: Path, console: Console
) -> int:
    env_loader = EnvLoader(project_root, console)
    errors = 0
    total_steps = 0
    data_rows: list[dict[str, Any]] | None = None
    if args.data:
        data_rows = load_data(Path(args.data))
        if not data_rows:
            console.error(f"数据文件没有数据行: {args.data}")
            return 2

    console.header(f"sop dry-run · 共 {len(paths)} 个流程文件 · 只校验，不启动浏览器")
    if data_rows is not None:
        console.line(f"数据驱动：{args.data}，共 {len(data_rows)} 行")
    console.line()

    for path in paths:
        try:
            flow = load_flow(path, project_root)
        except FlowError as exc:
            console.error(f"{path}\n{exc}")
            errors += 1
            continue

        env_name = _flow_env_name(flow, args.env)
        total_steps += len(flow.steps)
        console.line(f"• {path}")
        try:
            env_loader.get(env_name)
        except ConfigError as exc:
            console.error(str(exc))
            errors += 1
            continue

        config_path = env_loader.path_for(env_name)
        if not config_path.exists() and any(_uses_env(step) for step in flow.steps):
            console.error(f"{path} 使用了 {{{{env.*}}}}，但缺少 {config_path}")
            errors += 1
            continue

        _print_step_plan(flow, console)
        if flow.requires:
            console.line(
                f"  依赖: {', '.join(flow.requires)}（单独执行前请确认已运行）"
            )
        if flow.storage_state:
            state = Path(flow.storage_state)
            state = state if state.is_absolute() else project_root / state
            if not state.exists():
                console.warn(f"storage_state 文件尚不存在（运行时会被忽略）: {state}")

        problems = validate_flow(flow, project_root)
        for problem in problems:
            console.error(problem)
        if problems:
            errors += len(problems)
        else:
            console.line(console.green("  ✔ 语法、定位描述、脚本/文件引用校验通过"))
        console.line()

    if errors:
        console.error(f"dry-run 失败：{errors} 个问题")
        return 2
    console.line(console.green(f"✔ dry-run 通过：{len(paths)} 个流程，{total_steps} 步"))
    return 0


def _conclusion(result: FlowResult, console: Console) -> str:
    stats = result.stats
    duration = f"{result.duration:.1f}s"
    if result.ok:
        text = f"✔ {result.name} {stats['passed']} 步全过 用时 {duration}"
        if stats["warn"]:
            text += f"（{stats['warn']} 步警告）"
        if stats["skipped"]:
            text += f"，跳过 {stats['skipped']} 步"
        return console.green(text)
    if not result.steps:
        return console.red(f"✘ {result.name} 执行失败：{result.error or '未知错误'} 用时 {duration}")
    reason = result.error or "存在失败步骤"
    failed_step = next((s for s in result.steps if s.status == "failed"), None)
    position = f"第 {failed_step.index} 步「{failed_step.name}」" if failed_step else reason
    return console.red(
        f"✘ {result.name} {stats['passed']}/{stats['total']} 步通过，{position}失败 用时 {duration}"
    )


def _order_by_requires(
    entries: list[tuple[Path, Flow]], console: Console
) -> list[tuple[Path, Flow]]:
    """把声明了 requires 的流程排在依赖之后；缺失依赖只告警，循环依赖报错。"""
    by_name: dict[str, tuple[Path, Flow]] = {}
    for path, flow in entries:
        if flow.name in by_name:
            raise FlowError(f"流程名重复: {flow.name}（{path}）")
        by_name[flow.name] = (path, flow)

    ordered: list[tuple[Path, Flow]] = []
    state: dict[str, int] = {}
    missing_warned: set[str] = set()

    def visit(name: str, chain: list[str]) -> None:
        if state.get(name) == 1:
            cycle = " -> ".join([*chain, name])
            raise FlowError(f"requires 存在循环依赖: {cycle}")
        if state.get(name) == 2:
            return
        path, flow = by_name[name]
        state[name] = 1
        for dependency in flow.requires:
            if dependency not in by_name:
                if dependency not in missing_warned:
                    console.warn(
                        f"{flow.name} 声明依赖 {dependency}，但本次执行列表中没有它"
                    )
                    missing_warned.add(dependency)
                continue
            visit(dependency, [*chain, name])
        state[name] = 2
        ordered.append((path, flow))

    for _, flow in entries:
        visit(flow.name, [])
    return ordered


class _SessionPool:
    """串行批量执行时按 (浏览器, 模式, testid 属性) 复用 browser。"""

    def __init__(self, options: RunOptions) -> None:
        self.options = options
        self._sessions: dict[tuple[Any, ...], BrowserSession] = {}

    def get(self, flow: Flow, env: EnvConfig) -> BrowserSession:
        browser = self.options.browser or flow.browser
        key = (
            browser,
            self.options.headed,
            env.browser.slow_mo,
            env.browser.test_id_attribute,
        )
        session = self._sessions.get(key)
        if session is None:
            session = BrowserSession(
                browser,
                headless=not self.options.headed,
                slow_mo=env.browser.slow_mo,
                test_id_attribute=env.browser.test_id_attribute,
            )
            self._sessions[key] = session
        return session

    def close(self) -> None:
        for session in self._sessions.values():
            session.close()
        self._sessions.clear()


def _first_free_dir(path: Path) -> Path:
    if not path.exists():
        return path
    index = 2
    while True:
        candidate = path.with_name(f"{path.name}-{index}")
        if not candidate.exists():
            return candidate
        index += 1


def _parallel_worker(payload: dict[str, Any]) -> str:
    """进程池 worker：独立加载流程 / 环境并执行，结果写入 result.json。"""
    project_root = Path(payload["project_root"])
    run_dir = Path(payload["run_dir"])
    env_name = payload["env_name"]
    console = Console()
    options = RunOptions(**payload["options"])
    try:
        flow = load_flow(Path(payload["flow_path"]), project_root)
        env_path = project_root / "configs" / f"env.{env_name}.yaml"
        env = (
            load_env_config(env_path, env_name=env_name)
            if env_path.exists()
            else EnvConfig(name=env_name)
        )
        runner = FlowRunner(project_root, env, options, console)
        runner.run(
            flow,
            run_dir,
            data=payload.get("data"),
            data_index=payload.get("data_index"),
            data_total=payload.get("data_total"),
        )
    except Exception as exc:  # noqa: BLE001 - 单条失败不能拖垮整个进程池
        run_dir.mkdir(parents=True, exist_ok=True)
        result = make_failed_result(
            payload.get("name") or Path(payload["flow_path"]).stem,
            f"{type(exc).__name__}: {exc}",
            run_dir,
            env=env_name,
        )
        write_result(result)
    return str(run_dir)


def _build_plan(
    paths: list[Path],
    batch: bool,
    args: argparse.Namespace,
    project_root: Path,
    console: Console,
    rows: list[dict[str, Any] | None],
    batch_dir: Path | None,
    runs_dir: Path,
) -> list[dict[str, Any]]:
    loaded: list[tuple[Path, Flow]] = []
    failures: list[tuple[Path, str]] = []
    for path in paths:
        try:
            loaded.append((path, load_flow(path, project_root)))
        except (FlowError, ConfigError) as exc:
            failures.append((path, str(exc)))

    if len(loaded) > 1:
        try:
            loaded = _order_by_requires(loaded, console)
        except FlowError as exc:
            console.warn(f"流程排序失败，按文件名顺序执行: {exc}")

    plan: list[dict[str, Any]] = []
    has_data = bool(args.data)
    for index, (path, flow) in enumerate(loaded, start=1):
        env_name = _flow_env_name(flow, args.env)
        data_dir: Path | None = None
        if batch and batch_dir is not None:
            flow_base = _first_free_dir(batch_dir / f"{index:02d}_{slugify(flow.name)}")
        elif has_data:
            data_dir = _first_free_dir(runs_dir / f"{_stamp()}_{slugify(flow.name)}-data")
            flow_base = data_dir
        else:
            flow_base = _first_free_dir(runs_dir / f"{_stamp()}_{slugify(flow.name)}")

        for row_index, row in enumerate(rows, start=1):
            if has_data:
                flow_base.mkdir(parents=True, exist_ok=True)
                run_dir = flow_base / f"row-{row_index:02d}"
            else:
                run_dir = flow_base
            plan.append(
                {
                    "kind": "run",
                    "path": path,
                    "flow": flow,
                    "env_name": env_name,
                    "run_dir": run_dir,
                    "data": row,
                    "data_index": row_index if has_data else None,
                    "data_total": len(rows) if has_data else None,
                    "data_dir": data_dir,
                    "report_dir": batch_dir or data_dir,
                }
            )

    for index, (path, error) in enumerate(failures, start=len(plan) + 1):
        if batch and batch_dir is not None:
            run_dir = _first_free_dir(
                batch_dir / f"{index:02d}_{slugify(path.stem)}-load-error"
            )
        else:
            run_dir = _first_free_dir(runs_dir / f"{_stamp()}_{slugify(path.stem)}-load-error")
        plan.append(
            {
                "kind": "error",
                "path": path,
                "error": error,
                "name": path.stem,
                "run_dir": run_dir,
                "data_dir": None,
                "report_dir": batch_dir,
            }
        )
    return plan


def _stamp() -> str:
    import time

    return time.strftime("%Y%m%d-%H%M%S")


def _run_error_item(
    item: dict[str, Any], args: argparse.Namespace
) -> FlowResult:
    run_dir: Path = item["run_dir"]
    run_dir.mkdir(parents=True, exist_ok=True)
    result = make_failed_result(
        item["name"],
        item["error"],
        run_dir,
        browser=args.browser or "chromium",
    )
    write_result(result)
    return result


def _run_serial_item(
    item: dict[str, Any],
    env_loader: EnvLoader,
    options: RunOptions,
    pool: _SessionPool,
    project_root: Path,
    console: Console,
) -> FlowResult:
    flow: Flow = item["flow"]
    run_dir: Path = item["run_dir"]
    run_dir.mkdir(parents=True, exist_ok=True)
    env_name = item["env_name"]
    console.header(
        f"▶ {flow.name}"
        + (f"（{flow.description}）" if flow.description else "")
        + f"  · {options.browser or flow.browser} · {len(flow.steps)} 步"
    )
    try:
        env = env_loader.get(env_name)
        session = pool.get(flow, env)
        runner = FlowRunner(project_root, env, options, console, session=session)
        result = runner.run(
            flow,
            run_dir,
            data=item["data"],
            data_index=item["data_index"],
            data_total=item["data_total"],
        )
    except ConfigError as exc:
        result = make_failed_result(
            flow.name, str(exc), run_dir, env=env_name, browser=options.browser or flow.browser
        )
        write_result(result)
    except SopError as exc:
        result = make_failed_result(
            flow.name, str(exc), run_dir, env=env_name, browser=options.browser or flow.browser
        )
        write_result(result)
    console.line()
    return result


def _is_parallel_ready(item: dict[str, Any]) -> bool:
    if item["kind"] != "run":
        return False
    flow: Flow = item["flow"]
    return (
        flow.readonly
        and not flow.requires
        and not flow.save_storage_state
    )


def _run(
    paths: list[Path],
    batch: bool,
    args: argparse.Namespace,
    project_root: Path,
    console: Console,
) -> int:
    env_loader = EnvLoader(project_root, console)
    runs_dir = project_root / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, Any] | None] = [None]
    if args.data:
        rows = list(load_data(Path(args.data)))
        if not rows:
            raise FlowError(f"数据文件没有数据行: {args.data}")

    batch_dir: Path | None = None
    if batch:
        batch_dir = make_run_dir(runs_dir, "batch")
        console.header(
            f"sop batch · {len(paths)} 个流程 · env={args.env or '按流程'} · shots={args.shots}"
            f" · {'headed' if args.headed else 'headless'}{' · trace' if args.trace else ''}"
            + (f" · data={args.data}({len(rows)} 行)" if args.data else "")
        )
    else:
        env_hint = args.env or "按流程"
        console.header(
            f"sop run · env={env_hint} · shots={args.shots}"
            f" · {'headed' if args.headed else 'headless'}{' · trace' if args.trace else ''}"
            + (f" · data={args.data}({len(rows)} 行)" if args.data else "")
        )
    console.line()

    options = RunOptions(
        headed=args.headed,
        shots=args.shots,
        trace=args.trace,
        browser=args.browser,
        timeout=args.timeout,
        capture_dom=not args.no_dom,
    )
    workers = max(1, int(args.workers or 1))
    if args.stop_on_failure:
        workers = 1

    plan = _build_plan(
        paths, batch, args, project_root, console, rows, batch_dir, runs_dir
    )
    slots: list[FlowResult | None] = [None] * len(plan)
    pool = _SessionPool(options)

    try:
        parallel_indexes = [
            index
            for index, item in enumerate(plan)
            if workers > 1 and _is_parallel_ready(item)
        ]
        if parallel_indexes:
            console.line(
                f"并行执行 {len(parallel_indexes)} 条只读流程（workers={workers}）"
            )
            payloads = []
            for index in parallel_indexes:
                item = plan[index]
                payloads.append(
                    {
                        "project_root": str(project_root),
                        "flow_path": str(item["path"]),
                        "run_dir": str(item["run_dir"]),
                        "env_name": item["env_name"],
                        "options": asdict(options),
                        "data": item["data"],
                        "data_index": item["data_index"],
                        "data_total": item["data_total"],
                        "name": item["flow"].name,
                    }
                )
            with ProcessPoolExecutor(max_workers=workers) as executor:
                futures = [
                    (index, executor.submit(_parallel_worker, payload))
                    for index, payload in zip(parallel_indexes, payloads)
                ]
                for index, future in futures:
                    item = plan[index]
                    try:
                        run_dir = Path(future.result())
                        slots[index] = load_result(run_dir / "result.json")
                    except Exception as exc:  # noqa: BLE001 - 并行隔离
                        item["kind"] = "error"
                        item["error"] = f"并行执行失败: {exc}"
                        item["name"] = item["flow"].name
                        slots[index] = _run_error_item(item, args)

        for index, item in enumerate(plan):
            if slots[index] is not None:
                continue
            if item["kind"] == "error":
                slots[index] = _run_error_item(item, args)
                continue
            slots[index] = _run_serial_item(
                item, env_loader, options, pool, project_root, console
            )
            if slots[index] is not None and not slots[index].ok and args.stop_on_failure:
                console.warn("--stop-on-failure：后续流程不再执行")
                break
    finally:
        pool.close()

    results = [result for result in slots if result is not None]
    if not results:
        console.error("没有任何流程执行")
        return 2

    report_dir = batch_dir or results[0].run_dir
    if not batch:
        data_dirs = [item.get("data_dir") for item in plan if item.get("data_dir")]
        if data_dirs:
            report_dir = data_dirs[0]
    report_path = write_report(
        results,
        report_dir / "report.html",
        project_root,
        title=report_title(
            args.lang,
            None if (batch or len(results) > 1) else results[0].name,
        ),
        embed=args.embed,
        lang=args.lang,
    )
    write_index(runs_dir, project_root, lang=args.lang)

    console.header("执行结论")
    for result in results:
        console.line(_conclusion(result, console))
    if batch or len(results) > 1:
        steps_passed = sum(r.stats["passed"] for r in results)
        steps_total = sum(r.stats["total"] for r in results)
        total_duration = sum(r.duration for r in results)
        flows_passed = sum(1 for r in results if r.ok)
        summary = (
            f"总计 {flows_passed}/{len(results)} 个流程通过，"
            f"{steps_passed}/{steps_total} 步通过，用时 {total_duration:.1f}s"
        )
        console.line((console.green if flows_passed == len(results) else console.red)(summary))
    console.line()
    console.line(f"报告: {report_path}")
    console.line(f"历史: {runs_dir / 'index.html'}")

    return 0 if all(result.ok for result in results) else 1


def _latest_run(project_root: Path) -> Path:
    runs_dir = project_root / "runs"
    if not runs_dir.is_dir():
        raise FlowError(f"没有运行目录: {runs_dir}")
    candidates = sorted(
        (path for path in runs_dir.iterdir() if path.is_dir()),
        key=lambda path: path.name,
        reverse=True,
    )
    for candidate in candidates:
        if (candidate / "result.json").exists():
            return candidate
        if any((child / "result.json").exists() for child in candidate.iterdir() if child.is_dir()):
            return candidate
    raise FlowError(f"没有找到 result.json: {runs_dir}")


def _report(args: argparse.Namespace, console: Console) -> int:
    project_root = _find_project_root(Path.cwd())
    if args.latest:
        target = _latest_run(project_root)
    elif args.path:
        target = Path(args.path)
    else:
        console.error("sop report 需要 <run_dir> 或 --latest")
        return 2

    results = load_results(target)
    if not results:
        console.error(f"没有可重建的结果: {target}")
        return 2
    report_dir = target if target.is_dir() else target.parent
    report_path = write_report(
        results,
        report_dir / "report.html",
        project_root,
        title=report_title(
            args.lang, None if len(results) > 1 else results[0].name
        ),
        embed=args.embed,
        lang=args.lang,
    )
    write_index(project_root / "runs", project_root, lang=args.lang)
    console.line(f"已重建 {len(results)} 条流程结果")
    console.line(f"报告: {report_path}")
    return 0 if all(result.ok for result in results) else 1


def _locate(args: argparse.Namespace, console: Console) -> int:
    project_root = _find_project_root(Path.cwd())
    env_loader = EnvLoader(project_root, console)
    env = env_loader.get(args.env)
    options = LocateOptions(
        url=args.url,
        browser=args.browser or "chromium",
        storage_state=args.storage_state,
        headless=args.headless,
    )
    try:
        target = locate(options, project_root, env, console)
    except PlaywrightError as exc:
        console.error(f"定位失败: {exc}")
        return 2
    console.line()
    console.line("可粘贴进流程 YAML 的定位：")
    console.line(target_yaml(target))
    return 0


def _clean(args: argparse.Namespace, console: Console) -> int:
    project_root = _find_project_root(Path.cwd())
    runs_dir = project_root / "runs"
    if not runs_dir.is_dir():
        console.line("没有 runs 目录，无需清理")
        return 0
    keep = max(int(args.keep), 0)
    dirs = sorted(
        (path for path in runs_dir.iterdir() if path.is_dir()),
        key=lambda path: path.name,
        reverse=True,
    )
    removed = dirs[keep:]
    for path in removed:
        shutil.rmtree(path, ignore_errors=True)
    write_index(runs_dir, project_root, lang=args.lang)
    console.line(f"已清理 {len(removed)} 个运行目录，保留最近 {keep} 个")
    return 0


def _record(args: argparse.Namespace, console: Console) -> int:
    project_root = _find_project_root(Path.cwd())
    env_loader = EnvLoader(project_root, console)
    env_config = env_loader.get(args.env)

    out = Path(args.out) if args.out else default_output(project_root)
    options = RecordOptions(
        url=args.url,
        out=out,
        env_name=args.env,
        name=args.name,
        include_steps=list(args.include_steps or []),
        page_objects=list(args.page_object or []),
        browser=args.browser or "chromium",
        storage_state=args.storage_state,
    )
    recorder = Recorder(project_root, env_config, console)
    try:
        path = recorder.run(options)
    except PlaywrightError as exc:
        console.error(f"录制失败: {exc}")
        return 2
    console.line()
    console.line(f"录制完成: {path}")
    return 0 if recorder.validation_ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sop",
        description="配置驱动的浏览器 RPA：YAML 流程 + Playwright + 单文件 HTML 报告",
    )
    parser.add_argument("--version", action="version", version=f"sop {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    record_parser = subparsers.add_parser(
        "record", help="打开浏览器录制操作，生成流程 YAML"
    )
    record_parser.add_argument("url", help="录制起始地址（完整 URL）")
    record_parser.add_argument("--env", default="dev", help="环境名，默认 dev")
    record_parser.add_argument(
        "--out", help="输出 YAML 路径，默认 flows/recorded_<时间戳>.yaml"
    )
    record_parser.add_argument("--name", help="流程名，默认取输出文件名")
    record_parser.add_argument(
        "--include-steps",
        action="append",
        default=[],
        metavar="PATH",
        help="复用已有的步骤片段，可重复",
    )
    record_parser.add_argument(
        "--page-object",
        action="append",
        default=[],
        metavar="MODULE",
        help="复用 pages/<module>.py 中的定位常量，可重复",
    )
    record_parser.add_argument(
        "--browser", choices=["chromium", "firefox", "webkit"], help="浏览器"
    )
    record_parser.add_argument(
        "--storage-state", help="启动时加载登录态文件（相对项目根目录）"
    )

    run_parser = subparsers.add_parser("run", help="执行流程文件或 flows/ 目录")
    run_parser.add_argument("target", help="流程 YAML 文件或目录")
    run_parser.add_argument("--env", help="环境名，对应 configs/env.<name>.yaml")
    run_parser.add_argument("--headed", action="store_true", help="显示浏览器窗口")
    run_parser.add_argument(
        "--shots",
        choices=["every", "key", "fail"],
        default="key",
        help="截图策略：every 每步 / key 关键步骤 / fail 仅失败（默认 key）",
    )
    run_parser.add_argument(
        "--embed",
        choices=list(EMBED_MODES),
        default="thumbnail",
        help="报告图片：thumbnail 缩略图（默认）/ full 原图 / none 只留链接",
    )
    run_parser.add_argument(
        "--lang",
        choices=list(LANGS),
        default="zh-CN",
        help="报告语言：zh-CN 中文（默认）/ ja 日语",
    )
    run_parser.add_argument(
        "--no-dom", action="store_true", help="失败时不保存 DOM 快照"
    )
    run_parser.add_argument(
        "--data",
        metavar="PATH",
        help="数据驱动：CSV/JSON/YAML，每行跑一遍流程，用 {{data.列名}} 引用",
    )
    run_parser.add_argument(
        "--workers",
        type=int,
        default=1,
        metavar="N",
        help="并行进程数（仅批量且流程标记 readonly: true 时生效）",
    )
    run_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只校验流程语法、定位描述与文件引用，不启动浏览器",
    )
    run_parser.add_argument("--trace", action="store_true", help="记录 Playwright trace.zip")
    run_parser.add_argument(
        "--browser", choices=["chromium", "firefox", "webkit"], help="覆盖流程里的浏览器"
    )
    run_parser.add_argument("--timeout", type=float, help="覆盖整场超时预算（秒）")
    run_parser.add_argument(
        "--stop-on-failure",
        action="store_true",
        help="批量执行时遇到第一个失败流程就停止",
    )

    report_parser = subparsers.add_parser(
        "report", help="从 result.json 重建报告"
    )
    report_parser.add_argument("path", nargs="?", help="运行目录或 result.json")
    report_parser.add_argument(
        "--latest", action="store_true", help="重建最近一次运行"
    )
    report_parser.add_argument(
        "--embed", choices=list(EMBED_MODES), default="thumbnail", help="报告图片模式"
    )
    report_parser.add_argument(
        "--lang",
        choices=list(LANGS),
        default="zh-CN",
        help="报告语言：zh-CN 中文（默认）/ ja 日语",
    )

    locate_parser = subparsers.add_parser(
        "locate", help="点选页面元素，输出可粘贴进 YAML 的 Target"
    )
    locate_parser.add_argument("url", help="页面地址（完整 URL）")
    locate_parser.add_argument("--env", default="dev", help="环境名，默认 dev")
    locate_parser.add_argument(
        "--browser", choices=["chromium", "firefox", "webkit"], help="浏览器"
    )
    locate_parser.add_argument("--storage-state", help="加载登录态文件")
    locate_parser.add_argument(
        "--headless", action="store_true", help="无头模式（自动化测试用）"
    )

    clean_parser = subparsers.add_parser("clean", help="清理旧的运行目录")
    clean_parser.add_argument(
        "--keep", type=int, default=10, metavar="N", help="保留最近 N 个运行目录（默认 10）"
    )
    clean_parser.add_argument(
        "--lang",
        choices=list(LANGS),
        default="zh-CN",
        help="重建索引时的语言：zh-CN 中文（默认）/ ja 日语",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    console = Console()

    try:
        if args.command == "record":
            return _record(args, console)
        if args.command == "report":
            return _report(args, console)
        if args.command == "locate":
            return _locate(args, console)
        if args.command == "clean":
            return _clean(args, console)
        target = Path(args.target)
        paths, batch = _collect_flows(target)
        project_root = _find_project_root(target)
        if args.dry_run:
            return _dry_run(paths, args, project_root, console)
        return _run(paths, batch, args, project_root, console)
    except (ConfigError, FlowError, SopError) as exc:
        console.error(str(exc))
        return 2
    except KeyboardInterrupt:
        console.error("已中断")
        return 130


if __name__ == "__main__":
    sys.exit(main())
