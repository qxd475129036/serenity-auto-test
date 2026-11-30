# 03 执行引擎（core/engine.py）

执行内核 `FlowRunner` 负责一次流程运行的完整生命周期：启动浏览器、逐步渲染参数、
调度动作、处理超时与重试、采集证据，最后产出 `FlowResult`。

## 1. 核心数据结构

### `RunOptions`（dataclass）

命令行覆盖项，传入 `FlowRunner`：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `headed` | `False` | 是否显示浏览器窗口 |
| `shots` | `"key"` | 截图策略：`every` / `key` / `fail` |
| `trace` | `False` | 是否记录 Playwright trace |
| `browser` | `None` | 覆盖流程里的浏览器 |
| `timeout` | `None` | 覆盖整场超时预算（秒） |

### `FlowRunner`

```python
FlowRunner(project_root: Path, env_config: EnvConfig,
           options: RunOptions, console: Console | None = None)
```

构造参数：
- `project_root`：项目根目录，用于解析 `storage_state`、脚本、上传文件等相对路径。
- `env_config`：`EnvConfig`，提供 `browser`、`vars`、`secrets` 等。
- `options`：`RunOptions`。
- `console`：终端输出，默认新建 `Console()`。

## 2. 一次运行的完整流程（`run` 方法）

`FlowRunner.run(flow, run_dir) -> FlowResult`：

1. 记录 `started_at`、`monotonic` 起点，创建 `Redactor`（来自 `env.redactor()`）。
2. 创建 `Evidence(run_dir, options.shots, redactor)`。
3. 初始化 `TemplateContext({"env": env.template_values(), "vars": {}})`。
4. 计算整场 `budget = options.timeout or flow.timeout`。
5. 进入 `sync_playwright()`：
   - `playwright.selectors.set_test_id_attribute(env.browser.test_id_attribute)`（全局设置）。
   - `_launch` 启动浏览器；`_new_context` 新建 context（注入 viewport / locale / storage_state）。
   - 新建 page，`evidence.bind_console(page)` 绑定控制台错误监听。
   - `options.trace` 为真时启动 tracing。
   - 计算 `deadline = started + budget`，遍历步骤。
6. 逐步调用 `_run_step`；任一步 `failed` 则记录错误并 `break`。
7. 全部通过时调用 `_save_storage` 保存登录态。
8. tracing 结束时写出 `trace.zip`。
9. `finally` 关闭 context / browser（吞掉关闭异常）。
10. 用 `_append_skipped` 补齐未执行的步骤为 `skipped`，`evidence.write_console()`。
11. 返回 `FlowResult`（含 steps、console_errors、warnings、trace_path、error 等）。

关键点：
- 整场预算不足（`remaining <= 0.1`）会直接标记 `整场超时` 并停止。
- 顶层 `except Exception` 兜底异常，转成脱敏错误信息，保证函数始终返回结果。

## 3. 单步执行与重试语义（`_run_step`）

签名：

```python
_run_step(index, total, step, flow, page, evidence,
          template, redactor, remaining_s) -> StepResult
```

算法：

1. **参数渲染**：`_render_params(step, template)` 对 `step.params.model_dump(by_alias=True)`
   做模板插值，再用同一 `Params` 类型 `model_validate` 回填。渲染失败 → 步骤 `failed`。
2. **预算**：`step_budget = min(step.timeout or flow.default_step_timeout, remaining_s)`；
   `step_deadline = monotonic() + step_budget`。
3. **重试参数**：
   - `retries = step.retries if step.retries is not None else flow.retries`（总尝试 = retries+1）。
   - `module = registry.get(step.action)`。
   - `retry_enabled = step.retry_on_timeout if step.retry_on_timeout is not None else module.RETRY_SAFE`。
