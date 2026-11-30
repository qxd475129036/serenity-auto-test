"""运行结果数据结构与 result.json 持久化。

每次流程运行目录都会写 ``result.json``：流程元信息、步骤、耗时、状态、
截图相对路径与错误详情。报告完全可以从这份 JSON 重新渲染，
因此模板改动、CI 接 JSON/JUnit、失败重跑都不再依赖重新执行浏览器。

步骤结束即落盘（引擎调用 ``write_result``），中途崩溃也能保留已完成步骤。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .evidence import FailureEvidence, Shot

RESULT_SCHEMA = 1


@dataclass
class StepResult:
    index: int
    action: str
    action_label: str
    name: str
    status: str  # passed | failed | warn | skipped
    duration: float = 0.0
    attempts: int = 1
    error: str | None = None
    error_detail: str | None = None
    logs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    strategies: list[str] = field(default_factory=list)
    targets: list[str] = field(default_factory=list)
    shots: list[Shot] = field(default_factory=list)
    failure: FailureEvidence | None = None


@dataclass
class FlowResult:
    name: str
    description: str
    status: str  # passed | failed | running
    started_at: datetime
    duration: float
    env: str
    base_url: str
    headed: bool
    shots_policy: str
    browser: str
    steps: list[StepResult]
    console_errors: list[str]
    warnings: list[str]
    run_dir: Path
    trace_path: Path | None = None
    error: str | None = None
    error_detail: str | None = None
    report_path: Path | None = None

    @property
    def stats(self) -> dict[str, int]:
        stats = {"total": len(self.steps), "passed": 0, "failed": 0, "warn": 0, "skipped": 0}
        for step in self.steps:
            if step.status in stats:
                stats[step.status] += 1
        return stats

    @property
    def ok(self) -> bool:
        return self.status == "passed"


def _relative(path: Path | None, root: Path) -> str | None:
    if path is None:
        return None
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def _absolute(value: str | None, root: Path) -> Path | None:
    if not value:
        return None
    path = Path(value)
    return path if path.is_absolute() else root / path


def _shot_to_dict(shot: Shot, run_dir: Path) -> dict[str, Any]:
    return {
        "label": shot.label,
        "file": _relative(shot.path, run_dir),
        "full_page": shot.full_page,
    }


def _failure_to_dict(failure: FailureEvidence | None, run_dir: Path) -> dict[str, Any] | None:
    if failure is None:
        return None
    return {
        "html_file": _relative(failure.html_path, run_dir),
        "console_file": _relative(failure.console_path, run_dir),
    }


def _step_to_dict(step: StepResult, run_dir: Path) -> dict[str, Any]:
    return {
        "index": step.index,
        "action": step.action,
        "action_label": step.action_label,
        "name": step.name,
        "status": step.status,
        "duration": step.duration,
        "attempts": step.attempts,
        "error": step.error,
        "error_detail": step.error_detail,
        "logs": list(step.logs),
        "warnings": list(step.warnings),
        "strategies": list(step.strategies),
        "targets": list(step.targets),
        "shots": [_shot_to_dict(shot, run_dir) for shot in step.shots],
        "failure": _failure_to_dict(step.failure, run_dir),
    }


def result_to_dict(result: FlowResult) -> dict[str, Any]:
    return {
        "schema": RESULT_SCHEMA,
        "name": result.name,
        "description": result.description,
        "status": result.status,
        "started_at": result.started_at.isoformat(timespec="seconds"),
        "duration": result.duration,
        "env": result.env,
        "base_url": result.base_url,
        "headed": result.headed,
        "shots_policy": result.shots_policy,
        "browser": result.browser,
        "error": result.error,
        "error_detail": result.error_detail,
        "warnings": list(result.warnings),
        "console_errors": list(result.console_errors),
        "trace": _relative(result.trace_path, result.run_dir),
        "steps": [_step_to_dict(step, result.run_dir) for step in result.steps],
    }


def write_result(result: FlowResult, path: Path | None = None) -> Path:
    target = path or result.run_dir / "result.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(result_to_dict(result), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp.replace(target)
    return target


def _read_text(path: Path | None, default: str = "") -> str:
    if path is None:
        return default
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return default


def _step_from_dict(data: dict[str, Any], run_dir: Path) -> StepResult:
    run_dir = run_dir.resolve()
    shots = [
        Shot(
            label=str(item.get("label") or "截图"),
            path=_absolute(item.get("file"), run_dir) or run_dir,
            full_page=bool(item.get("full_page")),
        )
        for item in data.get("shots") or []
    ]
    failure_data = data.get("failure") or None
    failure = None
    if failure_data:
        html_path = _absolute(failure_data.get("html_file"), run_dir)
        console_path = _absolute(failure_data.get("console_file"), run_dir)
        html_excerpt = _read_text(html_path)
        failure = FailureEvidence(
            viewport=None,
            full_page=None,
            html_path=html_path,
            console_path=console_path,
            html_excerpt=html_excerpt[:300_000],
            console_text=_read_text(console_path, "（无控制台错误）"),
        )
    return StepResult(
        index=int(data.get("index") or 0),
        action=str(data.get("action") or ""),
        action_label=str(data.get("action_label") or data.get("action") or ""),
        name=str(data.get("name") or data.get("action") or ""),
        status=str(data.get("status") or "failed"),
        duration=float(data.get("duration") or 0.0),
        attempts=int(data.get("attempts") or 0),
        error=data.get("error"),
        error_detail=data.get("error_detail"),
        logs=[str(item) for item in data.get("logs") or []],
        warnings=[str(item) for item in data.get("warnings") or []],
        strategies=[str(item) for item in data.get("strategies") or []],
        targets=[str(item) for item in data.get("targets") or []],
        shots=shots,
        failure=failure,
    )


def load_result(path: Path) -> FlowResult:
    data = json.loads(path.read_text(encoding="utf-8"))
    run_dir = path.parent.resolve()
    started_raw = data.get("started_at")
    try:
        started_at = datetime.fromisoformat(started_raw) if started_raw else datetime.now()
    except ValueError:
        started_at = datetime.now()
    return FlowResult(
        name=str(data.get("name") or run_dir.name),
        description=str(data.get("description") or ""),
        status=str(data.get("status") or "failed"),
        started_at=started_at,
        duration=float(data.get("duration") or 0.0),
        env=str(data.get("env") or ""),
        base_url=str(data.get("base_url") or ""),
        headed=bool(data.get("headed")),
        shots_policy=str(data.get("shots_policy") or "key"),
        browser=str(data.get("browser") or "chromium"),
        steps=[_step_from_dict(item, run_dir) for item in data.get("steps") or []],
        console_errors=[str(item) for item in data.get("console_errors") or []],
        warnings=[str(item) for item in data.get("warnings") or []],
        run_dir=run_dir,
        trace_path=_absolute(data.get("trace"), run_dir),
        error=data.get("error"),
        error_detail=data.get("error_detail"),
    )


def make_failed_result(
    name: str,
    error: str,
    run_dir: Path,
    *,
    env: str = "",
    base_url: str = "",
    browser: str = "chromium",
    description: str = "",
) -> FlowResult:
    """加载失败 / 配置错误时用于占位的失败结果，让批量执行可以继续出报告。"""
    return FlowResult(
        name=name,
        description=description,
        status="failed",
        started_at=datetime.now(),
        duration=0.0,
        env=env,
        base_url=base_url,
        headed=False,
        shots_policy="key",
        browser=browser,
        steps=[],
        console_errors=[],
        warnings=[],
        run_dir=run_dir,
        error=error,
        error_detail=error,
    )


def load_results(target: Path) -> list[FlowResult]:
    """从 run 目录、result.json 或批量目录加载一份或多份结果。"""
    if target.is_file():
        return [load_result(target)]
    if not target.is_dir():
        raise FileNotFoundError(f"运行目录不存在: {target}")

    direct = target / "result.json"
    if direct.exists():
        return [load_result(direct)]

    results: list[FlowResult] = []
    for child in sorted(target.iterdir()):
        if not child.is_dir():
            continue
        path = child / "result.json"
        if path.exists():
            results.append(load_result(path))
    if not results:
        raise FileNotFoundError(f"目录下没有 result.json: {target}")
    return results
