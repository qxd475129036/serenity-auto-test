from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from core.config import BrowserConfig, EnvConfig
from core.console import Console
from core.locator import Target
from core.models import load_flow, validate_flow
from core.recorder import (
    Descriptor,
    PageObjectIndex,
    RecordOptions,
    Recorder,
    StepBuilder,
    ValuePolicy,
    choose_target,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "page.html"
DISABLED_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "disabled.html"


def test_all_strategies_are_recorded_together() -> None:
    descriptor = Descriptor(
        testid="save",
        role="button",
        name="Save",
        text="Save",
        css="#save-btn",
        xpath="//*[@id='save-btn']",
        counts={"testid": 1, "role": 1, "text": 1, "css": 1, "xpath": 1},
    )
    target = choose_target(descriptor)
    assert target.testid == "save"
    assert target.role == "button"
    assert target.name == "Save"
    assert target.text == "Save"
    assert target.xpath == "//*[@id='save-btn']"
    assert target.css == "#save-btn"
    assert target.exact is True


def test_invalid_role_and_dynamic_text_are_dropped() -> None:
    descriptor = Descriptor(
        testid="save",
        role="not-a-role",
        name="Save",
        text="6Qn29UnXhpcFKW7qx+sD7c39WGdQyi62UXaXrIrWKeSb6XDICGQZ21swqdxCLMr8",
        css="#save-btn",
        xpath="//*[@id='save-btn']",
        counts={"testid": 1, "css": 1, "xpath": 1},
    )
    target = choose_target(descriptor)
    assert target.role is None
    assert target.name is None
    assert target.text is None
    assert target.css == "#save-btn"
    assert target.xpath == "//*[@id='save-btn']"


def test_fall_back_to_role_then_text_then_css() -> None:
    role = choose_target(
        Descriptor(
            testid="delete",
            role="button",
            name="Delete",
            text="Delete",
            css="button:nth-of-type(2)",
            counts={"testid": 3, "role": 1, "text": 3, "css": 1},
        )
    )
    assert role.role == "button" and role.name == "Delete"

    text = choose_target(
        Descriptor(
            testid="delete",
            role="button",
            name="Delete",
            text="Delete",
            css="button:nth-of-type(2)",
            counts={"testid": 3, "role": 2, "text": 1, "css": 1},
        )
    )
    assert text.text == "Delete" and text.exact is True

    css = choose_target(
        Descriptor(
            testid="delete",
            role="button",
            name="Delete",
            text="Delete",
            css="button:nth-of-type(2)",
            counts={"testid": 3, "role": 2, "text": 2, "css": 1},
        )
    )
    assert css.css == "button:nth-of-type(2)"


def test_frame_scope_is_attached() -> None:
    target = choose_target(
        Descriptor(
            testid="frame-save",
            is_top=False,
            frame_name="editor",
            counts={"testid": 1},
        )
    )
    assert target.testid == "frame-save"
    assert target.frame is not None
    assert target.frame.name == "editor"


def test_consecutive_fill_is_merged() -> None:
    builder = StepBuilder()
    target = Target(testid="username")
    builder.add_fill(target, "a", "输入用户名")
    builder.add_fill(target, "ab", "输入用户名")
    assert len(builder.steps) == 1
    assert builder.steps[0]["value"] == "ab"

    builder.add("click", name="点击登录", target=Target(testid="login-button"))
    builder.add_fill(target, "abc", "输入用户名")
    assert len(builder.steps) == 3


def test_sensitive_values_become_env_placeholders() -> None:
    env = EnvConfig(
        name="dev",
        vars={"username": "standard_user", "password": "secret_sauce"},
    )
    warnings: list[str] = []
    policy = ValuePolicy(env, warnings.append)

    assert policy.for_input("secret_sauce", "password", "password") == "{{env.password}}"
    # 非敏感字段保持字面量，不再按值反查
    assert policy.for_input("standard_user", "user-name", "text") == "standard_user"
    assert policy.for_input("literal", "q", "text") == "literal"
    assert warnings == []


def test_sensitive_field_gets_field_specific_placeholder() -> None:
    warnings: list[str] = []
    policy = ValuePolicy(
        EnvConfig(name="dev", vars={"password": "secret_sauce"}), warnings.append
    )
    value = policy.for_input("generated-key", "decrypt-password", "password")
    assert value == "{{env.decrypt_password}}"
    assert warnings and "decrypt_password" in warnings[0]


def test_dynamic_text_is_rejected_for_locators() -> None:
    cipher = "6Qn29UnXhpcFKW7qx+sD7c39WGdQyi62UXaXrIrWKeSb6XDICGQZ21swqdxCLMr8"
    target = choose_target(
        Descriptor(text=cipher, css="#encrypt-output", counts={"text": 1, "css": 1})
    )
    assert target.css == "#encrypt-output"
    assert target.text is None

    numeric = choose_target(
        Descriptor(text="123456", css="#decrypt-output", counts={"text": 1, "css": 1})
    )
    assert numeric.css == "#decrypt-output"
    assert numeric.text is None


def test_within_is_preferred_over_css_when_role_is_ambiguous() -> None:
    descriptor = Descriptor(
        role="button",
        name="随机生成 32 位",
        text="随机生成 32 位",
        css='button[data-generate="encrypt-password"]',
        counts={"role": 3, "text": 3, "css": 1},
        scopes=[
            {
                "target": {"css": "#encrypt-form"},
                "counts": {"role": 1, "text": 1},
            }
        ],
    )
    target = choose_target(descriptor)
    assert target.role == "button"
    assert target.name == "随机生成 32 位"
    assert target.within is not None
    assert target.within.css == "#encrypt-form"


def test_locator_names_are_readable() -> None:
    builder = StepBuilder()
    assert builder.register(Target(css="#encrypt-output")) == "encrypt-output"
    assert (
        builder.register(Target(role="button", name="复制", within=Target(css="#encrypt-result-box")))
        == "encrypt-result-box-button-复制"
    )
    assert (
        builder.register(Target(css='button[data-copy-key="encrypt-password"]'))
        == "encrypt-password"
    )


def test_extract_then_paste_references_variable() -> None:
    recorder = Recorder(REPO_ROOT, EnvConfig(name="dev"))
    recorder.builder = StepBuilder()
    recorder.values = ValuePolicy(recorder.env, recorder._warn)
    key = "a" * 32

    recorder._handle(
        {
            "type": "extract",
            "target": {
                "css": "#encrypt-password",
                "fieldName": "encrypt-password",
                "inputType": "password",
                "form": True,
                "counts": {"css": 1},
            },
            "value": key,
            "form": True,
        }
    )
    recorder._handle(
        {
            "type": "fill",
            "target": {
                "css": "#decrypt-password",
                "fieldName": "decrypt-password",
                "inputType": "password",
                "form": True,
                "counts": {"css": 1},
            },
            "value": key,
        }
    )

    assert recorder.builder.steps[0]["action"] == "extract"
    assert recorder.builder.steps[0]["as"] == "encrypt_password"
    assert recorder.builder.steps[0]["attr"] == "value"
    assert recorder.builder.steps[1]["value"] == "{{encrypt_password}}"


def test_assert_input_value_is_generated() -> None:
    recorder = Recorder(REPO_ROOT, EnvConfig(name="dev"))
    recorder.builder = StepBuilder()
    recorder.values = ValuePolicy(recorder.env, recorder._warn)

    recorder._handle(
        {
            "type": "assert",
            "target": {
                "css": "#encrypt-text",
                "fieldName": "encrypt-text",
                "form": True,
                "counts": {"css": 1},
            },
            "value": "123456",
            "form": True,
        }
    )
    step = recorder.builder.steps[0]
    assert step["action"] == "assert"
    assert step["value"] == "123456"
    assert "text" not in step


def test_async_ready_inserts_assert_after_click() -> None:
    recorder = Recorder(REPO_ROOT, EnvConfig(name="dev"))
    recorder.builder = StepBuilder()
    recorder.values = ValuePolicy(recorder.env, recorder._warn)
    target = {
        "css": 'button[data-generate="encrypt-password"]',
        "counts": {"css": 1},
    }

    recorder._handle({"type": "click", "target": target})
    recorder._handle({"type": "async_ready", "target": target})

    actions = [step["action"] for step in recorder.builder.steps]
    assert actions == ["click", "assert"]
    assert recorder.builder.steps[1]["state"] == "enabled"


def test_password_without_env_uses_placeholder_and_warns() -> None:
    warnings: list[str] = []
    policy = ValuePolicy(EnvConfig(name="dev"), warnings.append)
    value = policy.for_input("top-secret", "password", "password")
    assert value == "{{env.password}}"
    assert warnings


def test_page_object_constants_are_reused() -> None:
    index = PageObjectIndex(REPO_ROOT, ["saucedemo"], Console())
    matched = index.match(Target(testid="login-button"))
    assert matched == ("LOGIN_BUTTON", "pages.saucedemo.LOGIN_BUTTON")

    builder = StepBuilder(index)
    ref = builder.register(Target(testid="login-button"))
    assert ref == "LOGIN_BUTTON"
    assert builder.locators["LOGIN_BUTTON"] == "pages.saucedemo.LOGIN_BUTTON"


def test_generated_yaml_can_be_loaded(tmp_path: Path) -> None:
    builder = StepBuilder()
    builder.add("goto", name="打开页面", url="https://example.com")
    builder.add("click", name="点击登录", target=Target(testid="login-button"))
    builder.add_fill(Target(testid="username"), "{{env.username}}", "输入用户名")

    data = builder.flow_data(
        name="demo", env_name="dev", include_steps=[], description="录制测试"
    )
    out = tmp_path / "demo.yaml"
    out.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    flow = load_flow(out, tmp_path)
    assert [step.action for step in flow.steps] == ["goto", "click", "fill"]
    assert flow.steps[1].params.target.testid == "login-button"  # type: ignore[attr-defined]
    assert flow.steps[2].params.value == "{{env.username}}"  # type: ignore[attr-defined]
    assert validate_flow(flow, tmp_path) == []


def test_page_object_locator_can_be_loaded(tmp_path: Path) -> None:
    index = PageObjectIndex(REPO_ROOT, ["saucedemo"], Console())
    builder = StepBuilder(index)
    builder.add("click", name="点击登录", target=Target(testid="login-button"))

    data = builder.flow_data(
        name="demo", env_name="dev", include_steps=[], description="录制测试"
    )
    out = tmp_path / "demo.yaml"
    out.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    flow = load_flow(out, REPO_ROOT)
    assert flow.locators["LOGIN_BUTTON"].testid == "login-button"
    assert flow.steps[0].params.target.testid == "login-button"  # type: ignore[attr-defined]


def test_include_steps_is_emitted_and_loaded(tmp_path: Path) -> None:
    builder = StepBuilder()
    builder.add("click", name="点击登录", target=Target(testid="login-button"))

    data = builder.flow_data(
        name="demo",
        env_name="dev",
        include_steps=["flows/_partials/saucedemo_login.yaml"],
        description="录制测试",
    )
    out = tmp_path / "demo.yaml"
    out.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )

    flow = load_flow(out, REPO_ROOT)
    assert flow.include_steps == ["flows/_partials/saucedemo_login.yaml"]
    assert flow.steps[0].action == "goto"
    assert flow.steps[-1].action == "click"


