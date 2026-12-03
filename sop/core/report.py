"""单文件 HTML 报告：按需内嵌缩略图 / 原图 / 外链，可直接转发。

支持中文（默认）和日语；通过 ``lang`` 参数切换。
"""

from __future__ import annotations

import base64
import io
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from PIL import Image

from . import __version__
from .evidence import Shot
from .result import FlowResult, StepResult, load_results

LANGS = ("zh-CN", "ja")

# ---------------------------------------------------------------------------
# 多语言字典
# ---------------------------------------------------------------------------
# ``_t`` 是整个模板和 payload 共用的翻译表，结构统一用 ``_t.key`` 访问。
# 所有硬编码的中文（状态、标签、提示）都从这里取，方便以后加新语言。

_I18N: dict[str, dict[str, str]] = {
    "zh-CN": {
        # 状态
        "status.passed": "通过",
        "status.failed": "失败",
        "status.warn": "警告",
        "status.skipped": "跳过",
        "status.running": "运行中",
        # 模式
        "headed": "有头模式",
        "headless": "无头模式",
        # 报告页
        "report.title": "sop 执行报告",
        "report.batch_title": "sop 批量执行报告",
        "brand": "sop · browser RPA report",
        "generated_at": "生成于 {time}",
        "batch": "批量执行 · {count} 个流程",
        "shots_policy": "截图策略 {name}",
        "overview.all": "全部",
        "overview.failed": "失败",
        "overview.warn": "含警告",
        "summary.title": "定位策略命中分布",
        "summary.fallback": "兜底使用率 {rate}（非 testid 命中占比）",
        "summary.total_ok": "总体结果",
        "summary.all_passed": "全部通过",
        "summary.has_failed": "存在失败",
        "summary.flow_ratio": "{passed} / {total} 个流程通过",
        "summary.steps": "步骤",
        "summary.fail_warn_skip": "失败 {f}{warn}{skip}",
        "summary.duration": "总耗时",
        "summary.env": "环境",
        "summary.base_url_missing": "未配置 base_url",
        "filter": "筛选流程：",
        "overview.th_flow": "流程",
        "overview.th_result": "结果",
        "overview.th_steps": "步骤",
        "overview.th_duration": "耗时",
        "overview.th_report": "报告目录",
        "overview.failed_marker": "（失败 {count}）",
        "chip.env": "env: {name}",
        "chip.shots": "截图策略: {name}",
        "chip.duration": "耗时 {time}",
        "chip.started": "起始 {time}",
        "chip.fallback": "定位兜底 {rate}",
        "chip.trace": "trace.zip",
        "chip.no_trace": "无 trace",
        "attempts_marker": "· 尝试 {n} 次",
        "details_error": "完整错误与堆栈",
        "figure_full_page": "全页",
        "figure_open_original": "打开原图：{name}",
        "failure_title": "失败现场",
        "failure.console": "控制台错误",
        "failure.dom": "DOM 快照",
        "failure.dom_file": "（原文件）",
        "failure.dom_open": "展开 DOM 内容（最多 300KB）",
        "logs_title": "执行日志（{n} 条）",
        "page_console_errors": "页面控制台错误（{n} 条）",
        "footer": "由 sop v{v} 生成 · {time}",
        "footer_short": "由 sop v{v} 生成",
        "lightbox_close": "关闭",
        "lightbox_alt": "截图预览",
        # 步骤名称（录制器写入 YAML 的固定文案；用户自定义名称原样保留）
        "name.goto": "打开页面",
        "name.click": "点击 {label}",
        "name.fill": "输入 {label}",
        "name.select": "选择 {label}",
        "name.wait_for": "等待 {label} 出现",
        "name.assert_enabled": "等待 {label} 可用",
        "name.assert_value": "断言 {label} 的值",
        "name.assert_visible": "断言 {label} 可见",
        "name.assert_text": "断言文本 {text}",
        "name.extract": "提取 {label}",
        "name.screenshot": "截图 {n}",
        "name.switch_tab": "切换到标签页 {n}",
        "name.new_tab": "打开并接管 {label}",
        "name.dialog": "处理 {kind} 的对话框",
        "name.dialog_plain": "处理对话框",
        "name.close_tab": "关闭标签",
        "name.recorded_description": "由 sop record 录制",
        "figure.failure": "失败现场",
        # index 页
        "index.title": "运行历史",
        "index.brand": "sop · run history",
        "index.generated": "生成于 {time} · sop v{v} · 共 {n} 次运行",
        "index.th_name": "运行目录",
        "index.th_result": "结果",
        "index.th_flows": "流程",
        "index.th_steps": "步骤",
        "index.th_duration": "耗时",
        "index.th_started": "开始时间",
        "index.failed_marker": "（失败 {count}）",
        "index.empty_before": "还没有运行记录。执行一次 ",
        "index.empty_after": " 后这里会出现报告索引。",
        "index.status_ok": "通过",
        "index.status_bad": "失败",
    },
    "ja": {
        # 状態
        "status.passed": "成功",
        "status.failed": "失敗",
        "status.warn": "警告",
        "status.skipped": "スキップ",
        "status.running": "実行中",
        # モード
        "headed": "表示モード",
        "headless": "ヘッドレス",
        # レポート
        "report.title": "sop 実行レポート",
        "report.batch_title": "sop 一括実行レポート",
        "brand": "sop · browser RPA report",
        "generated_at": "{time} に生成",
        "batch": "一括実行 · {count} フロー",
        "shots_policy": "スクリーンショット {name}",
        "overview.all": "すべて",
        "overview.failed": "失敗",
        "overview.warn": "警告あり",
        "summary.title": "ロケータ戦略のヒット分布",
        "summary.fallback": "フォールバック率 {rate}（testid 以外の占合）",
        "summary.total_ok": "全体結果",
        "summary.all_passed": "すべて成功",
        "summary.has_failed": "失敗あり",
        "summary.flow_ratio": "{passed} / {total} フロー成功",
        "summary.steps": "ステップ",
        "summary.fail_warn_skip": "失敗 {f}{warn}{skip}",
        "summary.duration": "総時間",
        "summary.env": "環境",
        "summary.base_url_missing": "base_url 未設定",
        "filter": "フローをフィルタ：",
        "overview.th_flow": "フロー",
        "overview.th_result": "結果",
        "overview.th_steps": "ステップ",
        "overview.th_duration": "時間",
        "overview.th_report": "レポートディレクトリ",
        "overview.failed_marker": "（失敗 {count}）",
        "chip.env": "env: {name}",
        "chip.shots": "スクリーンショット: {name}",
        "chip.duration": "時間 {time}",
        "chip.started": "開始 {time}",
        "chip.fallback": "ロケータフォールバック {rate}",
        "chip.trace": "trace.zip",
        "chip.no_trace": "trace なし",
        "attempts_marker": "· {n} 回目",
        "details_error": "完全なエラーとスタック",
        "figure_full_page": "全体",
        "figure_open_original": "元画像を開く：{name}",
        "failure_title": "失敗現場",
        "failure.console": "コンソールエラー",
        "failure.dom": "DOM スナップショット",
        "failure.dom_file": "（元ファイル）",
        "failure.dom_open": "DOM 内容を展開（最大 300KB）",
        "logs_title": "実行ログ（{n} 件）",
        "page_console_errors": "ページコンソールエラー（{n} 件）",
        "footer": "sop v{v} で生成 · {time}",
        "footer_short": "sop v{v} で生成",
        "lightbox_close": "閉じる",
        "lightbox_alt": "スクリーンショットプレビュー",
        # ステップ名（レコーダーが YAML に書き込む固定文言）
        "name.goto": "ページを開く",
        "name.click": "{label} をクリック",
        "name.fill": "{label} を入力",
        "name.select": "{label} を選択",
        "name.wait_for": "{label} の表示を待機",
        "name.assert_enabled": "{label} が有効になるのを待機",
        "name.assert_value": "{label} の値を検証",
        "name.assert_visible": "{label} が表示されていることを検証",
        "name.assert_text": "テキストを検証: {text}",
        "name.extract": "{label} を抽出",
        "name.screenshot": "スクリーンショット {n}",
        "name.switch_tab": "タブ {n} に切り替え",
        "name.new_tab": "{label} を開いて引き継ぐ",
        "name.dialog": "{kind} ダイアログを処理",
        "name.dialog_plain": "ダイアログを処理",
        "name.close_tab": "タブを閉じる",
        "name.recorded_description": "sop record で記録",
        "figure.failure": "失敗現場",
        # index
        "index.title": "実行履歴",
        "index.brand": "sop · run history",
        "index.generated": "{time} に生成 · sop v{v} · 計 {n} 回",
        "index.th_name": "ディレクトリ",
        "index.th_result": "結果",
        "index.th_flows": "フロー",
        "index.th_steps": "ステップ",
        "index.th_duration": "時間",
        "index.th_started": "開始時刻",
        "index.failed_marker": "（失敗 {count}）",
        "index.empty_before": "まだ実行履歴がありません。",
        "index.empty_after": " を実行するとここにレポートが表示されます。",
        "index.status_ok": "成功",
        "index.status_bad": "失敗",
    },
}


