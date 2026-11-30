# 05 流程 DSL（core/models.py）

流程是纯数据的 YAML。`core/models.py` 负责把它加载成经过完整校验的 `Flow` 对象，
并处理片段复用（`include_steps`）、定位复用（`locators` + `ref`）与页面对象常量
（`pages.<module>.<CONST>`）。

## 1. `Flow` 模型

```python
class Flow(BaseModel):
    version: int = 1
    name: str = ""                     # 默认取文件名 stem
    description: str = ""
    env: str | None = None             # 未指定时 CLI 回退 dev
    timeout: float = 90                # 整场预算（秒）
    default_step_timeout: float = 12   # 单步默认超时
    retries: int = 1                   # 超时重试次数（总尝试 retries+1）
    browser: Literal["chromium", "firefox", "webkit"] = "chromium"
    storage_state: str | None = None
    save_storage_state: str | None = None
    requires: list[str] = []           # 声明依赖，批量执行自动排序
    include_steps: list[str] = []      # 复用步骤片段
    locators: dict[str, Target] = {}   # 命名定位描述
    steps: list[Step]                  # 至少 1 步
```

- `extra="forbid"`：未知顶层字段直接报错。
- `version` 必须属于 `SUPPORTED_VERSIONS = {1}`，否则报「不支持的流程版本」。
- `steps` 使用 `min_length=1`。

## 2. `Step` 模型与参数拆分

`Step` 只保留公共字段，动作私有参数放在 `params`（动态 `BaseModel`）：

```python
class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)
    action: str
    name: str | None = None
    timeout: float | None = None
    retries: int | None = None
    retry_on_timeout: bool | None = None
    optional: bool = False
    key: bool = False
    params: BaseModel = Field(exclude=True)   # 由动作模块的 Params 校验
```

核心是 `model_validator(mode="before")` 的 `_split_params`：

1. 取出 `action`，必须是字符串且已被注册（通过 `registry.get(action)`）。
2. 把 `STEP_COMMON_FIELDS`（`action/name/timeout/retries/retry_on_timeout/optional/key`）
   从字典中剥离。
3. 剩下的字段交给 `module.Params.model_validate(values)`，失败时把 Pydantic 错误
   格式化成中文提示「动作 X 的参数不合法」。
4. 返回 `{"action": action, "params": params, **common}`。

这使得**新增动作只需新增模块**，`models.py` 无需改动。

`Step.title` 属性：`name or action`，用于截图文件名与报告展示。

### 公共字段一览

| 字段 | 说明 |
| --- | --- |
| `name` | 步骤名，也是截图文件名的一部分 |
| `timeout` | 本步超时（秒），默认取 `default_step_timeout` |
| `retries` | 本步超时重试次数，覆盖流程级 `retries` |
| `retry_on_timeout` | 是否允许超时重试；不写则跟随动作的 `RETRY_SAFE` |
| `optional` | 失败不中断流程，报告标记为警告 |
| `key` | 关键步骤，`--shots key` 时截图 |

## 3. 加载管线 `load_flow(path, project_root) -> Flow`

```mermaid
flowchart TD
    A[读取 YAML safe_load] --> B{顶层是映射?}
    B -- 否 --> E[FlowError]
    B -- 是 --> C[检查 version]
    C --> D[遍历 include_steps]
    D --> F[_load_steps_fragment 递归加载<br/>合并 steps 与 locators<br/>检测循环引用]
    F --> G[合并流程自身 locators]
    G --> H[_resolve_locator_values<br/>字符串 → pages.* 常量字典]
    H --> I[合并主 steps]
    I --> J[_resolve_step_targets<br/>target 字符串 / {ref} → 定位描述]
    J --> K[Flow.model_validate]
    K --> L[返回 Flow]
```

### 3.1 `include_steps` 片段复用

`_load_steps_fragment(path, project_root, stack)`：
- 片段可以是步骤列表（`list`），也可以是映射（含 `steps` / `locators` / `include_steps`）。
- 支持片段继续 `include_steps`（路径相对片段文件或项目根）。
- 用 `resolved` 路径集合检测循环引用，命中报 `include_steps 存在循环引用`。
- 返回 `(steps, locators)`，父流程把片段的步骤放在主 `steps` **之前**。

示例（登录片段被两条流程复用）：

```yaml
# flows/01_login.yaml
include_steps:
  - _partials/saucedemo_login.yaml
steps:
  - action: assert
    url_contains: /inventory.html
```

### 3.2 `locators` + `ref` 定位复用

流程级 `locators` 是「名字 → 定位描述」：

```yaml
locators:
  inventory.container: pages.saucedemo.INVENTORY_CONTAINER   # 来自页面对象
  login.username: {testid: username, css: "#user-name"}       # 内联
steps:
  - action: assert
    target: inventory.container        # 字符串简写
  - action: click
    target: {ref: login.username}      # 显式 ref
```

