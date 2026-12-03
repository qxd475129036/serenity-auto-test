# 07 录制器（core/recorder.py）

录制器把浏览器里的真实点击 / 输入转换成现有流程 YAML。它只负责**采集事件、挑选定位、
生成数据**；执行仍由 `core/engine.py` 完成，不引入第二套执行内核，也不改变流程 schema。

## 1. 整体数据流

```mermaid
flowchart LR
    A[注入 init script 到每个页面/iframe] --> B[采集 click/input/change/keydown]
    B --> C[window.__sop_emit(payload)]
    C --> D[Recorder._on_event]
    D --> E[_handle 分发事件类型]
    E --> F[Descriptor.from_payload]
    F --> G[choose_target 挑选定位策略]
    G --> H[StepBuilder 累积步骤 + 去重 locators]
    H --> I[ValuePolicy 处理敏感输入]
    I --> J[flow_data → yaml.safe_dump]
    J --> K[load_flow + validate_flow 自校验]
```

## 2. 入口与参数

```python
@dataclass
class RecordOptions:
    url: str
    out: Path
    env_name: str = "dev"
    name: str | None = None
    include_steps: list[str] = []
    page_objects: list[str] = []
    browser: str = "chromium"
    storage_state: str | None = None
    headless: bool = False       # 测试用
```

`Recorder.run(options, on_ready=None, *, playwright=None)`：
- 传入 `playwright` 时复用外部实例（测试用），否则自行 `sync_playwright()`。
- `_run` 负责浏览器启动、注入脚本、事件循环、写出 YAML、校验。

## 3. 网页端采集脚本

`build_init_script(test_id_attribute)` 生成注入脚本（`_INIT_SCRIPT`），
通过 `context.add_init_script(...)` 注入到每个页面与 iframe（含录制中弹出的新标签页）。脚本能力：

### 3.1 事件采集

| 事件 | 触发条件 | 产出 |
| --- | --- | --- |
| click | 左键点击可交互元素（无修饰键） | `click` |
| input | 输入框停止输入 300ms 后 | `fill` |
| change（select） | 下拉选择变化 | `select`（带 `label` / `value`） |
| change（input/textarea） | 输入框失焦变化 | `fill`（带 `source`，用于粘贴溯源） |
| keydown | Alt+S/W/A/X/E | 截图 / 等待 / 断言 / 提取 / 结束 |

事件通过 `context.expose_binding("__sop_emit", recorder._on_event)` 回传 Python；
浮层通过 `__sop_vars` 拉取当前已提取变量列表（页面导航后重新拉取）。

### 3.2 浮层与快捷键

页面右下角浮层按钮：

| 按钮 | 快捷键 | 行为 |
| --- | --- | --- |
| 截图 | Alt+S | 插入一条 `screenshot`；刚点击过异步操作时提示先等待 |
| 等待出现 | Alt+W | 一次性模式：下一次点击生成 `wait_for` |
| 断言文本 | Alt+A | 一次性模式：下一次点击生成 `assert`（输入框生成 value 断言） |
| 提取变量 | Alt+X | 进入模式后点击元素提取；disabled / 不可点击的控件把鼠标移上去再按一次 Alt+X（悬停高亮） |
| 结束录制 | Alt+E | 保存 YAML 并关闭浏览器 |

提取变量有两种触发方式：

- 普通可点击元素：进入模式后直接点击，录制器监听 `click` 取值；
- disabled / readonly / 被遮罩盖住的控件：这类元素不派发 `click`，把鼠标悬停在目标上（浮层会高亮橙色边框），再按一次 Alt+X，用 `document.elementFromPoint` 取当前指向的元素提取。

按钮上方是变量面板，列出每次「提取变量」得到的 `{{名称}}` 和值预览；最多完整显示 10 条，超出后可滚动，点 `×` 删除单个变量：

- 点击某个变量会写入当前/最近聚焦的输入框（也支持 textarea）；
- 写入时触发 `input` / `change`，让 React/Vue 等受控组件同步状态；
- 同时生成一条 `fill`，值为 `{{变量名}}`，不依赖字面量反查，空值和短值也能正确录成变量；
- 没有聚焦输入框时给出提示，不会写入页面上的任意元素。

### 3.3 浏览器原生对话框

`page.on("dialog", recorder._on_dialog)` 接管 `alert / confirm / prompt`：录制器在终端询问「确定 / 取消」，prompt 可再输入确定时填写的文本。触发弹窗的点击步骤会被原地改写为 `dialog`，不再保留 `click`：

```yaml
- action: dialog
  name: 处理 Confirm 的对话框
  target: {testid: confirm}
  decision: dismiss
```

prompt 选择确定时额外写入 `prompt_text`；非点击触发的弹窗仍会按用户选择处理，但无法生成可回放的 `dialog` 步骤，会给出告警。

### 3.4 异步等待自动补齐

`watchDisabled(el, target)` 在点击后轮询元素 `disabled` 状态：若观察到
`disabled → enabled`，emit `async_ready`，录制器在对应 `click` 之后插入
`assert state: enabled`。

### 3.5 元素描述 `describe(el)`

采集：`testid`、`role`（`inferRole`）、`name`（`accessibleName`）、`text`、`css`
（`uniqueCss`）、`xpath`（`uniqueXpath`）、`fieldName`、`inputType`、`form`、`counts`、`scopes`。

- `uniqueCss` 优先 id，其次稳定 `data-*`，最后逐级拼 `nth-of-type`。
- `uniqueXpath` 优先唯一 id，其次唯一稳定 `data-*`，再尝试最近唯一祖先锚点下的相对路径，
  最后退回绝对路径；同时用 `xpathCount` 记录命中数。