def _t(lang: str, key: str, **kwargs: Any) -> str:
    table = _I18N.get(lang, _I18N["zh-CN"])
    raw = table.get(key, _I18N["zh-CN"].get(key, key))
    return raw.format(**kwargs) if kwargs else raw


EMBED_MODES = ("thumbnail", "full", "none")


def report_title(lang: str, flow_name: str | None = None) -> str:
    """报告标题：批量用「批量执行报告」，单流程用 ``sop · <名称>``。"""
    if flow_name:
        return f"sop · {flow_name}"
    return _t(lang, "report.batch_title")


def _status_text(lang: str, status: str) -> str:
    # 先尝试 i18n key，兜底用原 status 本身
    mapped = {
        "passed": "status.passed",
        "failed": "status.failed",
        "warn": "status.warn",
        "skipped": "status.skipped",
        "running": "status.running",
    }.get(status)
    if mapped:
        return _t(lang, mapped)
    return status


# 录制器写进 YAML 的步骤名称模板；仅在展示时翻译，用户自定义名称原样保留。
_NAME_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^打开页面$"), "name.goto"),
    (re.compile(r"^点击 (?P<label>.+)$"), "name.click"),
    (re.compile(r"^输入 (?P<label>.+)$"), "name.fill"),
    (re.compile(r"^选择 (?P<label>.+)$"), "name.select"),
    (re.compile(r"^等待 (?P<label>.+) 出现$"), "name.wait_for"),
    (re.compile(r"^等待 (?P<label>.+) 可用$"), "name.assert_enabled"),
    (re.compile(r"^断言 (?P<label>.+) 的值$"), "name.assert_value"),
    (re.compile(r"^断言 (?P<label>.+) 可见$"), "name.assert_visible"),
    (re.compile(r"^断言文本 (?P<text>.+)$"), "name.assert_text"),
    (re.compile(r"^提取 (?P<label>.+)$"), "name.extract"),
    (re.compile(r"^截图 (?P<n>\d+)$"), "name.screenshot"),
    (re.compile(r"^切换到标签页 (?P<n>\d+)$"), "name.switch_tab"),
    (re.compile(r"^打开并接管 (?P<label>.+)$"), "name.new_tab"),
    (re.compile(r"^处理 (?P<kind>.+) 的对话框$"), "name.dialog"),
    (re.compile(r"^处理对话框$"), "name.dialog_plain"),
    (re.compile(r"^关闭标签$"), "name.close_tab"),
)