def test_record_session_end_to_end(tmp_path: Path, playwright_instance) -> None:  # type: ignore[no-untyped-def]
    env = EnvConfig(
        name="dev",
        browser=BrowserConfig(test_id_attribute="data-test"),
    )
    options = RecordOptions(url=FIXTURE.as_uri(), out=tmp_path / "recorded.yaml", headless=True)
    recorder = Recorder(REPO_ROOT, env)

    autopilot = """
    setTimeout(() => document.querySelector('[data-test=save]').click(), 200);
    setTimeout(() => {
      const input = document.querySelector('[data-test=username]');
      input.value = 'typed-user';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
    }, 450);
    setTimeout(() => {
      document.querySelector('[data-sop-act=assert]').click();
      document.querySelector('#hello').click();
    }, 700);
    setTimeout(() => document.querySelector('#hello').click(), 850);
    setTimeout(() => document.querySelector('[data-sop-act=shot]').click(), 950);
    setTimeout(() => document.querySelector('[data-sop-act=stop]').click(), 1200);
    """

    out = recorder.run(
        options,
        on_ready=lambda page: page.evaluate(autopilot),
        playwright=playwright_instance,
    )
    flow = load_flow(out, REPO_ROOT)

    assert [step.action for step in flow.steps] == [
        "goto",
        "click",
        "fill",
        "assert",
        "screenshot",
    ]
    save = flow.steps[1].params.target  # type: ignore[attr-defined]
    assert save.testid == "save"
    assert save.role == "button"
    assert save.name == "Save"
    assert save.text == "Save"
    assert save.css == "#save-btn"
    assert save.xpath is not None
    assert save.exact is True

    username = flow.steps[2].params.target  # type: ignore[attr-defined]
    assert username.testid == "username"
    assert username.css == "#username"
    assert username.xpath is not None
    assert flow.steps[2].params.value == "typed-user"  # type: ignore[attr-defined]

    hello = flow.steps[3].params.target  # type: ignore[attr-defined]
    assert hello.text == "Hello World"
    assert hello.css == "#hello"
    assert hello.xpath is not None
    assert validate_flow(flow, REPO_ROOT) == []
    assert recorder.validation_ok is True


