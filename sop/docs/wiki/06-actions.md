# 06 动作模块（core/steps/）

每个浏览器动作对应 `core/steps/` 下的一个模块，通过统一的四件套自动注册，
内核与流程模型都不需要为新增动作改代码。

## 1. 注册机制（core/steps/registry.py）

### 动作模块契约

模块必须提供以下名字：

| 名字 | 类型 | 说明 |
| --- | --- | --- |
| `ACTION` | `str` | YAML 中的 `action` 值 |
| `LABEL` | `str` | 报告与终端里的中文名 |
| `Params` | `pydantic.BaseModel` | 参数模型，约定 `extra="forbid"` |
| `run(step, ctx)` | callable | 执行逻辑，返回 `None` |
| `RETRY_SAFE` | `bool` | 是否允许超时重试（契约测试要求存在） |
| `validate(step, project_root)` | 可选 | dry-run 前置检查，返回问题列表 |

### 自动发现

`registry._discover()`：
- 用 `pkgutil.iter_modules` 扫描 `core/steps` 包。
- 跳过下划线开头模块、`base`、`registry`。
- 缺少 `ACTION / LABEL / Params / run` 报 `RuntimeError`。
- 动作名重复报 `RuntimeError`。
- 结果缓存到 `_MODULES`。

对外 API：
- `actions() -> dict[str, ModuleType]`：全部动作。
- `get(action) -> ModuleType`：取动作，未知动作抛 `FlowError`（附带可用动作列表）。
- `run(step, ctx)`：`get(step.action).run(step, ctx)`。

## 2. 步骤上下文 `StepContext`（core/steps/base.py）

```python
@dataclass
class StepContext:
    page: Page
    env: dict[str, Any]              # 模板 env 数据
    template: TemplateContext
    evidence: Evidence
    project_root: Path
    timeout_ms: int
    step: Any                        # 渲染后的 Step
    redactor: Redactor
    logs: list[str] = []
    shots: list[Shot] = []
    detail: str | None = None

    @property
    def variables(self) -> dict[str, Any]: ...   # template.data["vars"]
    def log(self, message) -> None: ...           # 自动脱敏后写日志
    def set_var(self, name, value) -> None: ...   # 写模板变量
    def shot(self, label, *, full_page=False) -> Shot: ...
```

`STEP_COMMON_FIELDS = {action, name, timeout, retries, retry_on_timeout, optional, key}`，
供 `models.Step._split_params` 剥离公共字段。

## 3. 动作共用工具（core/steps/_util.py）

下划线开头，不会被注册为动作。

| 函数 | 说明 |
| --- | --- |
| `resolve_or_timeout(ctx, target, *, state="visible", multiple=False)` | 调 `locator.resolve`；`LocatorTimeout → StepTimeout`（可重试），`LocatorInvalid → StepFailure`（不重试）；并记录命中策略日志 |
| `playwright_call(description, fn, ctx)` | 包装 Playwright 调用；超时 → `StepTimeout`，其他 → `StepFailure` |
| `absolute_url(url, env)` | `/path` 拼接 `env.base_url` |
| `short(value, limit=120)` | 单行截断，用于日志 |

## 4. 内置动作一览

| action | LABEL | RETRY_SAFE | 主要参数 | 说明 |
| --- | --- | --- | --- | --- |
| `goto` | 打开页面 | ✅ | `url`、`wait_until` | 打开页面；`/path` 拼接 `base_url`；记录 HTTP 状态，4xx 不直接失败 |
| `click` | 点击 | ❌ | `target`、`button`、`click_count` | 先等元素可见再点击 |
| `fill` | 输入 | ❌ | `target`、`value`、`clear` | 默认覆盖，`clear: false` 追加输入 |
| `select` | 下拉选择 | ❌ | `target`、`value` **或** `label` | 二选一 |
| `wait_for` | 等待元素 | ✅ | `target`、`state` | `visible/hidden/attached/detached/enabled/disabled` |
| `assert` | 断言 | ❌ | `target`/`text`/`value`/`attr`/`url_contains`、`state` | 失败不重试 |
| `screenshot` | 截图 | ✅ | `name`、`full_page` | 始终执行 |
| `extract` | 提取数据 | ✅ | `target`、`as`、`attr`、`all` | 结果写入模板变量 |
| `upload` | 上传文件 | ❌ | `target`、`files` | 路径相对项目根 |
| `download` | 下载文件 | ❌ | `target`、`save_as` | 点击触发下载并保存 |
| `run` | 自定义脚本 | ❌ | `file`、`function`、`args` | 执行 `run(ctx, **args)` |

### 4.1 `goto`

```python
class Params(BaseModel):
    url: str
    wait_until: Literal["commit", "domcontentloaded", "load", "networkidle"] = "load"
```

`absolute_url` 处理 `/path`；`page.goto(..., timeout=ctx.timeout_ms)`。
超时 → `StepTimeout`，其他 Playwright 错误 → `StepFailure`。`response.status >= 400`
只记录日志（部分 SPA 深链接返回 404 但前端正常），页面正确性交给后续断言。

### 4.2 `click` / `fill` / `select`

