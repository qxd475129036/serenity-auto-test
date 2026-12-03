# 08 配置 · 证据 · 报告

本章覆盖运行所需的配置加载、敏感信息脱敏、截图与失败现场采集，以及 HTML 报告生成。

## 1. 环境配置（core/config.py）

### 配置文件位置

`configs/env.<name>.yaml`，由 `--env <name>` 选择（默认 `dev`）。示例：

```yaml
name: dev
base_url: https://www.saucedemo.com
vars:
  username: admin
  password: ${SAUCEDEMO_PASSWORD}
browser:
  viewport: [1440, 900]
  locale: en-US
  slow_mo: 0
  test_id_attribute: data-test
```

### 模型

`BrowserConfig`（`extra="forbid"`）：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `viewport` | `[1440, 900]` | `viewport_dict()` 转成 `{width, height}` |
| `locale` | `en-US` | 浏览器 locale |
| `slow_mo` | `0` | 操作减速（毫秒） |
| `test_id_attribute` | `data-testid` | `testid` 对应的 HTML 属性名 |

`EnvConfig`（`extra="forbid"`）：

| 字段 | 说明 |
| --- | --- |
| `name` | 环境名 |
| `base_url` | 基础地址，供 `goto` 的 `/path` 拼接 |
| `vars` | 模板变量（`{{env.xxx}}`） |
| `browser` | `BrowserConfig` |
| `storage_state` / `save_storage_state` | 登录态加载 / 保存 |
| `secrets` | 自动登记的敏感值（`exclude=True`，不参与序列化） |

方法：
- `redactor()`：返回 `Redactor(self.secrets)`。
- `template_values()`：`{"name", "base_url"?, **vars}`，注入 `{{env.*}}`。

### `${VAR}` 惰性解析与敏感值登记

- `_ENV_REF = \$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}` 匹配 `\$\{VAR\}` 与 `\$\{VAR:-默认值\}`。
- `load_env_config` **不读取环境变量**，只做结构校验。
- `template_values()` 返回 `_LazyEnvDict`：模板访问 `{{env.xxx}}` 时才解析该键；
  缺失且无默认值 → `ConfigError`。因此不使用某个变量的流程不会被它阻塞。
- `resolved_vars()` 一次性解析全部 vars（录制器使用，缺失时抛 `ConfigError`）。
- 敏感值来源：
  - 环境变量名或 vars 键名匹配 `(PASS|SECRET|TOKEN|KEY|CREDENTIAL)`；
  - 配置显式 `secrets: [session, cookie]` 列出 vars 键名。
- 解析敏感变量时通过 `_remember_secret()` 登记到 `Redactor`，因此“晚解析”的值也能脱敏。

```yaml
secrets: [session]
vars:
  session: ${SESSION_ID}
  optional: ${NOT_SET:-fallback}
```

## 2. 脱敏（core/redact.py）

### `Redactor`

```python
class Redactor:
    def __init__(self, secrets: list[str] | None = None)
    def add(self, secret: str | None) -> None
    def text(self, value: object) -> str          # 替换所有出现为 ***
    def obj(self, value: Any) -> Any              # 递归脱敏
```

- 仅登记长度 >= 2 的值，按长度降序替换（长串优先，避免子串误替换）。
- 应用位置：终端错误、步骤日志、报告、DOM 快照、控制台日志。

### `slugify(text, limit=60)`

保留中文、字母、数字、`.`、`-`，其余转连字符，压缩连续连字符，用于运行目录名与截图文件名。

## 3. 证据采集（core/evidence.py）

### 数据结构

```python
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
```

### `Evidence`

一次流程运行对应一个独立目录。

| 方法 | 作用 |
| --- | --- |
| `bind_console(page)` | 监听 `console`（仅 error）与 `pageerror`，脱敏后追加到 `console_errors` |
| `shot(page, label, *, full_page=False)` | 序号 + slugify 命名截图（如 `01-打开登录页.png`），`animations="disabled"` |
| `capture_failure(page, label, index=None)` | 视口截图 + 全页截图 + `failure-NN-*.html`（脱敏 DOM）+ `console-NN-*.log`；多个 optional 失败不再互相覆盖；`capture_dom=False` 时跳过 DOM |
| `write_console()` | 流程结束时写 `console.log` |