`_resolve_step_targets` 规则：
- `target` 是字符串 → 当作 locators 的名字，必须存在，否则 `引用了不存在的 locators.<name>`。
- `target` 是 `{ref: name}` → 只允许 `ref` 一个键（不能与其他字段共存）；
  名字必须存在。
- 解析结果通过 `copy.deepcopy` 注入，避免多条步骤共享同一可变对象。

### 3.3 页面对象常量 `pages.<module>.<CONST>`

`_load_page_constant(spec, project_root)`：
- 解析 `pages.<module>.<CONST>`（也接受省略 `pages.` 前缀）。
- `load_page_module(module_name, project_root)` 从 `pages/<module>.py` 动态加载模块
  （模块名加 `sop_page_<module>` 前缀，插入项目根到 `sys.path`）。
- 逐级 `getattr` 取常量，要求最终值是 `dict`，否则报错。

`_resolve_locator_values` 遍历 locators：字符串走页面对象解析，`dict` 直接保留，
其他类型报错。

### 3.4 版本检查

加载阶段与 `Flow` 校验阶段都会检查 `version`，双保险。

## 4. `validate_flow(flow, project_root) -> list[str]`

`--dry-run` 的**额外**检查（语法错误在 `load_flow` 已抛出）。遍历步骤，若动作模块实现了
`validate(step, project_root)` 就调用它收集错误：

- `upload.validate`：检查待上传文件是否存在。
- `run.validate`：检查脚本文件是否存在。

返回 `["步骤 N（标题）: 问题", ...]`。

## 5. 模板插值（core/template.py）

`TemplateContext` 提供 `{{变量}}` 插值，支持：

- `{{env.base_url}}`、`{{env.username}}`：来自 `configs/env.<name>.yaml` 的 `template_values()`。
- `{{products}}` 或 `{{vars.products}}`：`extract` 步骤产出的变量。
- 整个字符串只有一个占位符时保留原始类型（列表 / 数字）。
- 若占位符是复杂类型（dict/list）且与字符串拼接，抛 `TemplateError`。
- 缺失变量抛 `TemplateError`。

### 查找顺序（`_lookup_path`）

1. 根是 `env` / `vars` / `data` → 从对应字典逐级取。
2. 完整路径直接命中 `data` → 返回。
3. 根名在 `vars` 中 → 从 vars 取。
4. 根名在 `env` 中 → 从 env 取。
5. 否则 `TemplateError("模板变量不存在")`。

`env` 由 `_LazyEnvDict` 提供：访问某个键时才解析对应的 `${VAR}`，
所以未使用的环境变量缺失不会阻塞流程。

## 6. 条件与循环

步骤支持三个公共字段：

| 字段 | 说明 |
| --- | --- |
| `when` | 条件不满足时标记为 `skipped`，不中断流程、不算失败 |
| `foreach` | 列表或模板变量路径，逐项执行本步 |
| `foreach_as` | 循环变量名，默认 `item` |

```yaml
- action: click
  target: {testid: promo-close}
  when:
    visible: {testid: promo-dialog}

- action: assert
  text: 已登录
  when: {var: login_ok, truthy: true}

- action: fill
  target: {testid: tag}
  value: "{{item}}"
  foreach: "{{tags}}"
```

`when` 支持：
- 变量：`var` + `equals / not_equals / contains / truthy / exists`；
- 页面：`url_contains`、`visible`（定位描述）、`hidden`（定位描述）。

数据驱动执行由 CLI 完成，每行数据独立跑一遍整条流程：

```bash
sop run flows/checkout.yaml --data data/users.csv
```

```yaml
- action: fill
  target: {testid: username}
  value: "{{data.username}}"
```

`set_var(name, value)` 同时写入 `vars[name]` 和 `data[name]`，因此 `{{name}}` 与
`{{vars.name}}` 都可用。

### `render` 的递归能力

`render` 对 `str` / `dict` / `list` 递归处理，因此整个 `params` 字典可以一次性渲染：

```python
rendered = template.render(step.params.model_dump(by_alias=True))
```

## 7. 示例流程要点

`flows/01_login.yaml` 展示了完整能力组合：

- `include_steps` 复用 `_partials/saucedemo_login.yaml`（登录 6 步）。
- `save_storage_state: .auth/saucedemo.json` 保存登录态。
- `select`、`screenshot`、`extract`、`run` 混合使用。
- `run` 调用 `scripts/check_products.py` 复用页面对象常量校验商品数量。

`flows/03_reuse_login.yaml` 展示了：

- `requires: [01_login]` 声明依赖。
- `storage_state` 加载历史登录态。
- `locators: inventory.container: pages.saucedemo.INVENTORY_CONTAINER` 复用页面对象。
