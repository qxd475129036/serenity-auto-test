from __future__ import annotations

from pathlib import Path

import cli
from core.result import load_results


def test_readonly_flows_run_in_parallel(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "configs").mkdir()
    (tmp_path / "flows").mkdir()
    fixture = Path(__file__).parent / "fixtures" / "page.html"
    (tmp_path / "configs" / "env.test.yaml").write_text(
        f"name: test\nbase_url: {fixture.as_uri()}\nbrowser:\n  test_id_attribute: data-test\n",
        encoding="utf-8",
    )
    for index in (1, 2):
        (tmp_path / "flows" / f"0{index}_readonly.yaml").write_text(
            f"""
name: readonly_{index}
env: test
readonly: true
steps:
  - action: goto
    url: "{{{{env.base_url}}}}"
  - action: assert
    text: Hello World
""",
            encoding="utf-8",
        )
    monkeypatch.chdir(tmp_path)

    code = cli.main(["run", "flows", "--env", "test", "--workers", "2", "--embed", "none"])
    assert code == 0
    batch = next(path for path in (tmp_path / "runs").iterdir() if path.is_dir())
    results = load_results(batch)
    assert len(results) == 2
    assert all(result.ok for result in results)
    assert (batch / "report.html").exists()
