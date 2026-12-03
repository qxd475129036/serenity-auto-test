from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

from core.evidence import Shot
from core.redact import Redactor
from core.report import (
    _I18N,
    LANGS,
    _localize_name,
    _shot_label,
    write_index,
    write_report,
)
from core.result import FlowResult, StepResult, write_result

REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = REPO_ROOT / "templates"


def _result(tmp_path: Path) -> FlowResult:
    image = tmp_path / "01-测试.png"
    Image.new("RGB", (16, 16), "white").save(image)
    step = StepResult(
        index=1,
        action="goto",
        action_label="打开页面",
        name="测试步骤",
        status="passed",
        duration=0.1,
        attempts=1,
        shots=[Shot(label="测试截图", path=image)],
    )
    return FlowResult(
        name="demo",
        description="报告测试",
        status="passed",
        started_at=datetime.now(),
        duration=0.1,
        env="test",
        base_url="https://example.com",
        headed=False,
        shots_policy="key",
        browser="chromium",
        steps=[step],
        console_errors=[],
        warnings=[],
        run_dir=tmp_path,
    )


def test_report_embeds_screenshot(tmp_path: Path) -> None:
    flow = _result(tmp_path)
    output = write_report([flow], tmp_path / "report.html", REPO_ROOT, embed="full")
    html = output.read_text(encoding="utf-8")
    assert "demo" in html
    assert "测试步骤" in html
    assert "data:image/png;base64" in html
    assert flow.report_path == output


def test_report_defaults_to_thumbnail(tmp_path: Path) -> None:
    flow = _result(tmp_path)
    html = write_report([flow], tmp_path / "report.html", REPO_ROOT).read_text(
        encoding="utf-8"
    )
    assert "data:image/jpeg;base64" in html
    assert "data:image/png;base64" not in html


def test_report_embed_none_links_original(tmp_path: Path) -> None:
    flow = _result(tmp_path)
    html = write_report(
        [flow], tmp_path / "report.html", REPO_ROOT, embed="none"
    ).read_text(encoding="utf-8")
    assert "01-测试.png" in html
    assert "base64" not in html


def test_report_shows_strategy_distribution(tmp_path: Path) -> None:
    flow = _result(tmp_path)
    flow.steps[0].strategies = ["testid", "css"]
    html = write_report([flow], tmp_path / "report.html", REPO_ROOT).read_text(
        encoding="utf-8"
    )
    assert "定位策略命中分布" in html
    assert "兜底使用率" in html


def test_report_image_click_opens_lightbox_without_new_tab(
    tmp_path: Path, browser
) -> None:  # type: ignore[no-untyped-def]
    flow = _result(tmp_path)
    output = write_report([flow], tmp_path / "report.html", REPO_ROOT)
    page = browser.new_page()
    popups: list[str] = []
    page.context.on("page", lambda new_page: popups.append(new_page.url))
    try:
        page.goto(output.as_uri())
        page.locator("details.flow-card").evaluate("el => { el.open = true; }")
        page.click("img.shot")
        page.wait_for_timeout(500)
        # 普通点击只弹预览层，加载原图，且不会额外打开新标签页
        assert page.locator("dialog#lightbox[open]").count() == 1
        assert page.locator("#lightbox-img").get_attribute("src") == "01-测试.png"
        assert page.locator("#lightbox-img").evaluate(
            "img => img.complete && img.naturalWidth > 0"
        )
        assert popups == []
    finally:
        page.close()


def test_recorded_step_names_are_localized() -> None:
    assert _localize_name("ja", "打开页面") == "ページを開く"
    assert _localize_name("ja", "输入 username") == "username を入力"
    assert _localize_name("ja", "点击 保存") == "保存 をクリック"
    assert _localize_name("ja", "等待 保存 可用") == "保存 が有効になるのを待機"
    assert _localize_name("ja", "断言 用户名 可见") == "用户名 が表示されていることを検証"
    assert _localize_name("ja", "截图 2") == "スクリーンショット 2"
    assert _localize_name("ja", "切换到标签页 1") == "タブ 1 に切り替え"
    assert _localize_name("ja", "打开并接管 login-button") == "login-button を開いて引き継ぐ"
    assert _localize_name("ja", "处理 Confirm 的对话框") == "Confirm ダイアログを処理"
    assert _localize_name("ja", "处理对话框") == "ダイアログを処理"
    assert _localize_name("ja", "由 sop record 录制") == "sop record で記録"
    # 中文报告与用户自定义名称保持原样
    assert _localize_name("zh-CN", "输入 username") == "输入 username"
    assert _localize_name("ja", "我的自定义步骤") == "我的自定义步骤"


