# 02 模块与依赖

## 1. 模块清单

| 模块 | 职责 | 主要导出 |
| --- | --- | --- |
| `cli.py` | 命令行入口、参数解析、dry-run、批量、requires 排序、报告落盘 | `main`、`build_parser` |
| `core/__init__.py` | 版本号 | `__version__ = "0.1.0"` |
| `core/engine.py` | 执行内核：浏览器生命周期、步骤调度、预算、重试、证据接入 | `FlowRunner`、`RunOptions` |
| `core/models.py` | 流程/步骤 Pydantic 模型、YAML 加载与片段/页面对象解析 | `Flow`、`Step`、`load_flow`、`validate_flow`、`load_page_module` |
| `core/locator.py` | 定位描述、多策略兜底、frame/within、歧义与选择器校验 | `Target`、`FrameSpec`、`Resolved`、`resolve`、`count_matches`、`wait_absent`、`ARIA_ROLES` |
| `core/template.py` | `{{变量}}` 插值 | `TemplateContext` |
| `core/config.py` | env 配置加载、`${VAR}` 解析、敏感值登记 | `EnvConfig`、`BrowserConfig`、`load_env_config` |
| `core/redact.py` | 敏感值脱敏、文件名清洗 | `Redactor`、`slugify` |
| `core/errors.py` | 异常体系 | `SopError` 及其子类 |
| `core/console.py` | 终端输出与颜色 | `Console` |
| `core/result.py` | 运行结果数据结构 | `StepResult`、`FlowResult` |
| `core/evidence.py` | 截图、失败现场、运行目录 | `Evidence`、`Shot`、`FailureEvidence`、`make_run_dir` |
| `core/report.py` | HTML 报告渲染（base64 内嵌图片） | `write_report` |
| `core/recorder.py` | 录制器：事件 → 定位挑选 → YAML | `Recorder`、`RecordOptions`、`Descriptor`、`StepBuilder`、`ValuePolicy`、`PageObjectIndex` |
| `core/steps/__init__.py` | 动作包导出 | `STEP_COMMON_FIELDS`、`StepContext`、`actions`、`get`、`run` |
| `core/steps/base.py` | 步骤上下文与公共字段 | `StepContext`、`STEP_COMMON_FIELDS` |
| `core/steps/registry.py` | 动作自动发现与注册 | `actions`、`get`、`run` |
| `core/steps/_util.py` | 动作共用工具（下划线开头，不注册） | `resolve_or_timeout`、`playwright_call`、`absolute_url`、`short` |
| `core/steps/<action>.py` | 各动作实现 | `ACTION`、`LABEL`、`RETRY_SAFE`、`Params`、`run` |

## 2. 模块依赖图

```mermaid
flowchart TD
    CLI[cli.py] --> CFG[core/config.py]
    CLI --> ENG[core/engine.py]
    CLI --> MOD[core/models.py]
    CLI --> REC[core/recorder.py]
    CLI --> REP[core/report.py]
    CLI --> EVI[core/evidence.py]
    CLI --> ERR[core/errors.py]
    CLI --> CON[core/console.py]
    CLI --> RDT[core/redact.py]

    ENG --> CFG
    ENG --> MOD
    ENG --> LOC[core/locator.py]
    ENG --> TPL[core/template.py]
    ENG --> EVI
    ENG --> RES[core/result.py]
    ENG --> RDT
    ENG --> ERR
    ENG --> CON
    ENG --> STEPS[core/steps/*]

    MOD --> LOC
    MOD --> STEPS
    MOD --> ERR

    LOC --> ERR

    STEPS --> LOC
    STEPS --> EVI
    STEPS --> TPL
    STEPS --> RDT
    STEPS --> ERR

    REC --> CFG
    REC --> MOD
    REC --> LOC
    REC --> RDT
    REC --> CON
    REC --> ERR

    REP --> RES
    REP --> EVI
    REP --> CON

    RES --> EVI
    EVI --> RDT
    CFG --> RDT
    CFG --> ERR
    TPL --> ERR
```

## 3. 依赖方向说明

- **单向分层**：CLI → 执行内核 / DSL / 录制器 → 动作层 → 定位。底层（`errors`、`redact`、
  `console`）不反向依赖上层。
- `core/steps/*` 只依赖 `locator`、`base`、`_util`、`errors`，不依赖 `engine`，因此动作
  模块可以被独立测试。
- `core/recorder.py` 复用 `models.load_flow` / `validate_flow` / `load_page_module`，
  保证「录制出的 YAML 能被同一套加载器读回」，不引入第二套 schema 或执行内核。
- `core/report.py` 只消费 `result` 数据结构，不感知执行细节，方便后续改成从
  `result.json` 渲染（架构评审 P1-2 的建议方向）。

## 4. 外部依赖

| 依赖 | 版本 | 用途 |
| --- | --- | --- |
| `playwright` | `>=1.40` | 浏览器驱动、Page/Locator、expect、trace |
| `pydantic` | `>=2.7` | 流程/配置/定位/动作参数校验 |
| `PyYAML` | `>=6.0` | 流程与 env 配置解析、录制器写 YAML |
| `Jinja2` | `>=3.1` | HTML 报告模板渲染 |
| `Pillow` | `>=10.0` | 测试中生成截图，图片处理 |
| `pytest` | `>=8.0`（dev） | 测试 |

构建：`setuptools>=68`，`py-modules = ["cli"]`，`packages.find include = ["core*"]`，
入口 `sop = "cli:main"`。

## 5. 异常体系

`core/errors.py` 定义统一基类 `SopError(message, detail)`，子类按语义区分：

| 异常 | 含义 | 是否可重试 |
| --- | --- | --- |
| `ConfigError` | env 配置加载 / 环境变量缺失 | — （CLI 捕获，退出码 2） |
| `FlowError` | 流程文件格式错误 | — （CLI 捕获，退出码 2） |
| `TemplateError` | 模板变量无法解析 | 否 |
| `LocatorTimeout` | 定位候选在超时内未命中 | 由动作转换为 `StepTimeout` → 可重试 |
| `LocatorInvalid` | CSS/XPath/frame 选择器语法非法 | 否（确定性） |
| `StepTimeout` | 步骤超时 | 是（且动作 `RETRY_SAFE`） |
| `StepAssertion` | 断言失败 | 否 |
| `StepAmbiguity` | 多命中且未显式 `first/index` | 否 |
| `StepFailure` | 其他确定性失败 | 否 |

动作层通过 `_util.resolve_or_timeout` / `playwright_call` 把 Playwright 错误映射成上述
语义异常，执行内核只依据异常类型判断是否重试。