- 都先 `resolve_or_timeout(ctx, params.target)` 再对 `resolved.first` 操作。
- `click`：`click(button=..., click_count=...)`。
- `fill`：`clear=True` 用 `fill(text)`；否则 `press_sequentially(text)` 追加输入。
  写入后会失焦触发浏览器原生 `change`（Playwright 的 `fill` 只派发 `input`，
  日期选择器等控件靠 `change` 把显示文本解析成内部值），再回读确认值未被清空
  （被清空则在超时预算内重试）；`change` 里值被规范化（如 `2026-12-08` →
  `2026/12/08`）视为成功。命中 jquery-simple-combobox（`.scombobox-display`）时
  走专属路径：先等下拉选项加载完成，再优先调插件 `val()` 写入并校验隐藏值
  `.scombobox-value`，文本与选项不匹配时快速失败。
- `select`：`model_validator` 强制 `value` / `label` 二选一。

### 4.3 `wait_for`

`hidden/detached` 走 `wait_absent`；`visible/attached` 走 `resolve_or_timeout`。
`LocatorTimeout → StepTimeout`，`LocatorInvalid → StepFailure`。

### 4.4 `assert`（重点）

`Params` 校验：至少提供 `target / text / value / attr / url_contains` 之一；
`value/attr` 必须提供 `target`；纯文本断言只支持 `visible/attached`。

执行逻辑在一个共享 `deadline` 内依次检查：

1. `url_contains` → `expect(page).to_have_url(re.compile(...))`。
2. `target` + `hidden/detached` → `wait_absent`；失败转 `StepAssertion`。
3. `target` + 其他状态 → `resolve(...)`，再按需断言：
   - `text` → `to_contain_text`
   - `value` → `to_have_value`
   - `attr` → `to_have_attribute`
   - 无附加条件时按 `state` 断言 `to_be_visible / enabled / disabled` 或记录已挂载。
4. 无 `target` 的纯文本 → `page.locator("body").to_contain_text(...)`。

所有 `expect(..., timeout=remaining_ms())` 共享同一 deadline，避免多条件断言成倍放大耗时。
断言失败统一抛 `StepAssertion`，永不重试。

### 4.5 `extract`

```python
class Params(BaseModel):
    target: Target
    as_: str = Field(alias="as", min_length=1)
    attr: Literal["inner_text", "text", "html", "value", "attribute"] = "inner_text"
    attribute: str | None = None
    all: bool = False
```

- `all=True` 时用 `multiple=True` 允许读多元素，返回列表；`_read_all` 对
  `inner_text/text` 用批量 API，其余逐项读取。
- 单个元素走 `_read_one`（`inner_text / text_content / inner_html / input_value / get_attribute`）。
- 结果 `ctx.set_var(params.as_, value)` 写入模板变量，`{{as}}` 可被后续步骤引用。

### 4.6 `screenshot`

标签取 `params.name or step.name or "截图"`，调用 `ctx.shot(label, full_page=...)`。
`--shots` 策略不影响显式 `screenshot` 动作，始终执行。

### 4.7 `upload`

- `files` 可为字符串或列表，相对路径解析到项目根。
- `validate` 在 dry-run 检查文件存在。
- 运行时若缺失文件直接 `StepFailure`。

### 4.8 `download`

`with page.expect_download(...) as info:` 包裹点击，取 `info.value` 后
`download.save_as(target_path)`（相对项目根）。`save_as` 父目录会自动创建。

### 4.9 `run`（自定义脚本）

签名固定为 `run(ctx, **args)`。加载逻辑：

- `_script_path` 解析相对项目根。
- 动态 `importlib.util.spec_from_file_location`，模块名 `sop_user_script_<hash>`。
- 项目根加入 `sys.path`，因此脚本可 `from pages.saucedemo import ...`。
- 调用 `getattr(module, params.function)(ctx, **params.args)`。
- 异常统一包成 `StepFailure`。

可用对象：`ctx.page`、`ctx.variables`、`ctx.env`、`ctx.log(msg)`、`ctx.set_var(name, value)`、
`ctx.project_root`。

示例（`scripts/check_products.py`）：

```python
from pages.saucedemo import INVENTORY_ITEM

def run(ctx, expected=6):
    names = ctx.variables.get("products") or []
    dom_count = ctx.page.get_by_test_id(INVENTORY_ITEM["testid"]).count()
    if len(names) != expected:
        raise AssertionError(f"extract 得到 {len(names)} 个商品，期望 {expected}")
    if dom_count != expected:
        raise AssertionError(f"页面实际有 {dom_count} 个商品，期望 {expected}")
    ctx.log(f"商品数量校验通过: {dom_count} 个")
```

## 5. 扩展新动作

在 `core/steps/` 新建模块，例如 `scroll.py`：

```python
from pydantic import BaseModel, ConfigDict
from .base import StepContext

ACTION = "scroll"
LABEL = "滚动页面"
RETRY_SAFE = True            # 若动作无副作用可声明可重试

class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")
    y: int = 0

def run(step, ctx: StepContext) -> None:
    params: Params = step.params
    ctx.page.mouse.wheel(0, params.y)
    ctx.log(f"滚动 {params.y}px")

# 可选：dry-run 前置检查
def validate(step, project_root) -> list[str]:
    return []
```

无需改 `models.py` / `engine.py`；重启进程后 `registry` 自动发现。
`tests/test_actions_contract.py` 会校验每个动作是否满足契约（含 `RETRY_SAFE` 与
`Params.extra == "forbid"`）。

## 6. 相关文件

| 文件 | 说明 |
| --- | --- |
| `core/steps/base.py` | `StepContext`、`STEP_COMMON_FIELDS` |
| `core/steps/registry.py` | 自动发现与注册 |
| `core/steps/_util.py` | 共用工具 |
| `core/steps/goto.py` 等 | 各动作实现 |
