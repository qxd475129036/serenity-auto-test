from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PIL import Image

from core.evidence import FailureEvidence, Shot
from core.result import (
    FlowResult,
    StepResult,
    load_result,
    load_results,
    make_failed_result,
    write_result,
)


def _result(tmp_path: Path) -> FlowResult:
    shot_path = tmp_path / "01-步骤.png"
    Image.new("RGB", (8, 8), "white").save(shot_path)
    html_path = tmp_path / "failure-01-步骤.html"
    html_path.write_text("<html>secret page</html>", encoding="utf-8")
    console_path = tmp_path / "console-01-步骤.log"
    console_path.write_text("[error] boom", encoding="utf-8")
    step = StepResult(
        index=1,
        action="click",
        action_label="点击",
        name="步骤",
        status="failed",
        duration=0.5,
        attempts=2,
        error="超时",
        error_detail="Traceback ...",
        logs=["定位命中: testid"],
        warnings=["HTTP 500"],
        strategies=["testid"],
        targets=['testid="save"'],
        shots=[Shot(label="步骤", path=shot_path)],
        failure=FailureEvidence(
            viewport=None,
            full_page=None,
            html_path=html_path,
            console_path=console_path,
            html_excerpt="<html>secret page</html>",
            console_text="[error] boom",
        ),
    )
    return FlowResult(
        name="demo",
        description="结果持久化",
        status="failed",
        started_at=datetime.now(),
        duration=0.5,
        env="test",
        base_url="https://example.com",
        headed=False,
        shots_policy="key",
        browser="chromium",
        steps=[step],
        console_errors=["[error] boom"],
        warnings=["warn"],
        run_dir=tmp_path,
        error="失败",
        error_detail="Traceback ...",
    )


def test_result_json_round_trip(tmp_path: Path) -> None:
    original = _result(tmp_path)
    path = write_result(original)
    assert path.name == "result.json"
    assert (tmp_path / "result.json").exists()

    loaded = load_result(path)
    assert loaded.name == "demo"
    assert loaded.status == "failed"
    assert loaded.error_detail == "Traceback ..."
    step = loaded.steps[0]
    assert step.error == "超时"
    assert step.error_detail == "Traceback ..."
    assert step.warnings == ["HTTP 500"]
    assert step.strategies == ["testid"]
    assert step.shots[0].path == tmp_path / "01-步骤.png"
    assert step.failure is not None
    assert step.failure.html_path == tmp_path / "failure-01-步骤.html"
    assert "secret page" in step.failure.html_excerpt


def test_load_results_from_batch_dir(tmp_path: Path) -> None:
    batch = tmp_path / "batch"
    first = batch / "01_demo"
    first.mkdir(parents=True)
    write_result(make_failed_result("demo", "坏 YAML", first))
    second = batch / "02_demo"
    second.mkdir(parents=True)
    write_result(make_failed_result("demo2", "配置错误", second))

    results = load_results(batch)
    assert [result.name for result in results] == ["demo", "demo2"]
    assert all(not result.ok for result in results)
    assert results[0].error == "坏 YAML"
