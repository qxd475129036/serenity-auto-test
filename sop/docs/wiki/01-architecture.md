# 01 整体架构

## 1. 项目定位

`sop` 是一个「配置驱动的浏览器 RPA 骨架」：把重复的浏览器操作（登录、下单、后台巡检）
抽象成可读、可手改、可进 Git 的 YAML 流程，由 Playwright 执行，并自动产出证据与报告。

设计目标（来自 README 与 `docs/architecture-review-2026-11-23.md`）：

- 流程是纯数据，可读、可手改、可版本化。
- 定位用「定位描述」多策略兜底，不写裸选择器。
- 只对超时重试，断言失败立即停；有副作用的动作默认不重试。
- 每次执行独立目录，截图带序号和步骤名。
- 报告图片内嵌 base64，单文件即可分享。
- 密码只从环境变量读取，日志和报告自动脱敏。

## 2. 分层架构

```
┌──────────────────────────────────────────────────────────────┐
│  CLI 层  cli.py                                               │
│  run / record 子命令、dry-run、批量、requires 排序、写报告      │
└───────────────┬───────────────────────────────┬──────────────┘
                │                               │
     ┌──────────▼──────────┐         ┌──────────▼───────────┐
     │  流程 DSL 层         │         │  录制器 core/recorder │
     │  core/models.py      │         │  浏览器事件 → YAML     │
     │  core/locator.py(Target)│      └──────────┬───────────┘
     │  core/template.py    │                    │
     └──────────┬───────────┘                    │
                │ Flow(已校验)                    │ 复用 load_flow
     ┌──────────▼───────────────────────────────▼───────────┐
     │  执行内核 core/engine.py  FlowRunner                   │
     │  浏览器启动 / 超时预算 / 重试 / 步骤调度 / 证据采集       │
     └──────────┬───────────────────────────────┬───────────┘
                │ registry.run(step, ctx)         │ Evidence
     ┌──────────▼───────────┐         ┌──────────▼───────────┐
     │  动作层 core/steps/*  │         │ 证据 core/evidence.py │
     │  自动注册的 action 模块 │         │ 截图/失败现场/控制台     │
     └──────────┬───────────┘         └──────────┬───────────┘
                │                                │
     ┌──────────▼───────────┐         ┌──────────▼───────────┐
     │ Playwright sync API   │         │ 报告 core/report.py   │
     │ Page / Locator        │         │ + templates/report.html│
     └──────────────────────┘         └──────────────────────┘

  横切能力：core/config.py（env 配置）、core/redact.py（脱敏）、
            core/errors.py（异常）、core/console.py（终端）、core/result.py（结果结构）
```

## 3. 端到端执行时序

```mermaid
sequenceDiagram
    participant U as 用户
    participant CLI as cli.main
    participant M as core.models
    participant R as FlowRunner
    participant Reg as steps.registry
    participant A as action 模块
    participant L as core.locator
    participant E as Evidence
    participant Rep as report

    U->>CLI: sop run flows/ --env dev
    CLI->>CLI: _collect_flows / _find_project_root
    CLI->>M: load_flow(path, project_root)
    Note over M: include_steps 合并<br/>locators 解析<br/>pages.* 常量读取<br/>Pydantic 校验
    M-->>CLI: Flow
    CLI->>CLI: _order_by_requires（批量）
    CLI->>R: FlowRunner(project_root, env, options).run(flow, run_dir)
    R->>R: sync_playwright / launch / new_context
    loop 每个 step
        R->>R: _render_params（模板插值）
        R->>Reg: get(action) → run(step, ctx)
        Reg->>A: module.run(step, ctx)
        A->>L: resolve(page, target, timeout_ms)
        L-->>A: Resolved(strategy, locator) 或抛错
        A-->>R: 成功 / 抛 StepTimeout|StepFailure|...
        alt 可重试且允许重试
            R->>A: 重试（预算内）
        end
        R->>E: 成功截图 / 失败现场
    end
    R-->>CLI: FlowResult
    CLI->>Rep: write_report(results, report.html)
    Rep-->>U: 单文件 HTML 报告
```

## 4. 关键设计决策

### 4.1 流程即数据 + 动作插件化

- `Flow` / `Step` 用 Pydantic 校验，但 `Step` 只保留公共字段（`name/timeout/retries/...`），
  其余参数交给各动作模块自己的 `Params` 模型。新增动作只需在 `core/steps/` 新建模块，
  不需要改 `models.py` 或 `engine.py`。
- `core/steps/registry.py` 通过 `pkgutil.iter_modules` 扫描包内模块，读取
  `ACTION / LABEL / Params / run` 四个名字自动注册，并检测重复动作名与缺失定义。