def test_shot_label_suffix_is_split() -> None:
    assert _shot_label("zh-CN", "点击 保存-全页") == ("点击 保存", "")
    assert _shot_label("ja", "打开页面-失败现场") == ("ページを開く", " · 失敗現場")


def test_report_renders_localized_step_name(tmp_path: Path) -> None:
    flow = _result(tmp_path)
    flow.steps[0].name = "打开页面"
    flow.steps[0].shots[0].label = "打开页面-全页"
    flow.steps[0].shots[0].full_page = True
    html = write_report(
        [flow], tmp_path / "report.html", REPO_ROOT, embed="none", lang="ja"
    ).read_text(encoding="utf-8")
    assert "ページを開く" in html
    assert "打开页面" not in html
    assert "· 全体" in html


def test_redactor_replaces_secret_values() -> None:
    redactor = Redactor(["secret_sauce"])
    assert redactor.text("password=secret_sauce") == "password=***"
    assert redactor.obj({"nested": ["secret_sauce"]}) == {"nested": ["***"]}


def _english_result(tmp_path: Path) -> FlowResult:
    """纯英文数据流：便于断言报告里不再残留中文 UI 文案。"""
    image = tmp_path / "01-step.png"
    Image.new("RGB", (16, 16), "white").save(image)
    step = StepResult(
        index=1,
        action="goto",
        action_label="Open page",
        name="Open page",
        status="passed",
        duration=0.1,
        attempts=1,
        strategies=["css"],
        shots=[Shot(label="shot", path=image)],
        logs=["opened page"],
    )
    return FlowResult(
        name="demo",
        description="report test",
        status="passed",
        started_at=datetime.now(),
        duration=0.1,
        env="test",
        base_url="https://example.com",
        headed=False,
        shots_policy="key",
        browser="chromium",
        steps=[step],
        console_errors=[],
        warnings=[],
        run_dir=tmp_path,
    )


def test_report_renders_japanese(tmp_path: Path) -> None:
    flow = _english_result(tmp_path)
    html = write_report(
        [flow], tmp_path / "report.html", REPO_ROOT, lang="ja", embed="none"
    ).read_text(encoding="utf-8")

    assert '<html lang="ja">' in html
    for expected in (
        "全体結果",
        "すべて成功",
        "総時間",
        "環境",
        "フローをフィルタ",
        "ロケータ戦略のヒット分布",
        "フォールバック率",
        "実行ログ",
    ):
        assert expected in html, expected
    # UI 文案不应残留中文
    for unexpected in ("总体结果", "全部通过", "总耗时", "筛选流程"):
        assert unexpected not in html, unexpected


def test_report_defaults_to_chinese(tmp_path: Path) -> None:
    flow = _english_result(tmp_path)
    html = write_report(
        [flow], tmp_path / "report.html", REPO_ROOT, embed="none"
    ).read_text(encoding="utf-8")
    assert '<html lang="zh-CN">' in html
    assert "总体结果" in html


def test_report_rejects_unknown_lang(tmp_path: Path) -> None:
    flow = _english_result(tmp_path)
    with pytest.raises(ValueError):
        write_report(
            [flow], tmp_path / "report.html", REPO_ROOT, lang="fr"
        )


def test_index_renders_japanese(tmp_path: Path) -> None:
    run_dir = tmp_path / "20260101-000000_demo"
    run_dir.mkdir()
    flow = _english_result(run_dir)
    write_result(flow, run_dir / "result.json")
    (run_dir / "report.html").write_text("<html></html>", encoding="utf-8")

    output = write_index(tmp_path, REPO_ROOT, lang="ja")
    assert output is not None
    html = output.read_text(encoding="utf-8")
    assert '<html lang="ja">' in html
    assert "実行履歴" in html
    assert "成功" in html
    assert "运行历史" not in html


def test_template_i18n_keys_are_complete() -> None:
    """模板里引用的每个 _t[...] 键在每种语言下都必须存在。"""
    used: set[str] = set()
    for name in ("report.html", "index.html"):
        text = (TEMPLATES / name).read_text(encoding="utf-8")
        used.update(re.findall(r"""_t\[['"]([^'"]+)['"]\]""", text))

    assert used, "模板中未找到任何 _t[...] 引用"
    assert set(LANGS) == set(_I18N)
    for lang in LANGS:
        missing = sorted(used - set(_I18N[lang]))
        assert not missing, f"{lang} 缺少文案键: {missing}"
    assert set(_I18N["zh-CN"]) == set(_I18N["ja"])
