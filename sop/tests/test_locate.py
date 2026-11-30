from __future__ import annotations

from pathlib import Path

from core.config import BrowserConfig, EnvConfig
from core.locate import LocateOptions, locate, target_yaml


def test_locate_returns_pasteable_target(tmp_path: Path, playwright_instance) -> None:  # type: ignore[no-untyped-def]
    page = tmp_path / "click.html"
    page.write_text(
        """
<!doctype html>
<html><body>
  <button id="go" data-test="go-button">Go</button>
  <script>setTimeout(() => document.getElementById('go').click(), 300);</script>
</body></html>
""",
        encoding="utf-8",
    )
    env = EnvConfig(
        name="test", browser=BrowserConfig(test_id_attribute="data-test")
    )
    target = locate(
        LocateOptions(url=page.as_uri(), headless=True, timeout=15),
        tmp_path,
        env,
        playwright=playwright_instance,
    )
    assert target.testid == "go-button"
    snippet = target_yaml(target)
    assert "target:" in snippet
    assert "go-button" in snippet