def test_record_new_tab_keeps_overlay_and_records_tab_step(
    tmp_path: Path, playwright_instance
) -> None:  # type: ignore[no-untyped-def]
    env = EnvConfig(name="dev", browser=BrowserConfig(test_id_attribute="data-test"))
    options = RecordOptions(
        url=FIXTURE.as_uri(), out=tmp_path / "newtab.yaml", headless=True
    )
    recorder = Recorder(REPO_ROOT, env)

    def on_ready(page) -> None:  # type: ignore[no-untyped-def]
        with page.context.expect_page() as info:
            page.click('[data-test="open-tab"]')
        popup = info.value
        popup.wait_for_load_state()
        # 新标签页同样注入浮层与 __sop_vars 绑定
        assert popup.locator("[data-sop-act=shot]").count() == 1
        assert popup.evaluate("typeof window.__sop_vars") == "function"
        popup.click("[data-sop-act=shot]")
        # 切回原标签页继续操作，再回到新标签页结束录制
        page.bring_to_front()
        page.click("#save-btn")
        popup.bring_to_front()
        popup.click("[data-sop-act=stop]")

    out = recorder.run(options, on_ready=on_ready, playwright=playwright_instance)
    flow = load_flow(out, REPO_ROOT)
    actions = [step.action for step in flow.steps]

    assert actions[0] == "goto"
    assert "screenshot" in actions
    # 点击触发弹窗时改写为 new_tab；事件顺序不同则退化为 switch_tab
    assert {"new_tab", "switch_tab"} & set(actions)
    # 切回原标签页会补 switch_tab index=1；结束录制本身不再产生多余的 switch_tab
    assert actions[-1] == "click"
    switches = [step for step in flow.steps if step.action == "switch_tab"]
    assert switches and switches[0].params.index == 1  # type: ignore[attr-defined]
    assert validate_flow(flow, REPO_ROOT) == []


