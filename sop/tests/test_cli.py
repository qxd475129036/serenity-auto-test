from __future__ import annotations

from pathlib import Path

import pytest

import cli
from core.engine import BrowserSession
from core.result import load_results


@pytest.fixture
def shared_playwright(monkeypatch, playwright_instance):  # type: ignore[no-untyped-def]
    """复用 session 级 playwright：同线程出现第二个 sync manager 会直接死锁。"""

    def factory(browser_name, *, headless, slow_mo, test_id_attribute):  # type: ignore[no-untyped-def]
        return BrowserSession(
            browser_name,
            headless=headless,
            slow_mo=slow_mo,
            test_id_attribute=test_id_attribute,
            playwright=playwright_instance,
        )

    monkeypatch.setattr(cli, "BrowserSession", factory)


def _project(tmp_path: Path, monkeypatch, *, with_broken: bool = False) -> Path:
    (tmp_path / "configs").mkdir()
    (tmp_path / "flows").mkdir()
    fixture = Path(__file__).parent / "fixtures" / "page.html"
    (tmp_path / "configs" / "env.test.yaml").write_text(
        f"""
name: test
base_url: {fixture.as_uri()}
vars:
  password: ${{SOP_TEST_PASSWORD}}
browser:
  test_id_attribute: data-test
""",
        encoding="utf-8",
    )
    (tmp_path / "flows" / "01_good.yaml").write_text(
        """
name: good
env: test
steps:
  - action: goto
    url: "{{env.base_url}}"
  - action: assert
    text: Hello World
  - action: fill
    target: {testid: username}
    value: "{{env.password}}"
""",
        encoding="utf-8",
    )
    if with_broken:
        (tmp_path / "flows" / "02_broken.yaml").write_text(
            "name: broken\nsteps:\n  - action: [oops\n",
            encoding="utf-8",
        )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SOP_TEST_PASSWORD", "super-secret")
    return tmp_path


def test_batch_tolerates_broken_flow_and_report_redacts(
    tmp_path: Path, monkeypatch, shared_playwright
) -> None:
    project = _project(tmp_path, monkeypatch, with_broken=True)
    code = cli.main(["run", "flows", "--env", "test", "--embed", "none"])
    assert code == 1

    batch = next(
        path for path in (project / "runs").iterdir() if path.is_dir()
    )
    report = batch / "report.html"
    assert report.exists()
    html = report.read_text(encoding="utf-8")
    assert "super-secret" not in html
    assert "***" in html

    results = load_results(batch)
    assert len(results) == 2
    assert any(result.ok for result in results)
    broken = next(result for result in results if not result.ok)
    assert "YAML" in (broken.error or "") or broken.error

    # result.json 足以重建报告
    report.unlink()
    code = cli.main(["report", str(batch), "--embed", "none"])
    assert code == 1
    assert report.exists()


def test_data_driven_runs_each_row(
    tmp_path: Path, monkeypatch, shared_playwright
) -> None:
    project = _project(tmp_path, monkeypatch)
    (project / "flows" / "data.yaml").write_text(
        """
name: data_flow
env: test
steps:
  - action: goto
    url: "{{env.base_url}}"
  - action: assert
    text: "{{data.text}}"
""",
        encoding="utf-8",
    )
    (project / "data.csv").write_text(
        "text\nHello World\nTest Page\n", encoding="utf-8"
    )

    code = cli.main(
        [
            "run",
            "flows/data.yaml",
            "--env",
            "test",
            "--data",
            "data.csv",
            "--embed",
            "none",
        ]
    )
    assert code == 0
    data_dirs = [
        path for path in (project / "runs").iterdir() if path.is_dir()
    ]
    assert len(data_dirs) == 1
    report = data_dirs[0] / "report.html"
    assert report.exists()
    assert "#1/2" in report.read_text(encoding="utf-8")
    results = load_results(data_dirs[0])
    assert len(results) == 2
    assert all(result.ok for result in results)


def test_when_condition_marks_step_skipped(
    tmp_path: Path, monkeypatch, shared_playwright
) -> None:
    project = _project(tmp_path, monkeypatch)
    (project / "flows" / "when.yaml").write_text(
        """
name: when_flow
env: test
steps:
  - action: goto
    url: "{{env.base_url}}"
  - action: assert
    text: Never There
    when: {var: missing, exists: true}
  - action: assert
    text: Hello World
""",
        encoding="utf-8",
    )
    code = cli.main(["run", "flows/when.yaml", "--env", "test", "--embed", "none"])
    assert code == 0
    run_dir = next(path for path in (project / "runs").iterdir() if path.is_dir())
    [result] = load_results(run_dir)
    statuses = [step.status for step in result.steps]
    assert statuses == ["passed", "skipped", "passed"]


def test_report_lang_ja_regenerates_japanese_report(
    tmp_path: Path, monkeypatch, shared_playwright
) -> None:
    project = _project(tmp_path, monkeypatch)
    assert cli.main(["run", "flows", "--env", "test", "--embed", "none"]) == 0
    batch = next(path for path in (project / "runs").iterdir() if path.is_dir())

    assert cli.main(["report", str(batch), "--embed", "none", "--lang", "ja"]) == 0
    html = (batch / "report.html").read_text(encoding="utf-8")
    assert '<html lang="ja">' in html
    # 单流程标题沿用流程名（语言无关），界面文案应为日语
    assert "sop · good" in html
    assert "全体結果" in html
    assert "总体结果" not in html
    assert "批量执行报告" not in html

    index = (project / "runs" / "index.html").read_text(encoding="utf-8")
    assert "実行履歴" in index


def test_clean_keeps_latest(tmp_path: Path, monkeypatch) -> None:
    project = _project(tmp_path, monkeypatch)
    runs = project / "runs"
    for index in range(1, 5):
        directory = runs / f"2026010{index}-000000_demo"
        directory.mkdir(parents=True)
    code = cli.main(["clean", "--keep", "2"])
    assert code == 0
    remaining = sorted(path.name for path in runs.iterdir() if path.is_dir())
    assert remaining == [
        "20260103-000000_demo",
        "20260104-000000_demo",
    ]
