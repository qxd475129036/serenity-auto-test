# sop Code Wiki

配置驱动的浏览器 RPA 骨架：用 YAML 描述浏览器操作流程，Playwright 负责执行，
自动采集截图 / 失败现场，最终产出一份可转发的单文件 HTML 报告。

本 Wiki 面向需要读懂、改造或扩展本项目的工程师，覆盖整体架构、模块职责、
关键类与函数、依赖关系以及运行方式。

## 文档地图

| 文档 | 内容 |
| --- | --- |
| [01 整体架构](./01-architecture.md) | 分层架构、执行时序、关键设计决策、目录职责 |
| [02 模块与依赖](./02-module-dependency.md) | 模块清单、模块间依赖图、外部依赖 |
| [03 执行引擎](./03-engine.md) | `FlowRunner`、超时预算、重试语义、错误分类、证据接入 |
| [04 定位系统](./04-locator.md) | `Target` / `FrameSpec`、多策略兜底、歧义、frame/within |
| [05 流程 DSL](./05-flow-dsl.md) | `Flow` / `Step` 模型、`load_flow` 加载管线、模板插值 |
| [06 动作模块](./06-actions.md) | 动作注册表、`StepContext`、内置动作、扩展新动作 |
| [07 录制器](./07-recorder.md) | 事件采集、定位挑选、敏感值处理、YAML 生成 |
| [08 配置·证据·报告](./08-config-evidence-report.md) | env 配置、脱敏、截图与失败现场、HTML 报告 |
| [09 CLI 与运行](./09-cli-and-runtime.md) | 命令、参数、dry-run、批量执行、退出码、安装运行 |
| [10 测试](./10-testing.md) | 测试结构、fixture、覆盖范围、扩展方式 |

## 一句话理解项目

```
YAML 流程  ──load_flow──>  Flow(Pydantic)  ──FlowRunner──>  Playwright 执行
                                                              │
                         动作模块 core/steps/*  ←── registry ──┘
                                                              │
                    StepResult / FlowResult ──> Evidence(截图/失败现场) ──> HTML 报告
```

## 快速开始

```bash
cd sop
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e .
python -m playwright install chromium

source .env                                   # cp .env.example .env 后 source
sop run flows/01_login.yaml --env dev        # 单条流程
sop run flows/ --env dev                     # 批量执行并汇总报告
sop run flows/ --env dev --dry-run           # 只校验，不开浏览器
sop record https://www.saucedemo.com --env dev --out flows/04_recorded.yaml
```

## 核心概念速查

- **流程（Flow）**：纯数据的 YAML 文件，包含 `steps`、`locators`、超时/重试等配置。
- **定位描述（Target）**：不写裸选择器，而是给出 `testid / role / text / css / xpath`
  多个策略，运行时按优先级兜底；支持 `frame`、`within`、`first`、`index`。
- **动作（Action）**：`core/steps/` 下每个模块一个动作，通过 `ACTION / LABEL / Params / run`
  四个名字自动注册，新增动作无需改内核。
- **重试安全（RETRY_SAFE）**：只有声明为可安全重试的动作才会对超时重试，避免重复提交等副作用。
- **证据（Evidence）**：每次执行独立目录，截图带序号，失败时额外保存全页截图 / DOM / 控制台日志。
- **报告（Report）**：Jinja2 渲染单文件 HTML，图片 base64 内嵌，可直接转发。

## 重要事实基线

- Python 要求：`>=3.11`
- 入口命令：`sop`（`pyproject.toml` 中 `sop = "cli:main"`）
- 版本：`0.1.0`（`core/__init__.py`）
- 运行依赖：`playwright>=1.40`、`pydantic>=2.7`、`PyYAML>=6.0`、`Jinja2>=3.1`、`Pillow>=10.0`
- 测试依赖：`pytest>=8.0`