def test_record_extract_and_paste_uses_variable(
    tmp_path: Path, playwright_instance
) -> None:  # type: ignore[no-untyped-def]
    env = EnvConfig(name="dev", browser=BrowserConfig(test_id_attribute="data-test"))
    options = RecordOptions(url=FIXTURE.as_uri(), out=tmp_path / "extract.yaml", headless=True)
    recorder = Recorder(REPO_ROOT, env)
    autopilot = """
    setTimeout(() => {
      document.querySelector('[data-sop-act=extract]').click();
      document.querySelector('#hello').click();
    }, 200);
    setTimeout(() => {
      const input = document.querySelector('[data-test=username]');
      input.value = 'Hello World';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
    }, 500);
    setTimeout(() => document.querySelector('[data-sop-act=stop]').click(), 800);
    """

    out = recorder.run(
        options,
        on_ready=lambda page: page.evaluate(autopilot),
        playwright=playwright_instance,
    )
    flow = load_flow(out, REPO_ROOT)
    assert [step.action for step in flow.steps] == ["goto", "extract", "fill"]
    assert flow.steps[1].params.as_ == "hello"  # type: ignore[attr-defined]
    assert flow.steps[2].params.value == "{{hello}}"  # type: ignore[attr-defined]


def test_variable_panel_fills_focused_input(
    tmp_path: Path, playwright_instance
) -> None:  # type: ignore[no-untyped-def]
    env = EnvConfig(name="dev", browser=BrowserConfig(test_id_attribute="data-test"))
    options = RecordOptions(url=FIXTURE.as_uri(), out=tmp_path / "vars.yaml", headless=True)
    recorder = Recorder(REPO_ROOT, env)
    logs: list[str] = []

    autopilot = """
    setTimeout(() => {
      document.querySelector('[data-sop-act=extract]').click();
      document.querySelector('#hello').click();
    }, 200);
    setTimeout(() => {
      const rows = document.querySelectorAll('[data-sop-var]');
      const row = document.querySelector('[data-sop-var=hello]');
      const input = document.querySelector('[data-test=username]');
      input.focus();
      if (row) row.click();
      console.log('vars=' + rows.length);
      console.log('filled=' + input.value);
    }, 700);
    setTimeout(() => document.querySelector('[data-sop-act=stop]').click(), 1000);
    """

    def on_ready(page) -> None:  # type: ignore[no-untyped-def]
        page.on("console", lambda msg: logs.append(msg.text))
        page.evaluate(autopilot)

    out = recorder.run(options, on_ready=on_ready, playwright=playwright_instance)
    flow = load_flow(out, REPO_ROOT)
    assert "vars=1" in logs
    assert "filled=Hello World" in logs
    assert [step.action for step in flow.steps] == ["goto", "extract", "fill"]
    assert flow.steps[2].params.target.testid == "username"  # type: ignore[attr-defined]
    assert flow.steps[2].params.value == "{{hello}}"  # type: ignore[attr-defined]


