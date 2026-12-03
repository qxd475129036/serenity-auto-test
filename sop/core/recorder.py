"""浏览器操作录制器：把真实点击/输入转换成现有流程 YAML。

录制器只负责采集事件、挑选定位并生成数据；执行仍然由 core.engine 完成，
不引入第二套执行内核，也不改变现有流程 schema。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal
from urllib.parse import urlparse

import yaml
from pydantic import ValidationError
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page, sync_playwright

from .config import EnvConfig
from .console import Console
from .errors import ConfigError, FlowError
from .locator import ARIA_ROLES, FrameSpec, Target
from .models import load_flow, load_page_module, validate_flow
from .redact import slugify

_SENSITIVE_FIELD = re.compile(r"(pass|secret|token|key|credential)", re.IGNORECASE)
_ALNUM_TOKEN = re.compile(r"^[A-Za-z0-9+/=_\-]+$")
_HEX_TOKEN = re.compile(r"^[0-9a-fA-F]+$")


def is_dynamic_text(value: str) -> bool:
    """判断文本是否更像随机数据（密文、token、纯数字 ID），不适合做 text 定位。"""
    text = value.strip()
    if not text or re.search(r"\s", text):
        return False
    if re.fullmatch(r"\d{4,}", text):
        return True
    if len(text) < 24:
        return False
    if _HEX_TOKEN.fullmatch(text):
        return True
    if _ALNUM_TOKEN.fullmatch(text):
        return any(char.isdigit() for char in text) and any(
            char.isalpha() for char in text
        )
    return False


def _selector_hint(css: str) -> str:
    """从 CSS 中提取一个可读名字；没有稳定信息时用短哈希。"""
    id_match = re.search(r"#([A-Za-z_][\w-]*)", css)
    if id_match:
        return id_match.group(1)
    attr_match = re.search(r"\[([\w-]+)=[\"']([^\"']+)[\"']\]", css)
    if attr_match:
        return attr_match.group(2)
    return "css-" + hashlib.md5(css.encode("utf-8")).hexdigest()[:8]


@dataclass
class Descriptor:
    """浏览器脚本回传的元素特征。"""

    testid: str | None = None
    role: str | None = None
    name: str | None = None
    text: str | None = None
    css: str | None = None
    xpath: str | None = None
    field_name: str | None = None
    input_type: str | None = None
    frame_name: str | None = None
    frame_url: str | None = None
    is_top: bool = True
    form: bool = False
    counts: dict[str, int] = field(default_factory=dict)
    scopes: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "Descriptor":
        def text(key: str, limit: int = 200) -> str | None:
            value = payload.get(key)
            if not isinstance(value, str):
                return None
            value = " ".join(value.split())
            return value[:limit] or None

        raw_counts = payload.get("counts")
        counts: dict[str, int] = {}
        if isinstance(raw_counts, dict):
            for key, value in raw_counts.items():
                if isinstance(value, int):
                    counts[str(key)] = value

        scopes: list[dict[str, Any]] = []
        raw_scopes = payload.get("scopes")
        if isinstance(raw_scopes, list):
            for item in raw_scopes[:3]:
                if not isinstance(item, dict):
                    continue
                target = item.get("target")
                if not isinstance(target, dict):
                    continue
                scope_counts: dict[str, int] = {}
                raw_scope_counts = item.get("counts")
                if isinstance(raw_scope_counts, dict):
                    for key, value in raw_scope_counts.items():
                        if isinstance(value, int):
                            scope_counts[str(key)] = value
                scopes.append({"target": target, "counts": scope_counts})

        return cls(
            testid=text("testid"),
            role=text("role", 40),
            name=text("name", 80),
            text=text("text", 200),
            css=text("css", 2000),
            xpath=text("xpath", 2000),
            field_name=text("fieldName", 80),
            input_type=text("inputType", 20),
            frame_name=text("frameName", 200),
            frame_url=text("frameUrl", 1000),
            is_top=bool(payload.get("isTop", True)),
            form=bool(payload.get("form", False)),
            counts=counts,
            scopes=scopes,
        )

    def label(self) -> str:
        if self.testid:
            return self.testid
        if self.name and not is_dynamic_text(self.name):
            return self.name
        if self.text and not is_dynamic_text(self.text):
            return self.text
        if self.css:
            hint = _selector_hint(self.css)
            return hint if len(hint) <= 40 else "元素"
        if self.xpath:
            return "xpath-" + hashlib.md5(self.xpath.encode("utf-8")).hexdigest()[:8]
        return "元素"


def _frame_spec(descriptor: Descriptor) -> FrameSpec | None:
    if descriptor.is_top:
        return None
    if descriptor.frame_name:
        return FrameSpec(name=descriptor.frame_name)
    if descriptor.frame_url:
        return FrameSpec(url=descriptor.frame_url)
    return None


def _scoped_within(
    descriptor: Descriptor, role_ok: bool, text_ok: bool
) -> Target | None:
    """语义策略全局有歧义时，挑一个能让它们唯一命中的祖先作为 within。"""
    if descriptor.testid and descriptor.counts.get("testid") in (None, 1):
        return None

    counts: list[int | None] = []
    if role_ok:
        counts.append(descriptor.counts.get("role"))
    if text_ok:
        counts.append(descriptor.counts.get("text"))
    if not counts:
        return None
    if any(count == 1 for count in counts):
        return None

    for scope in descriptor.scopes:
        raw_target = scope.get("target")
        scope_counts = scope.get("counts")
        if not isinstance(raw_target, dict) or not isinstance(scope_counts, dict):
            continue
        try:
            target = Target.model_validate(raw_target)
        except ValidationError:
            continue
        if (role_ok and scope_counts.get("role") == 1) or (
            text_ok and scope_counts.get("text") == 1
        ):
            return target
    return None


def choose_target(descriptor: Descriptor) -> Target:
    """把同一元素的多条定位策略合并进一个 Target，执行时按优先级兜底。

    不再在录制期只挑一条策略：testid / role+name / text / xpath / css 会一起写入，
    执行器先试高优先级策略，未命中或歧义时再试下一条；旧版单策略 target 仍可直接执行。
    """
    name = descriptor.name
    role_ok = bool(
        descriptor.role
        and name
        and descriptor.role in ARIA_ROLES
        and not is_dynamic_text(name)
    )
    text_ok = bool(descriptor.text and not is_dynamic_text(descriptor.text))

    fields: dict[str, Any] = {}
    if descriptor.testid:
        fields["testid"] = descriptor.testid
    if role_ok:
        fields["role"] = descriptor.role
        fields["name"] = name
    if text_ok:
        fields["text"] = descriptor.text
    if descriptor.xpath:
        fields["xpath"] = descriptor.xpath
    if descriptor.css:
        fields["css"] = descriptor.css

    if not fields:
        raise FlowError(f"无法为元素生成定位描述: {descriptor}")
    if role_ok or text_ok:
        fields["exact"] = True

    within = _scoped_within(descriptor, role_ok, text_ok)
    if within is not None:
        fields["within"] = within
    frame = _frame_spec(descriptor)
    if frame is not None:
        fields["frame"] = frame

    try:
        return Target(**fields)
    except ValidationError as exc:
        raise FlowError(f"无法为元素生成定位描述: {descriptor}（{exc}）") from exc


def target_key(target: Target) -> str:
    data = target.model_dump(exclude_none=True, exclude_defaults=True, mode="json")
    return json.dumps(data, sort_keys=True, ensure_ascii=False)


# ---------------------------------------------------------------- 页面对象复用


class PageObjectIndex:
    """把录制到的定位匹配回 pages/<module>.py 里的常量。"""

    def __init__(
        self, project_root: Path, modules: list[str], console: Console
    ) -> None:
        self._exact: dict[str, tuple[str, str]] = {}
        self._by_testid: dict[str, tuple[str, str]] = {}
        self._by_role: dict[tuple[str, str], tuple[str, str]] = {}
        self._names: set[str] = set()

        for raw in modules:
            module_name = raw[7:] if raw.startswith("pages.") else raw
            try:
                module = load_page_module(module_name, project_root)
            except FlowError as exc:
                console.warn(f"页面对象加载失败: {exc}")
                continue
            for const, value in vars(module).items():
                if const.startswith("_") or not isinstance(value, dict):
                    continue
                try:
                    target = Target.model_validate(value)
                except ValidationError:
                    continue
                name = const
                if name in self._names:
                    name = f"{module_name}.{const}"
                self._names.add(name)
                spec = f"pages.{module_name}.{const}"
                entry = (name, spec)
                self._exact.setdefault(target_key(target), entry)
                if target.testid:
                    self._by_testid.setdefault(target.testid, entry)
                if target.role and target.name:
                    self._by_role.setdefault((target.role, target.name), entry)

    def match(self, target: Target) -> tuple[str, str] | None:
        found = self._exact.get(target_key(target))
        if found:
            return found
        if target.frame is not None or target.within is not None:
            # 页面对象常量通常没有 frame/within，不能为了复用丢掉作用域
            return None
        if target.testid:
            found = self._by_testid.get(target.testid)
            if found:
                return found
        if target.role and target.name:
            return self._by_role.get((target.role, target.name))
        return None


# ---------------------------------------------------------------- 步骤与 YAML


class StepBuilder:
    """把录制事件累积成流程步骤，并去重 locators。"""

    def __init__(self, page_objects: PageObjectIndex | None = None) -> None:
        self.page_objects = page_objects
        self.locators: dict[str, Any] = {}
        self.steps: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self._index: dict[str, str] = {}
        self._last_fill: str | None = None

    def register(self, target: Target) -> str:
        if self.page_objects is not None:
            matched = self.page_objects.match(target)
            if matched is not None:
                name, spec = matched
                self.locators.setdefault(name, spec)
                return name

        key = target_key(target)
        if key in self._index:
            return self._index[key]

        name = self._unique_name(target)
        self._index[key] = name
        self.locators[name] = target.model_dump(
            exclude_none=True, exclude_defaults=True, mode="json"
        )
        return name

    def _unique_name(self, target: Target) -> str:
        parts: list[str] = []
        if target.within is not None:
            parts.append(self._scope_name(target.within))
        parts.append(self._target_name(target))
        base = slugify("-".join(part for part in parts if part), limit=60) or "target"
        name = base
        counter = 2
        while name in self.locators:
            name = f"{base}-{counter}"
            counter += 1
        return name

    def _scope_name(self, scope: Target) -> str:
        if scope.testid:
            return scope.testid
        if scope.css:
            return _selector_hint(scope.css)
        if scope.role and scope.name:
            return f"{scope.role}-{scope.name}"
        return "scope"

    def _target_name(self, target: Target) -> str:
        if target.testid:
            return target.testid
        if target.role and target.name:
            return f"{target.role}-{target.name}"
        if target.text:
            return target.text
        if target.css:
            return _selector_hint(target.css)
        if target.xpath:
            return "xpath-" + hashlib.md5(
                target.xpath.encode("utf-8")
            ).hexdigest()[:8]
        return "target"

    def add_after_click(self, target: Target, step: dict[str, Any]) -> None:
        """把异步等待插到最近一次同目标点击之后。"""
        ref = self.register(target)
        step = {"target": ref, **step}
        for index in range(len(self.steps) - 1, -1, -1):
            current = self.steps[index]
            if current.get("action") == "click" and current.get("target") == ref:
                self.steps.insert(index + 1, step)
                self._last_fill = None
                return
        self.steps.append(step)
        self._last_fill = None

    def add(
        self,
        action: str,
        *,
        name: str,
        target: Target | None = None,
        **params: Any,
    ) -> dict[str, Any]:
        step: dict[str, Any] = {"action": action, "name": name}
        if target is not None:
            step["target"] = self.register(target)
        step.update(params)
        self.steps.append(step)
        self._last_fill = None
        return step

    def add_fill(self, target: Target, value: str, name: str) -> None:
        ref = self.register(target)
        if (
            self._last_fill == ref
            and self.steps
            and self.steps[-1]["action"] == "fill"
        ):
            self.steps[-1]["value"] = value
            self.steps[-1]["name"] = name
            return
        self.steps.append(
            {"action": "fill", "name": name, "target": ref, "value": value}
        )
        self._last_fill = ref

    def flow_data(
        self,
        *,
        name: str,
        env_name: str,
        include_steps: list[str],
        description: str,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "version": 1,
            "name": name,
            "description": description,
            "env": env_name,
        }
        if include_steps:
            data["include_steps"] = list(include_steps)
        if self.locators:
            data["locators"] = self.locators
        data["steps"] = self.steps
        return data


class ValuePolicy:
    """把敏感输入转换成模板变量；非敏感字段一律保留字面量。"""

    def __init__(self, env: EnvConfig, warn: Callable[[str], None]) -> None:
        self.env = env
        self.warn = warn
        self._reverse: dict[str, str] = {}
        try:
            values = env.resolved_vars()
        except ConfigError:
            # 录制密码等变量可能尚未设置；不影响生成 {{env.xxx}} 占位
            values = {}
        for key, value in values.items():
            if isinstance(value, (str, int, float)):
                text = str(value)
                if len(text) >= 2 and text not in self._reverse:
                    self._reverse[text] = key

    @staticmethod
    def _placeholder(key: str) -> str:
        return "{{env." + key + "}}"

    @staticmethod
    def _field_key(name: str) -> str:
        key = re.sub(r"[^0-9A-Za-z_]+", "_", name).strip("_").lower()
        return key or "secret"

    def is_sensitive(self, field_name: str | None, input_type: str | None) -> bool:
        name = (field_name or "").strip().lower()
        return (input_type or "").lower() == "password" or bool(
            _SENSITIVE_FIELD.search(name)
        )

    def for_input(
        self, value: str, field_name: str | None, input_type: str | None
    ) -> str:
        if not self.is_sensitive(field_name, input_type):
            # 普通测试数据不做按值反查，避免把用户名/明文意外绑定到密码
            return value

        if value and value in self._reverse:
            return self._placeholder(self._reverse[value])

        key = self._field_key(field_name or "")
        if key not in self.env.vars:
            self.warn(
                f"敏感输入未在 env 中找到变量，已写入 "
                f"{{{{env.{key}}}}} 占位；"
                f"请先在 configs/env.{self.env.name}.yaml 中补充 {key}"
            )
        return self._placeholder(key)


# ---------------------------------------------------------------- 录制器


@dataclass
class RecordOptions:
    url: str
    out: Path
    env_name: str = "dev"
    name: str | None = None
    include_steps: list[str] = field(default_factory=list)
    page_objects: list[str] = field(default_factory=list)
    browser: str = "chromium"
    storage_state: str | None = None
    # 测试用：无头录制，且不经过真实桌面操作
    headless: bool = False


DialogDecision = tuple[Literal["accept", "dismiss"], str | None]
# 参数依次为弹窗类型、消息、prompt 默认值；返回决定与 prompt 输入值。
DialogDecider = Callable[[str, str, str], DialogDecision]


class Recorder:
    def __init__(
        self,
        project_root: Path,
        env: EnvConfig,
        console: Console | None = None,
        *,
        dialog_decider: DialogDecider | None = None,
    ) -> None:
        self.project_root = project_root
        self.env = env
        self.console = console or Console()
        self.dialog_decider = dialog_decider
        self.options: RecordOptions | None = None
        self.page_objects: PageObjectIndex | None = None
        self.builder: StepBuilder | None = None
        self.values: ValuePolicy | None = None
        self.page: Page | None = None
        self.done = False
        self.validation_ok = True
        self._shot_count = 0
        self._warned: set[str] = set()
        self._variables: list[tuple[str, str]] = []
        self._async_seen: set[str] = set()
        self._goto_raw: str | None = None
        # 最近一次产生录制事件的页面；跨标签页时据此补 switch_tab。
        self._record_page: Page | None = None
        # 已绑定 dialog 的页面，避免 context 的 page 事件与显式绑定重复注册。
        self._bound_pages: set[Page] = set()
        # 最近一次点击步骤；若该点击随后触发原生弹窗，会原地改写成 dialog 步骤。
        self._pending_click: tuple[dict[str, Any], str] | None = None

    # ---- 事件 ----
    def _warn(self, message: str) -> None:
        if message in self._warned:
            return
        self._warned.add(message)
        if self.builder is not None:
            self.builder.warnings.append(message)
        self.console.warn(message)

    def _on_event(self, source: dict[str, Any], payload: Any) -> Any:
        try:
            self._sync_page(source, payload)
            return self._handle(payload)
        except Exception as exc:  # noqa: BLE001 - 录制过程中不能因为单个事件崩掉
            self._warn(f"录制事件处理失败: {exc}")
            return None

    def _sync_page(self, source: dict[str, Any], payload: Any) -> None:
        """事件来自另一个标签页时补一条 switch_tab，保证回放跑在正确页面。"""
        if self.builder is None or not isinstance(source, dict):
            return
        # 浮层控制类事件不产生页面动作，不应触发切换
        if not isinstance(payload, dict) or payload.get("type") in {
            "stop",
            "delete_variable",
            "async_ready",
        }:
            return
        page = source.get("page")
        if not isinstance(page, Page):
            return
        if self._record_page is None:
            self._record_page = page
            return
        if page is self._record_page:
            return
        pages = page.context.pages
        if page not in pages:
            return
        self._record_page = page
        index = pages.index(page) + 1
        self.builder.add("switch_tab", name=f"切换到标签页 {index}", index=index)

    def _vars_payload(self, source: Any = None) -> dict[str, Any]:
        """浮层变量列表面板的数据源；跨页面导航后由页面脚本重新拉取。"""
        return {
            "vars": [
                {"name": name, "value": value} for name, value in self._variables
            ]
        }

    def _handle(self, payload: Any) -> Any:
        if not isinstance(payload, dict) or self.builder is None or self.values is None:
            return

        kind = payload.get("type")
        if kind != "click":
            # 弹窗必须紧跟触发它的点击；其他事件出现后不再回连旧点击。
            self._pending_click = None
        if kind == "stop":
            self.done = True
            return
        if kind == "screenshot":
            self._shot_count += 1
            self.builder.add("screenshot", name=f"截图 {self._shot_count}")
            return
        if kind == "delete_variable":
            self._delete_variable(payload.get("name"))
            return

        descriptor = Descriptor.from_payload(payload.get("target") or {})
        target = choose_target(descriptor)

        if kind == "click":
            step = self.builder.add(
                "click", name=f"点击 {descriptor.label()}", target=target
            )
            self._pending_click = (step, descriptor.label())
        elif kind == "fill":
            raw_value = payload.get("value")
            text = "" if raw_value is None else str(raw_value)
            # 浮层变量面板点击写入时会显式带上变量名，优先于按值反查，
            # 这样空值和短值也能稳定录成 {{变量}}。
            variable = self._known_variable(payload.get("variable"))
            if variable is None:
                variable = self._variable_for_value(text)
            source = payload.get("source")
            if variable is None and isinstance(source, dict):
                variable = self._ensure_variable(Descriptor.from_payload(source), text)
            if variable is not None:
                value = "{{" + variable + "}}"
            else:
                value = self.values.for_input(
                    text, descriptor.field_name, descriptor.input_type
                )
            self.builder.add_fill(target, value, f"输入 {descriptor.label()}")
        elif kind == "extract":
            name = self._add_extract(payload, descriptor, target)
            return {"type": "extract", "name": name}
        elif kind == "async_ready":
            key = target_key(target)
            if key in self._async_seen:
                return
            self._async_seen.add(key)
            self.builder.add_after_click(
                target,
                {
                    "action": "assert",
                    "name": f"等待 {descriptor.label()} 可用",
                    "state": "enabled",
                },
            )
        elif kind == "select":
            label = str(payload.get("label") or "").strip()
            if label:
                self.builder.add(
                    "select",
                    name=f"选择 {label}",
                    target=target,
                    label=label,
                )
            else:
                self.builder.add(
                    "select",
                    name=f"选择 {descriptor.label()}",
                    target=target,
                    value=str(payload.get("value") or ""),
                )
        elif kind == "wait_for":
            self.builder.add(
                "wait_for",
                name=f"等待 {descriptor.label()} 出现",
                target=target,
                state="visible",
            )
        elif kind == "assert":
            if payload.get("value") is not None:
                value = self._template_value(
                    str(payload.get("value") or ""), descriptor
                )
                self.builder.add(
                    "assert",
                    name=f"断言 {descriptor.label()} 的值",
                    target=target,
                    value=value,
                )
            else:
                text = str(payload.get("text") or "").strip()
                if text:
                    self.builder.add(
                        "assert",
                        name=f"断言文本 {text[:40]}",
                        target=target,
                        text=text,
                    )
                else:
                    self.builder.add(
                        "assert",
                        name=f"断言 {descriptor.label()} 可见",
                        target=target,
                        state="visible",
                    )

    def _template_value(self, value: str, descriptor: Descriptor) -> str:
        """优先引用已提取的变量，其次按敏感值规则处理。"""
        variable = self._variable_for_value(value)
        if variable is not None:
            return "{{" + variable + "}}"
        assert self.values is not None
        return self.values.for_input(
            value, descriptor.field_name, descriptor.input_type
        )

    def _delete_variable(self, name: Any) -> None:
        """删除浮层变量列表中的单个变量，并移除对应的 extract 步骤。"""
        if not isinstance(name, str) or not name or self.builder is None:
            return
        if not any(stored_name == name for stored_name, _ in self._variables):
            return
        self._variables = [item for item in self._variables if item[0] != name]
        for index in range(len(self.builder.steps) - 1, -1, -1):
            step = self.builder.steps[index]
            if step.get("action") == "extract" and step.get("as") == name:
                self.builder.steps.pop(index)
                break

    def _bind_page(self, page: Page) -> None:
        if page in self._bound_pages:
            return
        self._bound_pages.add(page)
        page.on("dialog", self._on_dialog)

    def _on_new_page(self, page: Page) -> None:
        """新标签页：绑定弹窗处理，并尝试把触发它的点击改写成 new_tab。"""
        self._bind_page(page)
        # context.new_page() 自身也会触发 page 事件；首个页面由 _run 负责初始化。
        if self._record_page is None or self._record_page is page:
            return
        self.page = page
        if self._convert_pending_click(page):
            self.console.line("检测到新标签页，已接管并继续录制")
        else:
            self.console.line("检测到新标签页，右下角浮层已就绪")

    def _convert_pending_click(self, page: Page) -> bool:
        """把刚触发弹窗的 click 步骤改写成 new_tab，回放时用 expect_page 等新页面。"""
        if self.builder is None or self._pending_click is None:
            return False
        step, label = self._pending_click
        self._pending_click = None
        if not self.builder.steps or self.builder.steps[-1] is not step:
            return False
        if step.get("action") != "click":
            return False
        step["action"] = "new_tab"
        step["name"] = f"打开并接管 {label}"
        self._record_page = page
        return True

    def _on_dialog(self, dialog: Any) -> None:
        """录制时询问用户如何处理原生弹窗，并把决策写回触发它的点击步骤。"""
        kind = str(getattr(dialog, "type", "") or "")
        message = str(getattr(dialog, "message", "") or "")
        default_value = str(getattr(dialog, "default_value", "") or "")
        decision: Literal["accept", "dismiss"] = "dismiss"
        prompt_text: str | None = None

        if kind in {"alert", "confirm", "prompt"}:
            try:
                decision, prompt_text = self._choose_dialog(
                    kind, message, default_value
                )
            except Exception as exc:  # noqa: BLE001 - 不能让弹窗处理拖垮录制
                self._warn(f"处理浏览器弹窗失败，已取消: {exc}")
        else:
            self._warn(f"未支持的浏览器弹窗类型 {kind!r}，已取消")

        if decision == "dismiss":
            prompt_text = None
        elif kind == "prompt" and prompt_text is None:
            prompt_text = default_value

        try:
            if decision == "accept":
                if kind == "prompt":
                    dialog.accept(prompt_text)
                else:
                    dialog.accept()
            else:
                dialog.dismiss()
        except PlaywrightError as exc:
            self._warn(f"处理浏览器弹窗失败: {exc}")
            return

        if kind in {"alert", "confirm", "prompt"}:
            self._attach_dialog_step(kind, decision, prompt_text)

    def _choose_dialog(
        self, kind: str, message: str, default_value: str
    ) -> DialogDecision:
        if self.dialog_decider is not None:
            decision, prompt_text = self.dialog_decider(kind, message, default_value)
            if decision not in {"accept", "dismiss"}:
                raise ValueError(f"未知弹窗决策: {decision!r}")
            return decision, prompt_text

        self.console.line()
        self.console.line(f"浏览器弹窗 [{kind}] {message}")
        if kind == "prompt":
            self.console.line(
                f"输入确定时填写的文本（回车使用默认值 {default_value!r}，"
                "输入 c 取消）"
            )
        else:
            self.console.line("回车=确定，输入 c=取消")
        try:
            raw = input("> ")
        except EOFError:
            self._warn("终端不可交互，浏览器弹窗按取消处理")
            return "dismiss", None
        if raw.strip().lower() in {"c", "cancel", "取消"}:
            return "dismiss", None
        if kind == "prompt":
            return "accept", raw if raw != "" else default_value
        return "accept", None

    def _attach_dialog_step(
        self,
        kind: str,
        decision: Literal["accept", "dismiss"],
        prompt_text: str | None,
    ) -> None:
        if self.builder is None:
            return
        pending, self._pending_click = self._pending_click, None
        if pending is None:
            self._warn(
                f"浏览器弹窗（{kind}）不是由点击触发，未写入 dialog 步骤"
            )
            return
        step, label = pending
        if not any(item is step for item in self.builder.steps):
            return
        step["action"] = "dialog"
        step["name"] = f"处理 {label} 的对话框" if label else "处理对话框"
        step["decision"] = decision
        if prompt_text is not None:
            step["prompt_text"] = prompt_text

    def _known_variable(self, name: Any) -> str | None:
        if not isinstance(name, str) or not name:
            return None
        if any(stored_name == name for stored_name, _ in self._variables):
            return name
        return None

    def _variable_for_value(self, value: str) -> str | None:
        if len(value) < 2:
            return None
        for name, stored in reversed(self._variables):
            if stored and stored == value:
                return name
        return None

    def _ensure_variable(self, source: Descriptor, value: str) -> str:
        """粘贴到另一个输入框时，自动补一条 extract 并返回变量名。"""
        assert self.builder is not None
        variable = self._variable_for_value(value)
        if variable is not None:
            return variable
        target = choose_target(source)
        name = self._variable_name(source)
        self._variables.append((name, value))
        params: dict[str, Any] = {"as": name}
        if source.form:
            params["attr"] = "value"
        self.builder.add(
            "extract",
            name=f"提取 {source.label()}",
            target=target,
            **params,
        )
        return name

    def _add_extract(
        self, payload: dict[str, Any], descriptor: Descriptor, target: Target
    ) -> str:
        assert self.builder is not None
        raw_value = payload.get("value")
        value = "" if raw_value is None else str(raw_value)
        name = self._variable_name(descriptor)
        self._variables.append((name, value))
        params: dict[str, Any] = {"as": name}
        if bool(payload.get("form")):
            params["attr"] = "value"
        self.builder.add(
            "extract",
            name=f"提取 {descriptor.label()}",
            target=target,
            **params,
        )
        return name

    def _variable_name(self, descriptor: Descriptor) -> str:
        base = descriptor.field_name or ""
        base = re.sub(r"[^0-9A-Za-z_]+", "_", base).strip("_").lower()
        if not base or not base[0].isalpha():
            base = f"value{len(self._variables) + 1}"
        name = base
        counter = 2
        existing = {item[0] for item in self._variables}
        while name in existing:
            name = f"{base}_{counter}"
            counter += 1
        return name

    # ---- 录制主流程 ----
    def run(
        self,
        options: RecordOptions,
        on_ready: Callable[[Page], None] | None = None,
        *,
        playwright: Any = None,
    ) -> Path:
        if playwright is not None:
            return self._run(playwright, options, on_ready)
        with sync_playwright() as session:
            return self._run(session, options, on_ready)

    def _run(
        self,
        playwright: Any,
        options: RecordOptions,
        on_ready: Callable[[Page], None] | None,
    ) -> Path:
        self.options = options
        self.page_objects = PageObjectIndex(
            self.project_root, options.page_objects, self.console
        )
        self.builder = StepBuilder(self.page_objects)
        self.values = ValuePolicy(self.env, self._warn)

        out = options.out
        if not out.is_absolute():
            out = self.project_root / out

        browser_type = getattr(playwright, options.browser, None)
        if browser_type is None:
            raise FlowError(f"不支持的浏览器: {options.browser}")
        browser = browser_type.launch(
            headless=options.headless, slow_mo=self.env.browser.slow_mo
        )
        context_kwargs: dict[str, Any] = {
            "viewport": self.env.browser.viewport_dict(),
            "locale": self.env.browser.locale,
        }
        state_value = options.storage_state or self.env.storage_state
        if state_value:
            state_path = Path(state_value)
            if not state_path.is_absolute():
                state_path = self.project_root / state_path
            if state_path.exists():
                context_kwargs["storage_state"] = str(state_path)

        context = browser.new_context(**context_kwargs)
        # 绑定与采集脚本挂到 context：新标签页与所有 iframe 自动生效
        context.expose_binding("__sop_emit", self._on_event)
        context.expose_binding("__sop_vars", self._vars_payload)
        context.add_init_script(
            build_init_script(self.env.browser.test_id_attribute, overlay=True)
        )
        context.on("page", self._on_new_page)

        page = context.new_page()
        self.page = page
        self._record_page = page
        self._bind_page(page)

        self.console.header(f"sop record · {options.url} · {options.browser}")
        self.console.line(
            "在浏览器里正常操作；右下角浮层可截图/等待/断言/提取/结束，"
            "新弹出的标签页同样有浮层并会自动补 new_tab/switch_tab 步骤；"
            "提取的变量会列在浮层按钮上方（最多完整显示 10 条，超出可滚动），"
            "点击可填入当前输入框，点 × 可删除；"
            "遇到 alert/confirm/prompt 会在终端询问确定/取消；"
            "快捷键 Alt+S / Alt+W / Alt+A / Alt+X / Alt+E。"
        )
        self.console.line()

        page.goto(options.url, wait_until="domcontentloaded", timeout=60_000)
        self._goto_raw = options.url
        self.builder.add("goto", name="打开页面", url=self._template_url(options.url))

        if on_ready is not None:
            on_ready(page)

        try:
            while not self.done:
                live = [item for item in context.pages if not item.is_closed()]
                if not live:
                    break
                try:
                    live[-1].wait_for_timeout(150)
                except PlaywrightError:
                    continue
        except KeyboardInterrupt:
            self.console.warn("录制已中断，保存已录内容")

        result = self._write(options, out)

        try:
            context.close()
        except PlaywrightError:
            pass
        try:
            browser.close()
        except PlaywrightError:
            pass

        return result

    def _template_url(self, url: str) -> str:
        base = (self.env.base_url or "").rstrip("/")
        if base and url == base:
            return "{{env.base_url}}"
        if base and url.startswith(base + "/"):
            return "{{env.base_url}}" + url[len(base) :]
        return url

    def _write(self, options: RecordOptions, out: Path) -> Path:
        assert self.builder is not None
        name = options.name or slugify(out.stem or "recorded")
        data = self.builder.flow_data(
            name=name,
            env_name=options.env_name,
            include_steps=options.include_steps,
            description="由 sop record 录制",
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=1000),
            encoding="utf-8",
        )
        self.console.line()
        self.console.line(f"已写入流程: {out}")

        try:
            flow = load_flow(out, self.project_root)
        except FlowError as exc:
            self.validation_ok = False
            self.console.error(f"录制结果校验失败:\n{exc}")
            return out

        problems = validate_flow(flow, self.project_root)
        if problems:
            self.validation_ok = False
            for problem in problems:
                self.console.error(problem)
        else:
            self.console.line(
                self.console.green(f"✔ dry-run 通过：{len(flow.steps)} 步")
            )

        try:
            shown = out.relative_to(self.project_root)
        except ValueError:
            shown = out
        self.console.line(f"运行: sop run {shown} --env {options.env_name}")

        self._print_env_hint(options.env_name)
        return out

    def _print_env_hint(self, env_name: str) -> None:
        """说明 goto 是否复用了 env.base_url，以及应该配置哪个 env 文件。"""
        if not self._goto_raw:
            return
        base = (self.env.base_url or "").rstrip("/")
        if base and (
            self._goto_raw == base or self._goto_raw.startswith(base + "/")
        ):
            return

        origin = urlparse(self._goto_raw)
        suggested = f"{origin.scheme}://{origin.netloc}" if origin.netloc else self._goto_raw
        self.console.warn(
            f"goto 使用 {self._goto_raw}，与 env.{env_name}.base_url 不一致；"
            f"建议在 configs/env.{env_name}.yaml 配置 base_url: {suggested}"
        )


# ---------------------------------------------------------------- 页面脚本


def build_init_script(test_id_attribute: str, *, overlay: bool = True) -> str:
    """生成注入到每个页面/iframe 的采集脚本。"""
    attr = json.dumps(test_id_attribute)
    return (
        _INIT_SCRIPT.replace("__SOP_TESTID_ATTR__", attr)
        .replace("__SOP_OVERLAY_ATTR__", json.dumps("data-sop-overlay"))
        .replace("__SOP_OVERLAY_ENABLED__", "true" if overlay else "false")
    )


_INIT_SCRIPT = r"""
(() => {
  if (window.__sopInstalled) return;
  window.__sopInstalled = true;

  const ATTR = __SOP_TESTID_ATTR__;
  const OVERLAY = __SOP_OVERLAY_ATTR__;
  const SHOW_OVERLAY = __SOP_OVERLAY_ENABLED__;
  const isTop = window.top === window;

  let mode = null;
  let recorded = 0;
  let overlayStatus = null;
  let overlayVarTitle = null;
  let overlayVarList = null;
  let lastEditable = null;
  let lastClickAt = 0;
  const inputTimers = new WeakMap();
  const suppressedUntil = new WeakMap();
  // 提取模式下用 elementFromPoint 取鼠标指向的元素，绕过 disabled 控件不派发 click 的限制
  let mouseX = 0;
  let mouseY = 0;
  let highlightEl = null;
  let highlightOrigOutline = '';

  const collapse = (value) => String(value || '').replace(/\s+/g, ' ').trim();

  function emit(type, target, extra, silent) {
    const payload = Object.assign({
      type,
      isTop,
      frameName: window.name || '',
      frameUrl: location.href
    }, extra || {});
    if (target) payload.target = target;
    let pending = null;
    try { pending = window.__sop_emit(payload); } catch (error) {}
    if (!silent) {
      recorded += 1;
      if (overlayStatus) overlayStatus.textContent = '已记录 ' + recorded + ' 个动作';
    }
    return pending;
  }

  function afterEmit(pending, callback) {
    if (pending && typeof pending.then === 'function') {
      pending.then(callback, callback);
    } else {
      callback();
    }
  }

  function isDynamicValue(value) {
    const text = collapse(value);
    if (!text || /\s/.test(text)) return false;
    if (/^\d{4,}$/.test(text)) return true;
    if (text.length < 24) return false;
    if (/^[0-9a-fA-F]+$/.test(text)) return true;
    if (/^[A-Za-z0-9+/=_-]+$/.test(text)) {
      return /\d/.test(text) && /[A-Za-z]/.test(text);
    }
    return false;
  }

  function cssEscape(value) {
    if (window.CSS && CSS.escape) return CSS.escape(value);
    return String(value).replace(/[^a-zA-Z0-9_-]/g, (ch) => '\\' + ch);
  }

  function attrSelector(name, value) {
    return '[' + name + '="' + String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"') + '"]';
  }

  const PREFERRED_DATA = [
    'data-testid', 'data-test', 'data-qa', 'data-cy',
    'data-id', 'data-key', 'data-name', 'data-type'
  ];

  function stableAttrPairs(el) {
    const names = [];
    for (const name of PREFERRED_DATA) {
      if (el.hasAttribute(name)) names.push(name);
    }
    for (const attr of el.attributes) {
      if (attr.name.startsWith('data-') && attr.name !== ATTR &&
          !attr.name.startsWith('data-sop') && !names.includes(attr.name)) {
        names.push(attr.name);
      }
    }
    const pairs = [];
    for (const name of names) {
      const value = collapse(el.getAttribute(name));
      if (!value || value.length > 80 || isDynamicValue(value)) continue;
      pairs.push([name, value]);
    }
    return pairs;
  }

  function stableAttr(el) {
    for (const [name, value] of stableAttrPairs(el)) {
      const selector = el.tagName.toLowerCase() + attrSelector(name, value);
      try {
        if (document.querySelectorAll(selector).length === 1) return selector;
      } catch (error) {}
    }
    return null;
  }

  function inferRole(el) {
    const explicit = collapse(el.getAttribute('role'));
    if (explicit) return explicit;
    const tag = el.tagName.toLowerCase();
    if (tag === 'button') return 'button';
    if (tag === 'a' && el.hasAttribute('href')) return 'link';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      const type = (el.getAttribute('type') || 'text').toLowerCase();
      if (type === 'checkbox') return 'checkbox';
      if (type === 'radio') return 'radio';
      if (['submit', 'button', 'reset'].includes(type)) return 'button';
      if (type === 'search') return 'searchbox';
      return 'textbox';
    }
    if (/^h[1-6]$/.test(tag)) return 'heading';
    if (tag === 'img') return 'img';
    if (tag === 'li') return 'listitem';
    if (tag === 'ul' || tag === 'ol') return 'list';
    if (tag === 'table') return 'table';
    if (tag === 'nav') return 'navigation';
    if (tag === 'main') return 'main';
    return null;
  }

  function accessibleName(el, role) {
    const aria = collapse(el.getAttribute('aria-label'));
    if (aria) return aria.slice(0, 80);
    const labelled = el.getAttribute('aria-labelledby');
    if (labelled) {
      const text = labelled.split(/\s+/).map((id) => {
        const node = document.getElementById(id);
        return node ? collapse(node.innerText) : '';
      }).join(' ');
      if (text) return text.slice(0, 80);
    }
    if (el.labels && el.labels.length) {
      const text = collapse(el.labels[0].innerText);
      if (text) return text.slice(0, 80);
    }
    if (el.tagName === 'IMG') {
      const alt = collapse(el.getAttribute('alt'));
      if (alt) return alt.slice(0, 80);
    }
    if (['textbox', 'searchbox', 'combobox'].includes(role)) {
      const placeholder = collapse(el.getAttribute('placeholder'));
      if (placeholder) return placeholder.slice(0, 80);
    }
    const text = collapse(el.innerText);
    if (text && text.length <= 80) return text;
    const title = collapse(el.getAttribute('title'));
    return title.slice(0, 80);
  }

  function uniqueCss(el) {
    if (el.id) {
      const byId = '#' + cssEscape(el.id);
      try {
        if (document.querySelectorAll(byId).length === 1) return byId;
      } catch (error) {}
    }
    const own = stableAttr(el);
    if (own) return own;

    const parts = [];
    let node = el;
    while (node && node.nodeType === 1) {
      if (node.id) {
        const byId = '#' + cssEscape(node.id);
        try {
          if (document.querySelectorAll(byId).length === 1) {
            parts.unshift(byId);
            break;
          }
        } catch (error) {}
      }
      const stable = stableAttr(node);
      if (stable) {
        parts.unshift(stable);
        break;
      }
      let part = node.tagName.toLowerCase();
      const parent = node.parentElement;
      if (parent) {
        const same = Array.from(parent.children).filter(
          (item) => item.tagName === node.tagName
        );
        if (same.length > 1) part += ':nth-of-type(' + (same.indexOf(node) + 1) + ')';
      }
      parts.unshift(part);
      const candidate = parts.join(' > ');
      try {
        if (document.querySelectorAll(candidate).length === 1) return candidate;
      } catch (error) {}
      node = parent;
    }
    return parts.join(' > ');
  }

  function xpathLiteral(value) {
    const text = String(value);
    if (!text.includes("'")) return "'" + text + "'";
    if (!text.includes('"')) return '"' + text + '"';
    const parts = text.split("'");
    const pieces = [];
    for (let index = 0; index < parts.length; index += 1) {
      if (index > 0) pieces.push('"\'"');
      if (parts[index]) pieces.push("'" + parts[index] + "'");
    }
    return 'concat(' + pieces.join(', ') + ')';
  }

  function xpathCount(expression) {
    try {
      return document.evaluate(
        expression, document, null,
        XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null
      ).snapshotLength;
    } catch (error) {
      return -1;
    }
  }

  function xpathForId(value) {
    return '//*[@id=' + xpathLiteral(value) + ']';
  }

  function relativeXpath(node, stop) {
    const parts = [];
    let current = node;
    while (current && current.nodeType === 1 && current !== stop) {
      let part = current.tagName.toLowerCase();
      const parent = current.parentElement;
      if (parent) {
        const same = Array.from(parent.children).filter(
          (item) => item.tagName === current.tagName
        );
        if (same.length > 1) part += '[' + (same.indexOf(current) + 1) + ']';
      }
      parts.unshift(part);
      current = parent;
    }
    return parts.join('/');
  }

  function uniqueXpath(el) {
    if (el.id) {
      const byId = xpathForId(el.id);
      if (xpathCount(byId) === 1) return byId;
    }
    const tag = el.tagName.toLowerCase();
    for (const [name, value] of stableAttrPairs(el)) {
      const byAttr = '//' + tag + '[@' + name + '=' + xpathLiteral(value) + ']';
      if (xpathCount(byAttr) === 1) return byAttr;
    }
    // 优先锚定到最近的唯一祖先，避免整条绝对路径因上层结构变化而失效。
    let node = el.parentElement;
    while (node && node.nodeType === 1) {
      if (node.id) {
        const anchor = xpathForId(node.id);
        if (xpathCount(anchor) === 1) {
          const relative = relativeXpath(el, node);
          const candidate = anchor + '/' + relative;
          if (xpathCount(candidate) === 1) return candidate;
        }
      }
      node = node.parentElement;
    }
    const absolute = '/' + relativeXpath(el, null);
    return xpathCount(absolute) === 1 ? absolute : null;
  }

  function stableScope(node) {
    const testid = collapse(node.getAttribute(ATTR));
    if (testid) {
      try {
        if (document.querySelectorAll(attrSelector(ATTR, testid)).length === 1) {
          return { testid };
        }
      } catch (error) {}
    }
    if (node.id) {
      const byId = '#' + cssEscape(node.id);
      try {
        if (document.querySelectorAll(byId).length === 1) return { css: byId };
      } catch (error) {}
    }
    const stable = stableAttr(node);
    if (stable) return { css: stable };
    return null;
  }

  function ancestorScopes(el, role, name, text) {
    const scopes = [];
    let node = el.parentElement;
    let depth = 0;
    while (node && node !== document.body && depth < 3) {
      const scope = stableScope(node);
      if (scope) {
        const counts = {};
        if (role && name) counts.role = countRoleName(role, name, node);
        if (text) counts.text = countText(text, node);
        scopes.push({ target: scope, counts });
      }
      node = node.parentElement;
      depth += 1;
    }
    return scopes;
  }

  function countText(text, root) {
    let count = 0;
    const nodes = (root || document).querySelectorAll('*');
    for (const node of nodes) {
      if (collapse(node.innerText) === text) count += 1;
    }
    return count;
  }

  function countRoleName(role, name, root) {
    let count = 0;
    const nodes = (root || document).querySelectorAll('*');
    for (const node of nodes) {
      if (inferRole(node) !== role) continue;
      if (accessibleName(node, role) === name) count += 1;
    }
    return count;
  }

  function describe(el) {
    const testid = collapse(el.getAttribute(ATTR));
    const role = inferRole(el);
    const name = accessibleName(el, role);
    const rawText = collapse(el.innerText);
    const text = rawText && rawText.length <= 200 && !isDynamicValue(rawText) ? rawText : '';
    const css = uniqueCss(el);
    const xpath = uniqueXpath(el);
    const counts = {};
    if (testid) {
      try { counts.testid = document.querySelectorAll(attrSelector(ATTR, testid)).length; } catch (error) {}
    }
    if (role && name && !isDynamicValue(name)) counts.role = countRoleName(role, name);
    if (text) counts.text = countText(text);
    if (css) counts.css = 1;
    if (xpath) counts.xpath = xpathCount(xpath);
    return {
      testid: testid || null,
      role: role || null,
      name: name || null,
      text: text || null,
      css: css || null,
      xpath: xpath || null,
      fieldName: el.id || el.getAttribute('name') || null,
      inputType: (el.getAttribute('type') || '').toLowerCase() || null,
      form: ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName),
      counts: counts,
      scopes: ancestorScopes(el, role, name, text)
    };
  }

  function findValueSource(value, currentEl) {
    const wanted = String(value || '');
    if (wanted.length < 8) return null;
    const candidates = [];
    for (const node of document.querySelectorAll('input,textarea,pre,code,[id]')) {
      if (node === currentEl) continue;
      const current = (node.tagName === 'INPUT' || node.tagName === 'TEXTAREA')
        ? node.value
        : collapse(node.innerText);
      if (current !== wanted) continue;
      if (!node.id && !stableAttr(node) && !node.getAttribute(ATTR)) continue;
      candidates.push(node);
    }
    if (!candidates.length) return null;
    candidates.sort((left, right) => (right.id ? 1 : 0) - (left.id ? 1 : 0));
    return describe(candidates[0]);
  }

  function actionable(node) {
    if (!(node instanceof Element)) return null;
    return node.closest(
      'a,button,input,select,textarea,label,[role="button"],[role="link"],' +
      '[role="menuitem"],[role="tab"],[role="checkbox"],[role="radio"]'
    );
  }

  function toast(message) {
    if (!isTop || !document.body) return;
    const node = document.createElement('div');
    node.setAttribute(OVERLAY, '1');
    node.textContent = message;
    node.style.cssText = 'position:fixed;right:222px;bottom:16px;z-index:2147483647;' +
      'max-width:calc(100vw - 238px);background:#111827;color:#fff;' +
      'padding:6px 10px;border-radius:6px;' +
      'font:13px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;opacity:.95';
    document.body.appendChild(node);
    setTimeout(() => node.remove(), 1600);
  }

  function editableElement(node) {
    if (!(node instanceof Element)) return null;
    if (node.tagName !== 'INPUT' && node.tagName !== 'TEXTAREA') return null;
    const type = (node.getAttribute('type') || 'text').toLowerCase();
    if (['checkbox', 'radio', 'file', 'submit', 'button', 'reset', 'hidden'].includes(type)) {
      return null;
    }
    if (node.disabled || node.readOnly) return null;
    return node;
  }

  function setNativeValue(el, value) {
    const proto = el.tagName === 'TEXTAREA'
      ? HTMLTextAreaElement.prototype
      : HTMLInputElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
    if (descriptor && descriptor.set) descriptor.set.call(el, value);
    else el.value = value;
  }

  function renderVariables(entries) {
    if (!overlayVarList) return;
    overlayVarList.textContent = '';
    if (overlayVarTitle) {
      overlayVarTitle.textContent = '变量 (' + entries.length + ')';
    }
    if (!entries.length) {
      const empty = document.createElement('div');
      empty.setAttribute(OVERLAY, '1');
      empty.textContent = '暂无，Alt+X 提取';
      empty.style.cssText = 'opacity:.55;font-size:12px';
      overlayVarList.appendChild(empty);
      return;
    }
    entries.forEach((entry) => {
      if (!entry || typeof entry.name !== 'string') return;
      const row = document.createElement('button');
      row.type = 'button';
      row.setAttribute(OVERLAY, '1');
      row.setAttribute('data-sop-var', entry.name);
      row.title = '点击填入当前输入框';
      row.style.cssText = 'display:flex;align-items:center;gap:6px;flex:0 0 auto;' +
        'width:100%;height:24px;box-sizing:border-box;text-align:left;cursor:pointer;' +
        'border:0;border-radius:6px;padding:0 6px;background:#1f2937;color:#fff;' +
        'font:12px/1.2 ui-monospace,SFMono-Regular,Menlo,monospace;overflow:hidden';
      const nameNode = document.createElement('span');
      nameNode.textContent = '{{' + entry.name + '}}';
      nameNode.style.cssText = 'font-weight:600;flex:0 1 auto;max-width:55%;white-space:nowrap;' +
        'overflow:hidden;text-overflow:ellipsis';
      const valueNode = document.createElement('span');
      const preview = collapse(entry.value);
      valueNode.textContent = preview
        ? (preview.length > 40 ? preview.slice(0, 40) + '…' : preview)
        : '(空)';
      valueNode.style.cssText = 'opacity:.65;flex:1;min-width:0;white-space:nowrap;' +
        'overflow:hidden;text-overflow:ellipsis';
      const del = document.createElement('span');
      del.setAttribute(OVERLAY, '1');
      del.setAttribute('data-sop-var-del', entry.name);
      del.title = '删除 {{' + entry.name + '}}';
      del.textContent = '×';
      del.style.cssText = 'flex:0 0 auto;padding:0 2px;cursor:pointer;' +
        'color:#fca5a5;font-size:14px;line-height:1';
      row.appendChild(nameNode);
      row.appendChild(valueNode);
      row.appendChild(del);
      row.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        if (event.target instanceof Element &&
            event.target.closest('[data-sop-var-del]')) {
          deleteVariable(entry);
          return;
        }
        applyVariable(entry);
      }, true);
      overlayVarList.appendChild(row);
    });
  }

  function refreshVariables() {
    if (!isTop || !window.__sop_vars) return;
    try {
      Promise.resolve(window.__sop_vars()).then((data) => {
        renderVariables((data && data.vars) || []);
      }).catch(() => {});
    } catch (error) {}
  }

  function applyVariable(entry) {
    if (!entry || typeof entry.name !== 'string') return;
    const active = editableElement(document.activeElement);
    const el = active || (lastEditable && lastEditable.isConnected ? lastEditable : null);
    if (!el) {
      toast('请先点击要填入的输入框，再点变量');
      return;
    }
    const value = String(entry.value == null ? '' : entry.value);
    el.focus();
    // 程序写入触发的 input/change 不再重复录制，只保留下面带变量名的 fill。
    suppressedUntil.set(el, Date.now() + 600);
    setNativeValue(el, value);
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    emit('fill', describe(el), { value: value, variable: entry.name, form: true });
    lastEditable = el;
    toast('已填入 {{' + entry.name + '}}');
  }

  function deleteVariable(entry) {
    if (!entry || typeof entry.name !== 'string') return;
    const pending = emit('delete_variable', null, { name: entry.name }, true);
    afterEmit(pending, refreshVariables);
    toast('已删除 {{' + entry.name + '}}');
  }

  // disabled / 被遮罩的控件不派发 click，改用 elementFromPoint 取鼠标指向的元素
  function elementAtMouse() {
    const el = document.elementFromPoint(mouseX, mouseY);
    if (!(el instanceof Element)) return null;
    if (el.closest('[' + OVERLAY + ']')) return null;
    return el;
  }

  function clearHoverHighlight() {
    if (highlightEl) {
      try { highlightEl.style.outline = highlightOrigOutline; } catch (error) {}
      highlightEl = null;
    }
  }

  function updateHoverHighlight() {
    if (mode !== 'extract') { clearHoverHighlight(); return; }
    const el = elementAtMouse();
    if (el === highlightEl) return;
    clearHoverHighlight();
    if (!el) return;
    highlightOrigOutline = el.style.outline;
    try { el.style.outline = '2px solid #f59e0b'; } catch (error) {}
    highlightEl = el;
  }

  function doExtract(el) {
    const target = describe(el);
    const isForm = ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName);
    const pending = emit('extract', target, {
      value: isForm ? (el.value || '') : collapse(el.innerText).slice(0, 4000),
      form: isForm
    });
    afterEmit(pending, refreshVariables);
    clearHoverHighlight();
  }

  function confirmExtractHover() {
    const el = elementAtMouse();
    if (!el) {
      toast('鼠标下方没有可提取的元素');
      return;
    }
    takeMode();
    doExtract(el);
    toast('已提取变量');
  }

  function setMode(next) {
    clearHoverHighlight();
    mode = next;
    const labels = {
      assert: '下一次点击：断言文本',
      wait: '下一次点击：等待出现',
      extract: '悬停目标后按 Alt+X 提取'
    };
    const hints = {
      assert: '请点击要断言的元素',
      wait: '请点击要等待的元素',
      extract: '鼠标移到目标上（禁用控件也可以），再按 Alt+X 提取；可点击元素也能直接点击'
    };
    if (overlayStatus) overlayStatus.textContent = labels[next] || '';
    toast(hints[next] || '');
  }

  function takeMode() {
    clearHoverHighlight();
    const current = mode;
    mode = null;
    if (overlayStatus) overlayStatus.textContent = '已记录 ' + recorded + ' 个动作';
    return current;
  }

  function recordShot() {
    emit('screenshot');
    if (Date.now() - lastClickAt < 1200) {
      toast('截图已记录；刚点击过异步操作时，建议先用「等待出现」再截图');
    } else {
      toast('已记录截图');
    }
  }

  function watchDisabled(el, target) {
    let sawDisabled = false;
    let elapsed = 0;
    const timer = setInterval(() => {
      elapsed += 50;
      if (el.disabled) {
        sawDisabled = true;
      } else if (sawDisabled) {
        clearInterval(timer);
        emit('async_ready', target, {}, true);
      } else if (elapsed > 500) {
        clearInterval(timer);
      }
    }, 50);
  }

  function installOverlay() {
    if (!SHOW_OVERLAY || !isTop || !document.body) return;
    const box = document.createElement('div');
    box.setAttribute(OVERLAY, '1');
    box.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483647;' +
      'display:flex;flex-direction:column;gap:6px;padding:10px;border-radius:10px;' +
      'box-sizing:border-box;max-height:calc(100vh - 32px);overflow-y:auto;' +
      'background:rgba(17,24,39,.92);color:#fff;width:190px;' +
      'font:13px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;' +
      'box-shadow:0 8px 24px rgba(0,0,0,.35)';
    const title = document.createElement('div');
    title.setAttribute(OVERLAY, '1');
    title.textContent = 'sop 录制中';
    title.style.cssText = 'font-weight:600';
    box.appendChild(title);
    const status = document.createElement('div');
    status.setAttribute(OVERLAY, '1');
    status.textContent = '点击页面开始录制';
    status.style.cssText = 'opacity:.75;margin-bottom:4px';
    box.appendChild(status);
    overlayStatus = status;

    const varsTitle = document.createElement('div');
    varsTitle.setAttribute(OVERLAY, '1');
    varsTitle.textContent = '变量 (0)';
    varsTitle.style.cssText = 'font-weight:600;margin-top:2px';
    const varsList = document.createElement('div');
    varsList.setAttribute(OVERLAY, '1');
    varsList.style.cssText = 'display:flex;flex-direction:column;gap:4px;' +
      'max-height:276px;overflow-y:auto;overflow-x:hidden';
    overlayVarTitle = varsTitle;
    overlayVarList = varsList;
    box.appendChild(varsTitle);
    box.appendChild(varsList);

    const buttons = [
      ['shot', '截图 (Alt+S)'],
      ['wait', '等待出现 (Alt+W)'],
      ['assert', '断言文本 (Alt+A)'],
      ['extract', '提取变量 (Alt+X)'],
      ['stop', '结束录制 (Alt+E)']
    ];
    buttons.forEach(([action, label]) => {
      const button = document.createElement('button');
      button.setAttribute(OVERLAY, '1');
      button.setAttribute('data-sop-act', action);
      button.type = 'button';
      button.textContent = label;
      button.style.cssText = 'cursor:pointer;border:0;border-radius:6px;padding:6px 8px;' +
        'color:#fff;font-size:13px;background:' + (action === 'stop' ? '#dc2626' : '#2563eb');
      button.addEventListener('click', (event) => {
        event.preventDefault();
        event.stopPropagation();
        if (action === 'shot') recordShot();
        else if (action === 'stop') {
          status.textContent = '正在保存…';
          emit('stop');
        } else {
          setMode(action);
        }
      }, true);
      box.appendChild(button);
    });

    document.body.appendChild(box);
    refreshVariables();
  }

  document.addEventListener('click', (event) => {
    if (event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const raw = event.target;
    if (!(raw instanceof Element) || raw.closest('[' + OVERLAY + ']')) return;

    const pending = mode;
    const interactive = actionable(raw);
    if (!interactive && !pending) return;
    let el = interactive || raw;

    if (!pending && el.tagName === 'LABEL' && el.control) {
      const control = el.control;
      const controlType = (control.getAttribute('type') || '').toLowerCase();
      if (controlType === 'checkbox' || controlType === 'radio') el = control;
    }
    const tag = el.tagName;
    const inputType = (el.getAttribute('type') || '').toLowerCase();
    if (!pending) {
      if (tag === 'SELECT' || tag === 'LABEL') return;
      if ((tag === 'INPUT' || tag === 'TEXTAREA') &&
          !['checkbox', 'radio', 'submit', 'button', 'reset'].includes(inputType)) return;
    }

    const target = describe(el);
    const current = takeMode();
    const isForm = ['INPUT', 'TEXTAREA', 'SELECT'].includes(tag);
    if (current === 'assert') {
      if (isForm) {
        emit('assert', target, { value: el.value || '', form: true });
      } else {
        emit('assert', target, {
          text: collapse(el.innerText).slice(0, 200),
          form: false
        });
      }
    } else if (current === 'wait') {
      emit('wait_for', target);
    } else if (current === 'extract') {
      doExtract(el);
    } else {
      lastClickAt = Date.now();
      emit('click', target);
      watchDisabled(el, target);
    }
  }, true);

  document.addEventListener('input', (event) => {
    const el = event.target;
    if (!(el instanceof Element) || el.closest('[' + OVERLAY + ']')) return;
    if (Date.now() < (suppressedUntil.get(el) || 0)) return;
    if (el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA') return;
    const type = (el.getAttribute('type') || 'text').toLowerCase();
    if (['checkbox', 'radio', 'file', 'submit', 'button', 'reset'].includes(type)) return;
    clearTimeout(inputTimers.get(el));
    inputTimers.set(el, setTimeout(() => {
      const pending = emit('fill', describe(el), { value: el.value });
      afterEmit(pending, refreshVariables);
    }, 300));
  }, true);

  document.addEventListener('change', (event) => {
    const el = event.target;
    if (!(el instanceof Element) || el.closest('[' + OVERLAY + ']')) return;
    if (Date.now() < (suppressedUntil.get(el) || 0)) return;
    if (el.tagName === 'SELECT') {
      const option = el.selectedOptions && el.selectedOptions[0];
      emit('select', describe(el), {
        label: option ? collapse(option.text) : '',
        value: el.value
      });
      return;
    }
    if (el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA') return;
    const type = (el.getAttribute('type') || 'text').toLowerCase();
    if (['checkbox', 'radio', 'file', 'submit', 'button', 'reset'].includes(type)) return;
    clearTimeout(inputTimers.get(el));
    const pending = emit('fill', describe(el), {
      value: el.value,
      source: findValueSource(el.value, el)
    });
    afterEmit(pending, refreshVariables);
  }, true);

  document.addEventListener('focusin', (event) => {
    const el = editableElement(event.target);
    if (el) lastEditable = el;
  }, true);

  // 记录鼠标位置，供提取模式下 elementFromPoint 使用；disabled 控件上 mousemove 仍能收到
  document.addEventListener('mousemove', (event) => {
    mouseX = event.clientX;
    mouseY = event.clientY;
    if (mode === 'extract') updateHoverHighlight();
  }, true);

  window.addEventListener('keydown', (event) => {
    if (!event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.code === 'KeyS') {
      event.preventDefault();
      recordShot();
    } else if (event.code === 'KeyW') {
      event.preventDefault();
      setMode('wait');
    } else if (event.code === 'KeyA') {
      event.preventDefault();
      setMode('assert');
    } else if (event.code === 'KeyX') {
      event.preventDefault();
      if (mode === 'extract') {
        confirmExtractHover();
      } else {
        setMode('extract');
      }
    } else if (event.code === 'KeyE') {
      event.preventDefault();
      emit('stop');
    }
  }, true);

  window.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && event.target && event.target.tagName === 'INPUT') {
      toast('Enter 提交不会被录制，请点击提交按钮');
    }
  }, true);

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', installOverlay, { once: true });
  } else {
    installOverlay();
  }
})();
"""


def default_output(project_root: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return project_root / "flows" / f"recorded_{stamp}.yaml"