### 4.2 定位描述而非裸选择器

- `Target` 同时表达 `testid / role / name / text / css / xpath`，运行时按固定优先级兜底，
  命中策略写入日志和报告。
- 默认要求唯一命中：多命中时先继续尝试后续策略消歧，全部有歧义才抛 `StepAmbiguity`，
  必须显式 `first: true` 或 `index: N` 才能取多个中的某个。
- 支持 `frame`（iframe）与 `within`（容器作用域），并用 `_selector_problem` 在加载期
  提前发现明显 CSS/XPath 语法错误。

### 4.3 只对超时重试 + 动作级重试安全

- 错误分类集中在 `FlowRunner._classify`：`StepTimeout / PlaywrightTimeoutError` 可重试，
  断言、歧义、非法选择器、其他确定性失败均不重试。
- 是否真正重试由动作的 `RETRY_SAFE` 声明决定，步骤级 `retry_on_timeout` 可覆盖：
  - 可重试：`goto`、`wait_for`、`screenshot`、`extract`
  - 默认不重试：`click`、`fill`、`select`、`upload`、`download`、`run`、`assert`
- 整场 `timeout` 是硬预算，每步 `step_deadline = now + min(step_timeout, 整场剩余)`，
  重试前重新计算剩余时间。

### 4.4 证据与报告解耦

- `Evidence` 负责截图、失败现场（视口截图 + 全页截图 + `failure.html` + `console.log`）。
- `FlowResult` / `StepResult` 是纯数据结构，`core/report.py` 把它们转成模板 payload，
  用 `templates/report.html` 渲染单文件 HTML（图片 base64 内嵌）。

### 4.5 安全边界

- `${VAR}` 只从进程环境变量读取；变量名含 `PASS/SECRET/TOKEN/KEY/CREDENTIAL` 的值
  自动登记为敏感值，经 `Redactor` 在日志、报告、DOM 快照中替换为 `***`。
- `run` 动作会执行流程指定的任意 Python 文件，流程文件应视为可信的可执行代码。

## 5. 目录职责

```
sop/
├── cli.py                 # 命令行入口：参数解析、dry-run、批量、requires 排序、报告
├── core/
│   ├── __init__.py        # __version__
│   ├── engine.py          # FlowRunner：浏览器、预算、重试、截图调度
│   ├── recorder.py        # 录制器：注入脚本采集事件 → 生成流程 YAML
│   ├── models.py          # Flow/Step 模型、load_flow、include_steps、pages 解析
│   ├── locator.py         # Target/FrameSpec、多策略兜底、frame/within
│   ├── steps/             # 动作模块（自动注册）
│   ├── evidence.py        # 截图、失败现场、运行目录
│   ├── report.py          # HTML 报告渲染
│   ├── result.py          # StepResult / FlowResult
│   ├── config.py          # env 配置加载、${VAR} 解析、敏感值登记
│   ├── template.py        # {{变量}} 插值
│   ├── redact.py          # 脱敏与文件名 slugify
│   ├── console.py         # 终端彩色输出
│   └── errors.py          # 异常体系
├── flows/                 # 流程 YAML 与 _partials 片段
├── pages/                 # 页面对象（供 locators 引用 / 自定义脚本 import）
├── scripts/               # run 动作的自定义脚本
├── data/                  # 测试数据（按需）
├── configs/               # env.<name>.yaml
├── templates/report.html  # 报告模板
├── runs/                  # 每次执行的产物（git 忽略）
├── tests/                 # pytest 测试与 fixtures
└── pyproject.toml
```

## 6. 运行产物结构

单条流程：

```
runs/<时间戳>_<流程名>/
├── 01-打开登录页.png
├── 02-进入商品列表.png
├── console.log          # 控制台错误（失败或结束时）
├── failure.html         # 失败时 DOM 快照
├── trace.zip            # --trace 时生成
└── report.html
```

批量执行：报告在 `runs/<时间戳>_batch/report.html`，每个流程有独立子目录。

## 7. 已知边界

- 录制器覆盖 `click / fill / select / wait_for / extract / assert / screenshot / dialog`，
  更复杂操作需手写流程或 `run` 脚本。
- 批量执行是串行，暂不支持并行。
- `goto` 不会因 HTTP 4xx 直接失败（部分 SPA 深链接会返回 404），页面正确性用 `assert` 表达。
- 批量执行在 `cli._run` 开头一次性 `load_flow` 所有流程，任意 YAML 错误会中止整批
  （见 `docs/architecture-review-2026-11-23.md` 中 P1-4 的改进建议）。