def test_variable_panel_delete_removes_single_variable(
    tmp_path: Path, playwright_instance
) -> None:  # type: ignore[no-untyped-def]
    env = EnvConfig(name="dev", browser=BrowserConfig(test_id_attribute="data-test"))
    options = RecordOptions(url=FIXTURE.as_uri(), out=tmp_path / "delete-vars.yaml", headless=True)
    recorder = Recorder(REPO_ROOT, env)
    logs: list[str] = []

    autopilot = """
    setTimeout(() => {
      document.querySelector('[data-sop-act=extract]').click();
      document.querySelector('#hello').click();
    }, 200);
    setTimeout(() => {
      document.querySelector('[data-sop-act=extract]').click();
      document.querySelector('#list').click();
    }, 450);
    setTimeout(() => {
      const before = document.querySelectorAll('[data-sop-var]').length;
      const del = document.querySelector('[data-sop-var-del=hello]');
      if (del) del.click();
      setTimeout(() => {
        const after = document.querySelectorAll('[data-sop-var]').length;
        console.log('before=' + before);
        console.log('after=' + after);
        document.querySelector('[data-sop-act=stop]').click();
      }, 250);
    }, 750);
    """

    def on_ready(page) -> None:  # type: ignore[no-untyped-def]
        page.on("console", lambda msg: logs.append(msg.text))
        page.evaluate(autopilot)

    out = recorder.run(options, on_ready=on_ready, playwright=playwright_instance)
    flow = load_flow(out, REPO_ROOT)
    assert "before=2" in logs
    assert "after=1" in logs
    assert [step.action for step in flow.steps] == ["goto", "extract"]
    assert flow.steps[1].params.as_ == "list"  # type: ignore[attr-defined]