4. **尝试循环** `for attempt in range(1, retries + 2)`：
   - 每次先检查 `left = step_deadline - monotonic()`，剩余 `<= 0.05` 直接判超时。
   - `timeout_ms = max(int(left * 1000), 100)`，保证剩余时间被逐步收缩。
   - 构造 `StepContext(page, env, template, evidence, project_root, timeout_ms, step, redactor)`。
   - `registry.run(rendered_step, ctx)` 执行动作；成功则 `passed` 并 `break`。
   - 捕获异常后 `_classify` 归类：
     - 可重试 且 `retry_enabled` 且还有重试次数 且预算仍够 → 记录日志并 `continue`。
     - 可重试但动作为不安全 → 写入提示「如确认无副作用可设置 retry_on_timeout: true」。
     - 否则 `failed` 并 `break`。
5. **optional 降级**：`failed` 且 `step.optional` → 状态改为 `warn`。
6. **截图**：
   - `passed`：`_capture_auto_shot`（`every` 全截；`key` 只截 `key: true`；`screenshot` 动作跳过，由动作自己截）。
   - `failed` / `warn`：`evidence.capture_failure(page, label)` 采集视口/全页/ DOM /控制台。
7. 组装 `StepResult`（duration、attempts、error、logs、shots、failure），按状态调用
   `console.step_ok / step_warn / step_fail`。

### 错误分类（`_classify`）

```python
def _classify(self, exc, redactor) -> tuple[bool, str]:
    if isinstance(exc, (StepTimeout, PlaywrightTimeoutError)):
        return True, redactor.text(f"超时: {_short_error(exc)}")
    if isinstance(exc, (StepAssertion, StepFailure, StepAmbiguity, LocatorInvalid)):
        return False, redactor.text(_short_error(exc))
    if isinstance(exc, PlaywrightError):
        return False, redactor.text(f"Playwright 错误: {_short_error(exc)}")
    return False, redactor.text(f"{type(exc).__name__}: {_short_error(exc)}")
```

返回 `(是否可重试, 展示给用户/报告的错误信息)`。`_short_error` 把空白压成单空格并截断 300 字符。

## 4. 浏览器与上下文辅助

| 方法 | 说明 |
| --- | --- |
| `_launch(playwright, flow)` | `browser_name = options.browser or flow.browser`，`launch(headless=not headed, slow_mo=env.browser.slow_mo)` |
| `_new_context(browser, flow, warnings)` | 注入 `viewport`、`locale`；`flow.storage_state or env.storage_state` 存在则加载，否则追加 warning |
| `_save_storage(context, flow, warnings)` | `flow.save_storage_state or env.save_storage_state`，写登录态；失败只告警 |

`_resolve_path(value, project_root)` 把相对路径解析到项目根目录。

## 5. 其它辅助方法

| 方法 | 作用 |
| --- | --- |
| `_capture_auto_shot(page, evidence, step, shots)` | 依据 `--shots` 策略自动截图，跳过 `screenshot` 动作 |
| `_label(action)` | 取动作模块的 `LABEL`，找不到则回退动作名 |
| `_append_skipped(flow, results)` | 把未执行的步骤补成 `skipped` 结果，保证步数与流程一致 |

## 6. 结果数据结构（core/result.py）

### `StepResult`

| 字段 | 说明 |
| --- | --- |
| `index` / `action` / `action_label` / `name` | 步骤标识 |
| `status` | `passed` / `failed` / `warn` / `skipped` |
| `duration` / `attempts` | 耗时、尝试次数（>1 表示重试过） |
| `error` / `logs` | 错误信息、执行日志 |
| `shots` / `failure` | 截图列表、失败现场 |

### `FlowResult`

含流程元信息（`name`、`description`、`status`、`started_at`、`duration`、`env`、
`base_url`、`headed`、`shots_policy`、`browser`）、`steps`、`console_errors`、`warnings`、
`run_dir`、`trace_path`、`error`、`report_path`，并提供：

- `stats`：`{total, passed, failed, warn, skipped}` 计数。
- `ok`：`status == "passed"`。

## 7. 预算语义小结

- 整场预算：`flow.timeout`（或 `--timeout` 覆盖）。每步开始前扣除已用时间。
- 单步预算：`min(step.timeout 或 default_step_timeout, 整场剩余)`。
- 每次重试都重新计算 `timeout_ms`，因此重试不会突破整场预算。
- `assert` 动作内部多个条件共享同一 `deadline`（详见 [06 动作模块](./06-actions.md)）。