### 3.6 多标签页（录制期间弹出的新页面）

绑定与注入脚本挂在 `BrowserContext` 上，所以 `target=_blank` / `window.open` 弹出的新标签页同样有浮层与
`__sop_emit` / `__sop_vars`。`Recorder` 通过 `context.on("page", ...)` 接管新页面：

- 弹窗由刚记录的点击触发时，把该 `click` 步骤原地改写成 `new_tab`（回放用 `expect_page` 等新页面）；
- 用户在其它标签页操作时，按 `context.pages` 创建顺序补 `switch_tab {index: N}`；
- 只要还有任一标签页存活，录制主循环就继续，不会因原标签页关闭而提前结束。

## 4. 定位生成（Python 侧）

### `Descriptor`

`Descriptor.from_payload` 把网页回传字段规整为 dataclass，包括 `xpath` 与 `scopes`
（祖先容器候选）。

### `choose_target(descriptor)`

**不再只挑一条策略**，而是把同一元素的多条策略合并成一个 `Target`：

```
testid + role/name + text + xpath + css（+ 可选 frame / within）
```

- `role` 必须在 `ARIA_ROLES` 且 name 非动态文本，否则丢弃 role/name。
- `text` 非动态文本才写入。
- `xpath`、`css` 存在即写入。
- iframe 内元素附加 `frame`（优先 `name`，否则 `url`）。
- 执行时由 `core/locator.py` 按 `testid → role/name → text → xpath → css` 逐条尝试，
  未命中或歧义时继续下一条；旧版单策略 target 无需迁移。

### `_scoped_within(descriptor, role_ok, text_ok)`

仅当语义策略（role/name、text）在全局有歧义、且没有唯一 testid 时启用：
从 `scopes` 中挑第一个能让 role 或 text 唯一命中的祖先容器，写入 `within`。
这样既能缩小范围，又不会在 testid 已经稳定的情况下引入额外的容器解析风险。

### `is_dynamic_text(value)`

判断文本是否更像随机数据（密文、token、纯数字 ID），不适合作为 text 定位：
- 4 位以上纯数字；
- 长度 >= 24 的全十六进制串；
- 长度 >= 24、同时含字母与数字的 base64/alnum 串。

## 5. 步骤构建 `StepBuilder`

| 方法 | 说明 |
| --- | --- |
| `register(target)` | 把定位登记到 `locators`（去重），返回引用名；命中页面对象时写 `pages.<module>.<CONST>` |
| `_unique_name(target)` | 生成可读且唯一的 locator 名（如 `encrypt-form-button-随机生成-32-位`） |
| `add(action, ...)` | 追加步骤 |
| `add_after_click(target, step)` | 把异步等待插到最近一次同目标 `click` 之后 |
| `add_fill(target, value, name)` | 连续输入同目标时合并为一条 |
| `flow_data(...)` | 组装最终 YAML 字典 |

连续输入合并逻辑（`_last_fill`）：同一目标连续 `fill` 只保留最后一次，减少噪声步骤。

## 6. 敏感值处理 `ValuePolicy`

- 非敏感字段：**保持字面量**，不再按值反查 env，避免把用户名/明文意外绑定到密码。
- 敏感判断：`input_type == password` 或字段名匹配 `pass|secret|token|key|credential`。
- 敏感值正好等于某个 env 变量 → 写 `{{env.<key>}}`。
- 否则写字段级占位符（如 `decrypt-password` → `{{env.decrypt_password}}`）并告警提示补齐配置。
- 提取的变量在粘贴到其他输入框时写 `{{变量名}}`；也可以在浮层变量面板点击变量直接填入当前输入框。

## 7. 页面对象复用 `PageObjectIndex`

- 加载 `--page-object <module>` 指定的 `pages/<module>.py`，把其中的 `dict` 常量建成索引：
  精确匹配、按 testid、按 role+name。
- `register` 命中时，`locators` 写 `pages.<module>.<CONST>`，与手写流程共用页面对象。
- 带 `frame/within` 的定位不走页面对象复用（避免丢失作用域）。

## 8. 写出与自校验（`_write`）

1. `name = options.name or slugify(out.stem)`。
2. `builder.flow_data(...)` 组装 `version/name/description/env/locators/steps/include_steps`。
3. `yaml.safe_dump(allow_unicode=True, sort_keys=False)` 写文件。
4. `load_flow(out, project_root)` + `validate_flow(flow, project_root)` 做一次等价 dry-run。
   设置 `recorder.validation_ok`。
5. 打印可直接运行的 `sop run <文件> --env <环境>`。
6. `_print_env_hint`：若 goto 地址与 `env.base_url` 不一致，提示应配置哪个 env 文件。

CLI 依据 `recorder.validation_ok` 返回 0 或 1。

## 9. `_template_url(url)`

goto 地址若等于 `env.base_url` 或以 `base_url/` 开头，写成 `{{env.base_url}}`（可拼接后缀），
使录制结果可直接跨环境运行。

## 10. 已知边界

录制器覆盖 `click / fill / select / wait_for / extract / assert / screenshot / dialog`。不支持：

- hover、拖拽、双击、右键、文件上传/下载；
- 用 Enter 提交表单（页面会提示改为点击提交按钮）；
- 多标签页
- 剪贴板内容读取/校验；
- 循环、数据驱动、复杂嵌套容器（可录制后手工调整 `within`）；
- 除已自动覆盖的异步模式外的任意异步结果自动等待（已覆盖：按钮 disabled → 恢复、`fill` 值被异步重置、jquery-simple-combobox 选项加载；其余用 Alt+W 标记）。