def test_variable_panel_shows_ten_rows_without_clipping(
    tmp_path: Path, playwright_instance
) -> None:  # type: ignore[no-untyped-def]
    env = EnvConfig(name="dev", browser=BrowserConfig(test_id_attribute="data-test"))
    options = RecordOptions(url=FIXTURE.as_uri(), out=tmp_path / "vars-layout.yaml", headless=True)
    recorder = Recorder(REPO_ROOT, env)
    logs: list[str] = []

    extract_ids = [
        "hello",
        "list",
        "username",
        "press-input",
        "confirm-result",
        "prompt-result",
        "hover-log",
        "press-log",
        "page-key-log",
        "save-btn",
    ]
    steps = []
    for index, element_id in enumerate(extract_ids):
        delay = 200 + index * 130
        steps.append(
            "setTimeout(() => {"
            "document.querySelector('[data-sop-act=extract]').click();"
            f"document.querySelector('#{element_id}').click();"
            f"}}, {delay});"
        )
    autopilot = "\n".join(steps) + """
    setTimeout(() => {
      const rows = [...document.querySelectorAll('[data-sop-var]')];
      const list = rows[0] && rows[0].parentElement;
      const listRect = list.getBoundingClientRect();
      const allVisible = rows.every((row) => {
        const rect = row.getBoundingClientRect();
        return rect.top >= listRect.top - 0.5 && rect.bottom <= listRect.bottom + 0.5;
      });
      const extractButton = document.querySelector('[data-sop-act=extract]');
      console.log('tenRows=' + rows.length);
      console.log('tenVisible=' + allVisible);
      console.log('aboveButtons=' +
        (rows[0].getBoundingClientRect().top < extractButton.getBoundingClientRect().top));
      console.log('tenScrollable=' + (list.scrollHeight > list.clientHeight + 1));
    }, 1500);
    setTimeout(() => {
      document.querySelector('[data-sop-act=extract]').click();
      document.querySelector('#login-btn').click();
    }, 1600);
    setTimeout(() => {
      const list = document.querySelector('[data-sop-var]').parentElement;
      console.log('overflowRows=' + document.querySelectorAll('[data-sop-var]').length);
      console.log('overflowScrollable=' + (list.scrollHeight > list.clientHeight + 1));
      document.querySelector('[data-sop-act=stop]').click();
    }, 1900);
    """

    def on_ready(page) -> None:  # type: ignore[no-untyped-def]
        page.on("console", lambda msg: logs.append(msg.text))
        page.evaluate(autopilot)

    recorder.run(options, on_ready=on_ready, playwright=playwright_instance)
    assert "tenRows=10" in logs
    assert "tenVisible=true" in logs
    assert "aboveButtons=true" in logs
    assert "tenScrollable=false" in logs
    assert "overflowRows=11" in logs
    assert "overflowScrollable=true" in logs


