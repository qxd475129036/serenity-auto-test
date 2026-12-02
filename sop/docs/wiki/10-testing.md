# 10 测试

测试位于 `tests/`，使用本地静态页 `tests/fixtures/page.html`，不依赖外网。

## 1. 运行

```bash
.venv/bin/python -m pytest -q
```

需要先安装 Playwright chromium（`python -m playwright install chromium`），
因为定位/录制相关测试会启动无头浏览器。

## 2. Fixture（tests/conftest.py）

| Fixture | 作用域 | 说明 |
| --- | --- | --- |
| `playwright_instance` | session | `sync_playwright()`，设置 `test_id_attribute="data-test"` |
| `browser` | session | 启动无头 chromium，结束后关闭 |
| `page` | function | 新建 context + page，打开 `tests/fixtures/page.html` |

`tests/fixtures/page.html` 覆盖：testid、role/name、text、重复元素（3 个 delete）、
隐藏元素、iframe（`#editor-frame` / name=editor / frame.html）、表格行（within 场景）、
用户名输入框、异步按钮（`#async-save`）等。

## 3. 测试文件与覆盖范围

### `test_locator.py` — 定位系统

- `Target` 至少需要一个策略；`first` 与 `index` 互斥。
- 优先级：testid 优先、回退 css、role+name、text。
- 歧义：默认抛 `StepAmbiguity`；`first` / `index` / `multiple` 解决。
- `wait_absent`：hidden / detached。
- frame：css / name / url 三种写法，以及 frame 内 wait_absent。
- within：容器索引 + 子元素。
- `FrameSpec` 恰好一个选择器。
- 非法选择器：加载期拒绝（`##`、未闭合、结尾逗号、XPath `[`）与运行期抛 `LocatorInvalid`。

### `test_engine_retry.py` — 重试与预算

通过 monkeypatch 替换 `core.steps.registry.run` 注入假动作：

- 不安全的 `click` 超时不重试（attempts == 1）。
- `click` 显式 `retry_on_timeout: true` 可重试（attempts == 2）。
- 安全的 `goto` 超时按 `retries` 重试（attempts == retries+1）。
- 断言 `StepAssertion` 永不重试。
- 单步超时被整场剩余预算钳制（`remaining=0.5` 时 `max(timeout_ms) <= 500`，耗时 < 0.8s）。
- `assert value` 校验输入框实际值（通过/失败）。

### `test_actions_contract.py` — 动作契约

遍历 `registry.actions()`，断言每个模块：
- `ACTION` 与注册名一致；
- `LABEL` 非空字符串；
- `RETRY_SAFE` 是 bool；
- `Params` 是 `BaseModel` 且 `extra == "forbid"`；
- `run` 可调用。
并断言动作名唯一。

### `test_models.py` — 流程加载

- 加载 `01_login.yaml`：步骤数、locators 解析、include 片段在前、`validate_flow` 通过。
- `include_steps` 合并（`02_add_to_cart` 步骤数、key 位置）。
- `requires` 与 `storage_state`（`03_reuse_login`）。
- 错误场景：未知 locator 引用、未知动作、不支持的版本、缺页面对象模块。
- `retry_on_timeout` 解析。

### `test_template.py` — 模板插值

- env / vars / 直接变量查找。
- 单占位符保留类型（列表）。
- 复杂类型拼进字符串报错。
- 缺失变量报错。
- 递归渲染 dict/list。

### `test_report.py` — 报告

- 用 Pillow 生成临时 PNG，构造 `FlowResult`，断言报告包含名称、步骤名、
  `data:image/png;base64`，且 `report_path` 回填。
- `Redactor` 替换敏感值（text 与 obj）。

### `test_recorder.py` — 录制器

单元 + 无头端到端：

- 定位生成：多策略合并（testid/role/text/xpath/css）、frame 附加、动态文本拒绝、within 收窄。
- 连续 fill 合并。
- 敏感值 → env 占位符；字段级占位符 + 告警；非敏感保持字面量。
- extract 后粘贴引用变量；断言输入值；异步 disabled→enabled 自动补 assert。
- 页面对象常量复用与 `pages.<module>.<CONST>` 输出。
- 生成 YAML 可被 `load_flow` + `validate_flow` 读回。
- 端到端（`on_ready` 注入 autopilot JS）：click/fill/assert/screenshot 顺序、
  extract/paste、异步等待、最后写出并通过校验。
- `_template_url` 复用 `env.base_url`。

### 新增测试（本轮改进）

- `test_config_lazy.py`：`${VAR}` 惰性解析、`${VAR:-默认}`、显式 `secrets`、晚解析自动脱敏。
- `test_result_store.py`：`result.json` 往返、批量目录加载、失败结果占位。
- `test_engine_features.py`：`when` 变量/URL/可见性、`foreach` 展开、`extract secret` 脱敏、
  `goto expect_status` 与默认 4xx/5xx 警告。
- `test_cli.py`：批量逐条容错、报告不含明文、`sop report` 重建、`--data` 数据驱动、
  `when` 跳过、`sop clean --keep`。
- `test_locate.py`：`sop locate` 点选元素输出 Target。
- `test_workers.py`：`readonly` 流程 `--workers 2` 并行与报告汇总。

CI 位于 `.github/workflows/ci.yml`：安装依赖与 chromium 后执行 `pytest` 和
`sop run flows/ --dry-run`（注入假 `SAUCEDEMO_PASSWORD`）。

## 4. 扩展测试建议

- 新增动作后，`test_actions_contract` 会自动覆盖契约；补充针对该动作参数的用例。
- 涉及副作用/重试语义的改动，优先在 `test_engine_retry` 增加假动作用例。
- 定位能力（frame/within/歧义）改动，优先扩展 `tests/fixtures/page.html` 与
  `test_locator.py`。
- 报告/脱敏改动，在 `test_report.py` 增加明文不应出现的断言。

## 5. 与示例流程的关系

- 测试不依赖 `saucedemo.com`，避免公开站点改版导致的误判。
- 示例流程（`flows/`）用于人工演示与 `--dry-run` 冒烟，不属于自动化测试基线。