### `make_run_dir(base, name)`

`runs/<YYYYmmdd-HHMMSS>_<slug>/`，重名时追加 `-2`、`-3`… 保证唯一。

## 4. 报告（core/report.py + templates/report.html）

### 结果持久化与 `write_report`

每个流程运行目录写 `result.json`（`core/result.py`）：

- 流程元信息、状态、耗时、env、base_url、browser、trace、错误摘要与完整详情；
- 步骤：状态、耗时、attempts、`error`/`error_detail`、日志、警告、定位策略/目标、截图相对路径、失败证据相对路径。

引擎每步结束调用 `write_result` 原子落盘，中途崩溃也保留已完成步骤。
`load_result` / `load_results` 可读回，`sop report` 据此重建报告。

`write_report(results, report_path, project_root, *, title=..., embed="thumbnail")`：

1. 定位模板：优先 `project_root/templates/report.html`，否则仓库内 `templates/`。
2. `_flow_payload` 转换流程与步骤；额外统计 `strategy_counts` / 兜底使用率。
3. `totals` 汇总流程/步骤/耗时、`ok`、定位策略分布。
4. 渲染 `report.html`；`write_index(runs_dir)` 生成 `runs/index.html` 历史索引。

### 图片模式（`--embed`）

- `thumbnail`（默认）：Pillow 生成 JPEG 缩略图内嵌，报告体积显著下降；
- `full`：原图 base64 内嵌，单文件可离线转发；
- `none`：不内嵌，仅提供原图相对链接。

全页截图超过 1920×6000 会在采集时等比缩小（`MAX_FULL_PAGE`）。

### 模板结构（templates/report.html）

- 顶部汇总卡片：结论（全部通过/存在失败）、步骤通过数、耗时、环境（取 `flows[0]`）。
- 批量模式渲染流程汇总表（状态、步骤数、耗时、运行目录）。
- 每个流程一个 `section`：元信息 chips、错误/警告横幅、步骤时间线。
- 每个步骤：动作、名称、状态、耗时/尝试次数、错误、截图（`<img>` base64）、
  失败现场（控制台 / DOM 摘录）、可展开的执行日志。

### 状态文本映射

状态、标签与提示文案统一由 `core/report.py` 的 `_I18N` 字典提供，模板通过 `_t["key"]` 取值，
不再硬编码中文。

- 支持语言：`LANGS = ("zh-CN", "ja")`，默认 `zh-CN`；
- 切换方式：`--lang ja`（`run` / `report` / `clean` 均支持），`write_report` / `write_index`
  也可直接传 `lang=`；
- 状态映射：`passed→通过/成功`、`failed→失败`、`warn→警告`、`skipped→跳过`；
- 步骤名称：录制器写入的固定文案（打开页面 / 点击 X / 输入 X / 截图 N / 切换到标签页 N）
  由 `name.*` 模板翻译，用户自定义名称原样保留；截图标题的「全页 / 失败现场」后缀同样跟随语言；
- 模板中引用的每个 `_t[...]` 键在两种语言下都必须存在，由
  `tests/test_report.py::test_template_i18n_keys_are_complete` 保证；
- 新增语言只需在 `_I18N` 中补齐同名字典，并加入 `LANGS`。

## 5. 运行产物示例

```
runs/20261123-114904_01_login/
├── 01-打开登录页.png
├── 02-进入商品列表.png
├── 03-商品列表.png
├── result.json             # 结构化结果（每步落盘）
├── console.log
├── failure-02-进入商品列表.html   # 仅失败时，按步骤命名
├── console-02-进入商品列表.log
├── trace.zip               # 仅 --trace 时
└── report.html
```

批量：`runs/<时间戳>_batch/report.html`，每个流程一个子目录。

## 6. 各状态含义

| status | 含义 | 是否影响流程 `ok` |
| --- | --- | --- |
| `passed` | 通过 | 否 |
| `warn` | `optional: true` 的步骤失败（降级为警告） | 否 |
| `failed` | 失败，流程中断 | 是 |
| `skipped` | `when` 条件不满足，或因前面失败未执行 | 否（仅 `when` 跳过）；失败连带跳过时流程已 failed |

`FlowResult.ok` 只看流程整体状态 `passed`；含警告的流程仍算通过，报告顶部展示警告计数。