def test_extract_disabled_input_via_hover_confirm(
    tmp_path: Path, playwright_instance
) -> None:  # type: ignore[no-untyped-def]
    """disabled 控件不派发 click，靠悬停 + 再按 Alt+X 用 elementFromPoint 提取。"""
    env = EnvConfig(name="dev", browser=BrowserConfig(test_id_attribute="data-test"))
    options = RecordOptions(
        url=DISABLED_FIXTURE.as_uri(), out=tmp_path / "disabled.yaml", headless=True
    )
    recorder = Recorder(REPO_ROOT, env)
    logs: list[str] = []

    autopilot = """
    const fireAlt = (code) => window.dispatchEvent(
      new KeyboardEvent('keydown', { code, altKey: true, bubbles: true, cancelable: true })
    );
    setTimeout(() => fireAlt('KeyX'), 200);
    setTimeout(() => {
      const box = document.querySelector('#order-no').getBoundingClientRect();
      document.dispatchEvent(new MouseEvent('mousemove', {
        clientX: box.left + box.width / 2,
        clientY: box.top + box.height / 2,
        bubbles: true
      }));
    }, 400);
    setTimeout(() => fireAlt('KeyX'), 650);
    setTimeout(() => {
      console.log('vars=' + document.querySelectorAll('[data-sop-var]').length);
      document.querySelector('[data-sop-act=stop]').click();
    }, 850);
    """

    def on_ready(page) -> None:  # type: ignore[no-untyped-def]
        page.on("console", lambda msg: logs.append(msg.text))
        page.evaluate(autopilot)

    out = recorder.run(options, on_ready=on_ready, playwright=playwright_instance)
    flow = load_flow(out, REPO_ROOT)
    assert [step.action for step in flow.steps] == ["goto", "extract"]
    extract_step = flow.steps[1]
    assert extract_step.params.as_ == "order_no"  # type: ignore[attr-defined]
    assert extract_step.params.attr == "value"  # type: ignore[attr-defined]
    assert "vars=1" in logs


def test_paste_value_auto_adds_extract(
    tmp_path: Path, playwright_instance
) -> None:  # type: ignore[no-untyped-def]
    env = EnvConfig(name="dev", browser=BrowserConfig(test_id_attribute="data-test"))
    options = RecordOptions(url=FIXTURE.as_uri(), out=tmp_path / "paste.yaml", headless=True)
    recorder = Recorder(REPO_ROOT, env)
    autopilot = """
    setTimeout(() => {
      const input = document.querySelector('[data-test=username]');
      input.value = 'Hello World';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      input.dispatchEvent(new Event('change', { bubbles: true }));
    }, 250);
    setTimeout(() => document.querySelector('[data-sop-act=stop]').click(), 700);
    """

    out = recorder.run(
        options,
        on_ready=lambda page: page.evaluate(autopilot),
        playwright=playwright_instance,
    )
    flow = load_flow(out, REPO_ROOT)
    assert [step.action for step in flow.steps] == ["goto", "extract", "fill"]
    assert flow.steps[1].params.target.text == "Hello World"  # type: ignore[attr-defined]
    assert flow.steps[2].params.value == "{{hello}}"  # type: ignore[attr-defined]


def test_async_disabled_button_adds_enabled_assert(
    tmp_path: Path, playwright_instance
) -> None:  # type: ignore[no-untyped-def]
    env = EnvConfig(name="dev", browser=BrowserConfig(test_id_attribute="data-test"))
    options = RecordOptions(url=FIXTURE.as_uri(), out=tmp_path / "async.yaml", headless=True)
    recorder = Recorder(REPO_ROOT, env)
    autopilot = """
    setTimeout(() => document.querySelector('#async-save').click(), 200);
    setTimeout(() => document.querySelector('[data-sop-act=stop]').click(), 1000);
    """

    out = recorder.run(
        options,
        on_ready=lambda page: page.evaluate(autopilot),
        playwright=playwright_instance,
    )
    flow = load_flow(out, REPO_ROOT)
    assert [step.action for step in flow.steps] == ["goto", "click", "assert"]
    assert flow.steps[2].params.state == "enabled"  # type: ignore[attr-defined]


