from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.sync_api import Page

from core.console import Console
from core.engine import FlowRunner, RunOptions
from core.errors import StepFailure
from core.evidence import Evidence
from core.models import Flow, When
from core.redact import Redactor
from core.steps import base, extract as extract_step, goto as goto_step
from core.template import TemplateContext


def _runner() -> FlowRunner:
    return FlowRunner(Path.cwd(), _env(), RunOptions(shots="fail"), Console())


def _env():  # type: ignore[no-untyped-def]
    from core.config import EnvConfig

    return EnvConfig(name="test")


def _context(page: Page, step, tmp_path: Path, template: TemplateContext | None = None):  # type: ignore[no-untyped-def]
    return base.StepContext(
        page=page,
        env={},
        template=template or TemplateContext({"env": {}, "vars": {}}),
        evidence=Evidence(tmp_path, "fail", Redactor()),
        project_root=tmp_path,
        timeout_ms=5000,
        step=step,
        redactor=Redactor(),
    )


def _step(action: str, **params):  # type: ignore[no-untyped-def]
    flow = Flow.model_validate({"name": "f", "steps": [{"action": action, **params}]})
    return flow.steps[0]


def test_when_variable_conditions(page: Page) -> None:
    runner = _runner()
    template = TemplateContext({"env": {}, "vars": {"flag": True, "count": 3}})
    assert runner._when_holds(When(var="flag", truthy=True), template, page)[0]
    assert not runner._when_holds(When(var="flag", truthy=False), template, page)[0]
    assert runner._when_holds(When(var="count", equals=3), template, page)[0]
    assert not runner._when_holds(When(var="count", contains="9"), template, page)[0]
    assert not runner._when_holds(When(var="missing", exists=True), template, page)[0]
    assert runner._when_holds(
        When(var="missing", exists=False), template, page
    )[0]


def test_when_url_and_visibility(page: Page) -> None:
    runner = _runner()
    template = TemplateContext()
    page.goto((Path(__file__).parent / "fixtures" / "page.html").as_uri())
    assert runner._when_holds(When(url_contains="page.html"), template, page)[0]
    assert not runner._when_holds(When(url_contains="nope"), template, page)[0]
    assert runner._when_holds(
        When(visible={"testid": "save"}), template, page
    )[0]
    assert runner._when_holds(
        When(hidden={"testid": "missing"}), template, page
    )[0]
    assert not runner._when_holds(
        When(visible={"testid": "missing"}), template, page
    )[0]


def test_foreach_items_expands_template_values() -> None:
    runner = _runner()
    template = TemplateContext({"env": {}, "vars": {"items": [1, 2]}})
    step = _step("screenshot", foreach="{{items}}")
    assert runner._foreach_items(step, template) == [1, 2]
    step = _step("screenshot", foreach="items")
    assert runner._foreach_items(step, template) == [1, 2]
    step = _step("screenshot")
    assert runner._foreach_items(step, template) is None


def test_extract_secret_masks_logs(page: Page, tmp_path: Path) -> None:
    step = _step(
        "extract",
        target={"testid": "save"},
        attr="inner_text",
        secret=True,
        **{"as": "token"},
    )
    ctx = _context(page, step, tmp_path)
    extract_step.run(step, ctx)
    assert ctx.variables["token"] == "Save"
    assert "Save" not in " ".join(ctx.logs)
    assert ctx.redactor.text("Save") == "***"


def test_goto_expect_status_fails_fast(page: Page, tmp_path: Path) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            code = 500 if self.path == "/500" else 200
            self.send_response(code)
            self.end_headers()
            self.wfile.write(b"<html><body>ok</body></html>")

        def log_message(self, *args):  # noqa: D401
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}"
        step = _step("goto", url=f"{base_url}/500", expect_status=200)
        ctx = _context(page, step, tmp_path)
        with pytest.raises(StepFailure, match="不符合预期"):
            goto_step.run(step, ctx)

        step = _step("goto", url=f"{base_url}/500")
        ctx = _context(page, step, tmp_path)
        goto_step.run(step, ctx)
        assert ctx.warnings

        step = _step("goto", url=f"{base_url}/200", expect_status=200)
        ctx = _context(page, step, tmp_path)
        goto_step.run(step, ctx)
        assert not ctx.warnings
    finally:
        server.shutdown()
        server.server_close()