_FULL_PAGE_SUFFIX = "-全页"
_FAILURE_SUFFIX = "-失败现场"


def _localize_name(lang: str, text: str) -> str:
    """把录制器生成的固定步骤名称翻成目标语言；命中不了就返回原文。"""
    if not text or lang == "zh-CN":
        return text
    for pattern, key in _NAME_RULES:
        matched = pattern.match(text)
        if matched:
            return _t(lang, key, **matched.groupdict())
    if text == _t("zh-CN", "name.recorded_description"):
        return _t(lang, "name.recorded_description")
    return text


def _shot_label(lang: str, label: str) -> tuple[str, str]:
    """拆掉证据后缀并翻译：返回（名称, 需要追加的后缀文案）。"""
    suffix = ""
    if label.endswith(_FULL_PAGE_SUFFIX):
        label = label[: -len(_FULL_PAGE_SUFFIX)]
    elif label.endswith(_FAILURE_SUFFIX):
        label = label[: -len(_FAILURE_SUFFIX)]
        suffix = f" · {_t(lang, 'figure.failure')}"
    return _localize_name(lang, label), suffix


def _format_duration(seconds: float) -> str:
    if seconds >= 60:
        minutes = int(seconds // 60)
        return f"{minutes}m {seconds - minutes * 60:.1f}s"
    return f"{seconds:.1f}s"


def _relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def _data_uri(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _thumbnail_data_uri(path: Path, size: tuple[int, int] = (480, 320)) -> str | None:
    try:
        with Image.open(path) as image:
            image = image.convert("RGB")
            image.thumbnail(size)
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=72, optimize=True)
        return _data_uri(buffer.getvalue(), "image/jpeg")
    except Exception:
        return None


def _shot_payload(
    shot: Shot, report_dir: Path, embed: str, lang: str
) -> dict[str, Any]:
    label, suffix = _shot_label(lang, shot.label)
    payload: dict[str, Any] = {
        "label": label,
        "suffix": suffix,
        "file": shot.path.name,
        "rel": _relative(shot.path, report_dir),
        "href": _relative(shot.path, report_dir),
        "src": "",
        "full_page": shot.full_page,
    }
    if embed == "none":
        return payload
    if embed == "full":
        try:
            payload["src"] = _data_uri(shot.path.read_bytes(), "image/png")
        except OSError:
            pass
        return payload
    src = _thumbnail_data_uri(shot.path)
    if src:
        payload["src"] = src
    return payload


def _step_payload(step: StepResult, report_dir: Path, embed: str, lang: str) -> dict[str, Any]:
    failure = None
    if step.failure is not None:
        failure = {
            "html_excerpt": step.failure.html_excerpt,
            "console": step.failure.console_text,
            "html_file": _relative(step.failure.html_path, report_dir)
            if step.failure.html_path
            else None,
            "console_file": _relative(step.failure.console_path, report_dir)
            if step.failure.console_path
            else None,
        }
    return {
        "index": step.index,
        "action": step.action,
        "action_label": step.action_label,
        "name": _localize_name(lang, step.name),
        "status": step.status,
        "status_text": _status_text(lang, step.status),
        "duration": step.duration,
        "duration_text": f"{step.duration:.2f}s",
        "attempts": step.attempts,
        "retried": step.attempts > 1,
        "error": step.error,
        "error_detail": step.error_detail,
        "warnings": step.warnings,
        "strategies": step.strategies,
        "targets": step.targets,
        "logs": step.logs,
        "shots": [_shot_payload(shot, report_dir, embed, lang) for shot in step.shots],
        "failure": failure,
    }


def _strategy_name(value: str) -> str:
    return value.split(" > ")[-1]


def _flow_payload(
    flow: FlowResult, report_dir: Path, embed: str, lang: str
) -> dict[str, Any]:
    stats = flow.stats
    strategy_counts: dict[str, int] = {}
    for step in flow.steps:
        for value in step.strategies:
            name = _strategy_name(value)
            strategy_counts[name] = strategy_counts.get(name, 0) + 1
    fallback = sum(count for name, count in strategy_counts.items() if name != "testid")
    total_locators = sum(strategy_counts.values())
    return {
        "name": flow.name,
        "description": _localize_name(lang, flow.description),
        "ok": flow.ok,
        "status": flow.status,
        "status_text": _status_text(lang, flow.status),
        "duration": flow.duration,
        "duration_text": _format_duration(flow.duration),
        "started_text": flow.started_at.strftime("%Y-%m-%d %H:%M:%S"),
        "env": flow.env,
        "base_url": flow.base_url,
        "browser": flow.browser,
        "headed_text": _t(lang, "headed") if flow.headed else _t(lang, "headless"),
        "shots": flow.shots_policy,
        "trace": _relative(flow.trace_path, report_dir) if flow.trace_path else None,
        "run_dir": _relative(flow.run_dir, report_dir),
        "error": flow.error,
        "error_detail": flow.error_detail,
        "warnings": flow.warnings,
        "console_errors": flow.console_errors,
        "stats": stats,
        "strategy_counts": strategy_counts,
        "fallback_count": fallback,
        "fallback_text": (
            f"{fallback / total_locators:.0%}" if total_locators else "-"
        ),
        "steps": [
            _step_payload(step, report_dir, embed, lang) for step in flow.steps
        ],
    }


def _environment(project_root: Path) -> Environment:
    template_dir = project_root / "templates"
    if not (template_dir / "report.html").exists():
        template_dir = Path(__file__).resolve().parent.parent / "templates"
    return Environment(
        loader=FileSystemLoader(str(template_dir)),
        autoescape=select_autoescape(["html"]),
    )


def _strategy_totals(flows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for flow in flows:
        for name, count in flow["strategy_counts"].items():
            counts[name] = counts.get(name, 0) + count
    total = sum(counts.values())
    rows = []
    for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        rows.append(
            {
                "name": name,
                "count": count,
                "share": f"{count / total:.0%}" if total else "-",
                "fallback": name != "testid",
            }
        )
    return rows


def write_report(
    results: list[FlowResult],
    report_path: Path,
    project_root: Path,
    *,
    title: str | None = None,
    embed: str = "thumbnail",
    lang: str = "zh-CN",
) -> Path:
    if embed not in EMBED_MODES:
        raise ValueError(f"embed 必须是 {EMBED_MODES} 之一，收到: {embed}")
    if lang not in LANGS:
        raise ValueError(f"lang 必须是 {LANGS} 之一，收到: {lang}")
    t = _I18N[lang]
    environment = _environment(project_root)
    template = environment.get_template("report.html")

    flows = [
        _flow_payload(result, report_path.parent, embed, lang) for result in results
    ]
    strategy_rows = _strategy_totals(flows)
    fallback_total = sum(row["count"] for row in strategy_rows if row["fallback"])
    locator_total = sum(row["count"] for row in strategy_rows)
    totals = {
        "flows": len(flows),
        "flows_passed": sum(1 for flow in flows if flow["ok"]),
        "flows_failed": sum(1 for flow in flows if not flow["ok"]),
        "steps": sum(flow["stats"]["total"] for flow in flows),
        "passed": sum(flow["stats"]["passed"] for flow in flows),
        "failed": sum(flow["stats"]["failed"] for flow in flows),
        "warn": sum(flow["stats"]["warn"] for flow in flows),
        "skipped": sum(flow["stats"]["skipped"] for flow in flows),
        "duration_text": _format_duration(sum(flow["duration"] for flow in flows)),
        "ok": all(flow["ok"] for flow in flows),
        "strategies": strategy_rows,
        "fallback_rate": (
            f"{fallback_total / locator_total:.0%}" if locator_total else "-"
        ),
    }
    actual_title = title or _t(lang, "report.title")
    html = template.render(
        lang=lang,
        _t=t,
        title=actual_title,
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        tool_version=__version__,
        batch=len(flows) > 1,
        flows=flows,
        totals=totals,
        embed=embed,
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(html, encoding="utf-8")
    for result in results:
        result.report_path = report_path
    return report_path


def write_index(
    runs_dir: Path, project_root: Path | None = None, lang: str = "zh-CN"
) -> Path | None:
    """生成 runs/index.html：按时间倒序列出已有报告。"""
    if not runs_dir.is_dir():
        return None
    if lang not in LANGS:
        raise ValueError(f"lang 必须是 {LANGS} 之一，收到: {lang}")
    project_root = project_root or runs_dir.parent
    entries: list[dict[str, Any]] = []
    for child in sorted(runs_dir.iterdir(), key=lambda path: path.name, reverse=True):
        if not child.is_dir():
            continue
        report = child / "report.html"
        if not report.exists():
            continue
        try:
            results = load_results(child)
        except (OSError, ValueError, FileNotFoundError):
            continue
        steps = sum(result.stats["total"] for result in results)
        passed = sum(result.stats["passed"] for result in results)
        failed = sum(result.stats["failed"] for result in results)
        entries.append(
            {
                "name": child.name,
                "link": f"{child.name}/report.html",
                "status": "ok" if all(result.ok for result in results) else "bad",
                "status_text": _status_text(
                    lang, "passed" if all(result.ok for result in results) else "failed"
                ),
                "flows": len(results),
                "flows_passed": sum(1 for result in results if result.ok),
                "steps": steps,
                "steps_passed": passed,
                "steps_failed": failed,
                "duration_text": _format_duration(
                    sum(result.duration for result in results)
                ),
                "started_text": max(
                    (result.started_at for result in results),
                    default=datetime.now(),
                ).strftime("%Y-%m-%d %H:%M:%S"),
            }
        )

    t = _I18N[lang]
    environment = _environment(project_root)
    template = environment.get_template("index.html")
    html = template.render(
        lang=lang,
        _t=t,
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        tool_version=__version__,
        entries=entries,
    )
    target = runs_dir / "index.html"
    target.write_text(html, encoding="utf-8")
    return target