def test_record_dialog_decisions_become_dialog_steps(
    tmp_path: Path, playwright_instance
) -> None:  # type: ignore[no-untyped-def]
    env = EnvConfig(name="dev", browser=BrowserConfig(test_id_attribute="data-test"))
    options = RecordOptions(url=FIXTURE.as_uri(), out=tmp_path / "dialogs.yaml", headless=True)
    calls: list[tuple[str, str, str]] = []

    def decider(kind: str, message: str, default_value: str):
        calls.append((kind, message, default_value))
        if kind == "confirm":
            return "dismiss", None
        if kind == "prompt":
            return "accept", "sop"
        return "accept", None

    recorder = Recorder(REPO_ROOT, env, dialog_decider=decider)
    logs: list[str] = []
    autopilot = """
    setTimeout(() => document.querySelector('#alert-btn').click(), 200);
    setTimeout(() => document.querySelector('#confirm-btn').click(), 500);
    setTimeout(() => document.querySelector('#prompt-btn').click(), 800);
    setTimeout(() => {
      console.log('confirm=' + document.querySelector('#confirm-result').innerText);
      console.log('prompt=' + document.querySelector('#prompt-result').innerText);
      document.querySelector('[data-sop-act=stop]').click();
    }, 1100);
    """

    def on_ready(page) -> None:  # type: ignore[no-untyped-def]
        page.on("console", lambda msg: logs.append(msg.text))
        page.evaluate(autopilot)

    out = recorder.run(options, on_ready=on_ready, playwright=playwright_instance)
    flow = load_flow(out, REPO_ROOT)

    assert calls == [
        ("alert", "hello alert", ""),
        ("confirm", "please confirm delete", ""),
        ("prompt", "enter your name", ""),
    ]
    assert "confirm=dismissed" in logs
    assert "prompt=name:sop" in logs
    assert [step.action for step in flow.steps] == ["goto", "dialog", "dialog", "dialog"]

    alert, confirm, prompt = flow.steps[1:]
    assert alert.params.target.testid == "alert"  # type: ignore[attr-defined]
    assert alert.params.decision == "accept"  # type: ignore[attr-defined]
    assert confirm.params.target.testid == "confirm"  # type: ignore[attr-defined]
    assert confirm.params.decision == "dismiss"  # type: ignore[attr-defined]
    assert confirm.params.prompt_text is None  # type: ignore[attr-defined]
    assert prompt.params.target.testid == "prompt"  # type: ignore[attr-defined]
    assert prompt.params.decision == "accept"  # type: ignore[attr-defined]
    assert prompt.params.prompt_text == "sop"  # type: ignore[attr-defined]


def test_choose_dialog_reads_terminal_decision(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    recorder = Recorder(REPO_ROOT, EnvConfig(name="dev"))

    monkeypatch.setattr("builtins.input", lambda prompt: "")
    assert recorder._choose_dialog("confirm", "保存？", "") == ("accept", None)

    monkeypatch.setattr("builtins.input", lambda prompt: "c")
    assert recorder._choose_dialog("confirm", "保存？", "") == ("dismiss", None)

    monkeypatch.setattr("builtins.input", lambda prompt: "")
    assert recorder._choose_dialog("prompt", "姓名？", "默认值") == (
        "accept",
        "默认值",
    )

    monkeypatch.setattr("builtins.input", lambda prompt: "sop")
    assert recorder._choose_dialog("prompt", "姓名？", "") == ("accept", "sop")

    def eof(prompt: str) -> str:
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)
    assert recorder._choose_dialog("alert", "提示", "") == ("dismiss", None)


def test_template_url_uses_env_base() -> None:
    recorder = Recorder(REPO_ROOT, EnvConfig(name="dev", base_url="https://example.com"))
    assert (
        recorder._template_url("https://example.com/path?q=1")
        == "{{env.base_url}}/path?q=1"
    )
    assert recorder._template_url("https://other.example/x") == "https://other.example/x"
