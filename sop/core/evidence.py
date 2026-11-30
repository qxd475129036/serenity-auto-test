"""证据采集：截图、失败现场（全页截图 / DOM / 控制台日志）。"""

from __future__ import annotations

import io
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image
from playwright.sync_api import Page

from .redact import Redactor, slugify

# 全页截图最大尺寸，超出后等比缩小，避免超长商品列表把报告撑爆
MAX_FULL_PAGE = (1920, 6000)


@dataclass
class Shot:
    label: str
    path: Path
    full_page: bool = False


@dataclass
class FailureEvidence:
    viewport: Shot | None
    full_page: Shot | None
    html_path: Path | None
    console_path: Path | None
    html_excerpt: str
    console_text: str


class Evidence:
    """一次流程运行对应一个独立目录。"""

    def __init__(
        self,
        run_dir: Path,
        shots_policy: str,
        redactor: Redactor,
        *,
        capture_dom: bool = True,
    ) -> None:
        self.run_dir = run_dir
        self.shots_policy = shots_policy
        self.redactor = redactor
        self.capture_dom = capture_dom
        self.console_errors: list[str] = []
        self._counter = 0

    # ---- 控制台 ----
    def bind_console(self, page: Page) -> None:
        def on_console(msg) -> None:  # type: ignore[no-untyped-def]
            if msg.type == "error":
                self.console_errors.append(self.redactor.text(f"[console.error] {msg.text}"))

        def on_page_error(error) -> None:  # type: ignore[no-untyped-def]
            self.console_errors.append(self.redactor.text(f"[pageerror] {error}"))

        page.on("console", on_console)
        page.on("pageerror", on_page_error)

    # ---- 截图 ----
    def shot(self, page: Page, label: str, *, full_page: bool = False) -> Shot:
        self._counter += 1
        name = f"{self._counter:02d}-{slugify(label)}.png"
        path = self.run_dir / name
        page.screenshot(path=str(path), full_page=full_page, animations="disabled")
        if full_page:
            _shrink(path, MAX_FULL_PAGE)
        return Shot(label=label, path=path, full_page=full_page)

    def _failure_stem(self, label: str, index: int | None) -> str:
        if index is None:
            return slugify(label)
        return f"{index:02d}-{slugify(label)}"

    def capture_failure(
        self, page: Page, label: str, index: int | None = None
    ) -> FailureEvidence:
        viewport = self.shot(page, f"{label}-失败现场")
        full = self.shot(page, f"{label}-全页", full_page=True)
        stem = self._failure_stem(label, index)

        html = ""
        html_path: Path | None = None
        if self.capture_dom:
            try:
                html = self.redactor.text(page.content())
                html_path = self.run_dir / f"failure-{stem}.html"
                html_path.write_text(html, encoding="utf-8")
            except Exception:  # 页面可能已经关闭，失败证据尽量别二次抛错
                html = ""

        console_text = "\n".join(self.console_errors) or "（无控制台错误）"
        console_path = self.run_dir / f"console-{stem}.log"
        console_path.write_text(console_text, encoding="utf-8")

        return FailureEvidence(
            viewport=viewport,
            full_page=full,
            html_path=html_path,
            console_path=console_path,
            html_excerpt=html[:300_000],
            console_text=console_text,
        )

    def write_console(self) -> Path:
        path = self.run_dir / "console.log"
        text = "\n".join(self.console_errors) or "（无控制台错误）"
        path.write_text(text, encoding="utf-8")
        return path


def _shrink(path: Path, limit: tuple[int, int]) -> None:
    """超过最大尺寸的全页截图等比缩小，失败只影响体积不影响主流程。"""
    max_width, max_height = limit
    try:
        with Image.open(path) as image:
            width, height = image.size
            if width <= max_width and height <= max_height:
                return
            ratio = min(max_width / width, max_height / height)
            resized = image.resize(
                (max(1, int(width * ratio)), max(1, int(height * ratio))),
                Image.Resampling.LANCZOS,
            )
            buffer = io.BytesIO()
            resized.save(buffer, format="PNG", optimize=True)
        path.write_bytes(buffer.getvalue())
    except Exception:
        return


def make_run_dir(base: Path, name: str) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    candidate = base / f"{stamp}_{slugify(name)}"
    index = 2
    while candidate.exists():
        candidate = base / f"{stamp}_{slugify(name)}-{index}"
        index += 1
    candidate.mkdir(parents=True, exist_ok=False)
    return candidate
