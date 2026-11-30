# 09 CLI 与运行方式（cli.py）

`cli.py` 是唯一入口（`sop = "cli:main"`），提供 `run / report / locate / clean / record` 子命令。

## 1. 命令结构

```bash
sop run <target> [--env NAME] [--headed] [--shots every|key|fail]
                 [--embed thumbnail|full|none] [--no-dom]
                 [--data csv|json|yaml] [--workers N]
                 [--dry-run] [--trace] [--browser chromium|firefox|webkit]
                 [--timeout SECONDS] [--stop-on-failure]

sop report [<run_dir>] [--latest] [--embed thumbnail|full|none]
sop locate <url> [--env NAME] [--browser B] [--storage-state FILE] [--headless]
sop clean [--keep N]
sop record <url> [--env NAME] [--out PATH] [--name NAME]
                 [--include-steps PATH ...] [--page-object MODULE ...]
                 [--browser B] [--storage-state FILE]
```

`build_parser()` 构造 argparse 解析器；`main(argv)` 分发并处理异常与退出码。

## 2. `run` 子命令

### 2.1 路径与项目根

- `_collect_flows(target)`：
  - 目录 → 收集其中 `*.yaml/yml`（按文件名排序），返回 `(files, batch=True)`；
  - 文件 → `([file], batch=False)`；
  - 不存在 → `FlowError`。
- `_find_project_root(target)`：从目标向上查找含 `configs/`、`flows/` 或 `templates/`
  的目录作为项目根，找不到则用 `cwd`。

### 2.2 `EnvLoader`

- 按 `configs/env.<name>.yaml` 惰性加载并缓存。
- 文件不存在时只告警一次，返回空的 `EnvConfig`（`{{env.*}}` 会解析失败）。

### 2.3 dry-run（`_dry_run`）

不启动浏览器，逐文件：

1. `load_flow`（语法 / include / locators / pages 引用 / 动作参数）。
2. 加载 env；若流程里用了 `{{env.*}}` 但配置文件缺失 → 报错。
3. `_print_step_plan` 打印步骤计划（含 `[key]` / `[optional]` 标记）。
4. `requires`、`storage_state` 提示。
5. `validate_flow` 检查脚本/上传文件等前置条件。
6. 汇总问题数，返回 `0`（通过）或 `2`（有问题）。

`_uses_env(step)` 递归检查步骤参数是否含 `{{ ... env. ... }}`。

### 2.4 正式批量 / 单条执行（`_run`）

1. **逐条加载**流程：单条 YAML 错误或配置错误会生成一条失败结果并继续，其余流程照常执行。
2. `_order_by_requires` 按 `requires` 拓扑排序（排序失败时退化为文件名顺序）：
   - 流程名重复 → `FlowError`；
   - 循环依赖 → `FlowError`；
   - 缺失依赖 → 告警但继续。
3. 创建 `runs/`；批量时 `make_run_dir(runs, "batch")`。
4. 逐个流程：
   - 取 env（`_flow_env_name`：`--env` 覆盖 > 流程 `env` > `dev`）。
   - 分配 `run_dir`（批量在 batch 子目录内用 `slugify(flow.name)`）。
   - `FlowRunner(...).run(flow, run_dir)`，串行时通过 `_SessionPool` 复用 browser。
   - `--stop-on-failure` 时遇失败即 `break`。
5. `--data` 时每行数据跑一遍流程，用 `{{data.列名}}` 引用；结果名带 `[#i/N]`。
6. `--workers N` 时把 `readonly: true` 且无 `requires` / `save_storage_state` 的流程
   交给进程池并行，其余流程仍在主进程串行。
7. 每个流程运行目录写 `result.json`（引擎每步结束后落盘）。
8. `write_report(results, report_dir / "report.html", ..., embed=...)`，并刷新 `runs/index.html`。
9. 打印每个流程结论（`_conclusion`）与批量汇总，输出报告路径。
10. 返回 `0`（全部通过）或 `1`（存在失败）。

### 2.6 `report` / `locate` / `clean`

- `report`：从 `result.json` 重新渲染报告，支持 `--latest` 与 `--embed`；
  删除 `report.html` 后可等价重建。
- `locate`：注入录制器同一套元素描述脚本，点选元素后输出可粘贴进 YAML 的 `Target`。
- `clean`：删除 `runs/` 下除最近 `--keep N` 个之外的历史运行目录，并刷新索引。

### 2.5 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | 成功 / dry-run 通过 |
| `1` | 存在失败流程（或录制结果校验失败） |
| `2` | 配置错误 / 流程错误 / 其它 `SopError` |
| `130` | `Ctrl+C` 中断 |

## 3. `record` 子命令

`_record(args, console)`：

1. `_find_project_root(cwd)` 定位项目根。
2. `EnvLoader` 取 env。
3. 输出路径默认 `default_output(project_root)` = `flows/recorded_<时间戳>.yaml`。
4. 构造 `RecordOptions` 与 `Recorder`，调用 `recorder.run(options)`。
5. 打印录制成败；依据 `recorder.validation_ok` 返回 `0` / `1`。

录制器细节见 [07 录制器](./07-recorder.md)。

## 4. 安装

```bash
cd sop
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e .
python -m playwright install chromium
```

安装后命令为 `sop`（未激活虚拟环境时用 `.venv/bin/sop`）。

## 5. 配置与密码

```bash
# 临时设
export SAUCEDEMO_PASSWORD=secret_sauce

# 持久化（推荐）
cp .env.example .env && source .env
```

`${SAUCEDEMO_PASSWORD}` 在加载 `configs/env.dev.yaml` 时从进程环境读取；
变量名含 `PASS/SECRET/TOKEN/KEY/CREDENTIAL` 的值自动登记为敏感值并脱敏。

## 6. 常用命令

```bash
# 单条流程
sop run flows/01_login.yaml --env dev

# 批量执行并汇总
sop run flows/ --env dev

# 有头 + 每步截图 + trace
sop run flows/01_login.yaml --env dev --headed --shots every --trace

# 只校验
sop run flows/ --env dev --dry-run

# 录制
sop record https://www.saucedemo.com --env dev \
  --out flows/04_recorded.yaml --name 录制登录

# 复用登录片段与页面对象录制
sop record https://www.saucedemo.com/inventory.html --env dev \
  --include-steps flows/_partials/saucedemo_login.yaml \
  --page-object saucedemo --out flows/04_recorded.yaml
```

## 7. 示例流程

`flows/` 下三个示例按文件名顺序执行：

| 流程 | 内容 |
| --- | --- |
| `01_login.yaml` | 登录 → 商品列表 → 断言 → 排序 → 截图 → 提取 → 自定义脚本校验，并保存登录态 |
| `02_add_to_cart.yaml` | 独立登录 → 加入购物车 → 断言角标 → 截图 |
| `03_reuse_login.yaml` | 读取 `01` 保存的 `storage_state`，不登录直接进商品页 |

单独运行 `03` 前需先跑过 `01`（批量执行时由 `requires` 自动排序满足）。

## 8. 运行产物与日志

- 终端逐步输出：`[i/n] action 名称 → ok/warn/fail`，最后汇总结论与报告路径。
- `runs/<时间戳>_<流程名>/` 保存截图、失败现场、trace、report。
- 批量报告：`runs/<时间戳>_batch/report.html`。
