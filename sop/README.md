# sop — 配置驱动的浏览器 RPA 骨架

用 YAML 描述浏览器操作流程，Playwright 负责执行，自动采集截图 / 失败现场，
最后生成一份可转发的单文件 HTML 报告。适合做登录、下单、后台巡检这类重复操作。

- 流程是纯数据，可读、可手改、可进 Git
- 定位用「定位描述」多策略兜底，不写裸选择器
- 只对超时重试；断言失败立即停
- 每次执行独立目录，截图带序号和步骤名
- 报告图片内嵌 base64，单文件即可分享
- 密码只从环境变量读取，日志和报告自动脱敏

## 目录结构

```
sop/
├── cli.py                 # 命令行入口（sop run ...）
├── core/
│   ├── engine.py          # 执行内核：浏览器、预算、重试、截图
│   ├── recorder.py        # 录制器：浏览器事件 → 流程 YAML
│   ├── models.py          # Pydantic 流程/步骤校验
│   ├── locator.py         # 定位描述与多策略兜底
│   ├── evidence.py        # 截图、失败现场
│   ├── report.py          # HTML 报告渲染
│   ├── config.py          # env 配置与 ${环境变量}
│   ├── template.py        # {{变量}} 插值
│   └── steps/             # 每个动作一个模块，自动注册
├── flows/                 # 流程 YAML
├── pages/                 # 页面对象（可选，供自定义脚本复用）
├── scripts/               # run 动作的自定义脚本
├── data/                  # 测试数据（按需使用）
├── configs/               # env.<name>.yaml
├── .env.example           # 本地环境变量模板（复制为 .env 后 source）
├── .gitignore             # 已忽略 .env，敏感值不会 commit
├── templates/report.html  # 报告模板
├── runs/                  # 每次执行的产物
└── pyproject.toml
```

## 安装

需要 Python 3.11+。

```bash
cd sop
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e .
python -m playwright install chromium
```

安装后命令行入口为 `sop`（未激活虚拟环境时用 `.venv/bin/sop`）。

## 配置密码与环境

`configs/env.dev.yaml`：

```yaml
name: dev
base_url: https://www.saucedemo.com

vars:
  username: standard_user
  password: ${SAUCEDEMO_PASSWORD}

browser:
  viewport: [1440, 900]
  locale: en-US
  test_id_attribute: data-test   # SauceDemo 使用 data-test
```

`${SAUCEDEMO_PASSWORD}` 采用**惰性解析**：只有流程真正访问 `{{env.password}}`
时才读取进程环境变量。因此只跑 `03_reuse_login` 这类不需要密码的流程时，
即使没设置密码也可以正常执行。支持默认值语法 `${VAR:-默认值}`。

变量名含 `PASS / SECRET / TOKEN / KEY / CREDENTIAL` 的值会自动登记为敏感值；
命名不规范时可在配置里显式声明：

```yaml
secrets: [session, cookie]
vars:
  session: ${SESSION_ID}
```

敏感值会在终端日志、报告、DOM 快照中统一替换成 `***`。

设置密码（两种方式）：

```bash
# 方式一：临时设（当前 shell 会话有效）
export SAUCEDEMO_PASSWORD=secret_sauce

# 方式二：持久化（推荐，复制 .env.example → .env 后 source）
cp .env.example .env
# 编辑 .env 填入真实密码，然后每次运行前：
source .env
```

`.env` 已被 `.gitignore` 忽略，不会意外 commit。

## 整体工作流

```
配置 env YAML  →  录制 / 手写流程 YAML  →  sop run 执行  →  HTML 报告
```

1. **录**：`sop record` 在浏览器里点一遍，自动生成 `flows/*.yaml`
2. **改**：定位不准时手工调 YAML 的 `locators:`，或用 `sop locate` 点选元素
3. **跑**：`sop run` 单条 / 批量 / 并行执行，自动截图、重试、采集失败现场
4. **看**：运行目录下有 `report.html`，或用 `sop report` 重建

执行前确保敏感值已在环境中（详见下一节"配置密码与环境"）：

```bash
cp .env.example .env           # 复制模板填入真实密码
source .env                    # 当前 shell 加载
```

---

## 执行流程：`sop run`

### 基本命令

```bash
# 单条
sop run flows/01_login.yaml --env dev

# 批量 flows/ 下所有 YAML，汇总成一份报告
sop run flows/ --env dev

# 有头 + 每步截图 + trace
sop run flows/01_login.yaml --env dev --headed --shots every --trace

# 只校验（语法 / 定位 / 脚本文件），不开浏览器
sop run flows/ --env dev --dry-run
```

终端输出与产物：

```
✔ 01_login 12 步全过 用时 2.4s
报告: /.../runs/20261123-114904_01_login/report.html
```

批量执行时单条 YAML 写错不会中止整批——坏流程在报告里显示为失败并给出错误信息，其余继续执行。

### 执行管线

```
load_flow(YAML)  →  校验模板 / 定位 / 脚本文件  →  打开 browser + context
  → 逐条 step：模板插值 → when 判定 → 执行动作 → 自动截图 → 失败采集
  → 汇总 result.json  →  渲染 report.html
```

关键行为：

| 行为 | 说明 |
| --- | --- |
| 预算与重试 | 整场 `timeout` 为硬预算，每次重试前重算剩余时间；只对超时类错误重试，且仅限声明可重试的动作（`goto`/`wait_for`/`screenshot`/`extract` 默认可重试，其余默认不重试，避免重复提交/上传等副作用；可在步骤显式写 `retry_on_timeout: true` 覆盖） |
| 定位兜底 | 同一 target 里的策略按 `testid → role/name → within → text → xpath → css` 依次尝试；某个策略命中多个元素时继续尝试后续策略，命中策略记录在报告里 |
| 失败现场 | 当前视口 + 全页截图、`failure-NN-*.html`（DOM）、`console-NN-*.log`，全页超 1920×6000 自动等比缩小 |
| 批量容错 | 逐条加载 / 执行，任一流程 YAML 坏或中途报错，其它继续执行并出一份总报告 |
| 多标签 | `new_tab` 接管后后续步骤跟随新页面；`switch_tab` / `close_tab` 切换，只剩一个标签时 `close_tab` 保护 |

### 定位机制

同一个 `target` 里可以同时写多个策略，运行时按固定优先级依次尝试，命中哪个会记录在报告的执行日志里。每个策略都可以叠加 `frame` / `within` 作用域：

```
frame  →  within  →  testid  →  role + name  →  text  →  xpath  →  css
```

```yaml
target:
  testid: login-button       # 1. get_by_test_id
  role: button               # 2. get_by_role + 可访问名称
  name: Login
  text: Login                # 3. 可见文本
  xpath: "//input[@id='login-button']"   # 4. 显式 XPath
  css: "#login-button"       # 5. CSS（兜底）
```

`testid` / `role` 是自动化或可访问性提供的稳定锚点，始终排在最前；`xpath` 只会在
作者显式书写时参与，优先级高于可能由录制器按 DOM 结构生成的 CSS。**不建议把 XPath
放在 testid/role 之前**：手写 XPath 同样容易受层级调整影响，而 testid/role 更稳定。
当一条 XPath 与 CSS 同时存在于 target 时，先试 XPath，失败再安全回退到 CSS。

- `testid` 对应的 HTML 属性默认是 `data-testid`，可在 env 配置里用 `browser.test_id_attribute` 改成 `data-test` 等。
- 默认要求定位唯一命中，不会静默点第一个。多个元素匹配时**不会立刻终止**：会继续尝试后续策略，
  由更精确的 `xpath` / `css` / `testid` 消歧；只有所有能命中的策略都有歧义时才报"定位歧义"。
  确实需要取第一个 / 第 N 个时显式声明：

```yaml
target:
  text: Delete
  first: true        # 或 index: 2（从 1 开始）
```

- `extract` 的 `all: true` 是明确的多元素读取，不受歧义检查影响。
- `first` / `index` 只作用于最终命中策略内部的多个元素；如果同一目标写了多个兜底策略，仍然按 testid → role → text → xpath → css 的顺序选第一个唯一命中的策略。`index` 超过实际命中数时会继续等待，不会把唯一元素当成第 N 个。

**iframe 与容器作用域**：后台页面常用 iframe 或表格行，这时可以先把查找范围切到 frame / 容器内：

```yaml
target:
  frame: "#editor-frame"   # 或 {name: editor} / {url: "*editor.html"}
  within:                  # 先在当前作用域找到这一行，再找行内按钮
    testid: row
    index: 2
  testid: row-delete
```

- `frame` 支持三种写法：CSS 字符串、`{name: editor}`、`{url: "*editor.html"}`（URL 通配符）。
- `within` 是父级定位描述，可以继续嵌套，同样受歧义检查约束（父容器多命中时要写 `first` / `index`）。
- 报告里的"定位命中"会显示完整作用域，例如 `frame(css=#editor-frame) > testid`。
- CSS/XPath 的括号、引号、`##` 等明显语法错误会在加载和 `--dry-run` 阶段直接报错；运行期才发现的非法选择器按确定性失败处理，不会重试。

录制器会把多种策略一并写入 target，并主动加 `within` 缩小范围（详见"录制流程 → 录制器如何生成定位"）。

### 异步渲染与 SPA 时序（Vue / React / jQuery）

定位失败经常不是选择器写错，而是页面还没到业务就绪状态。sop 不依赖固定 `sleep`，
也不等待全局 `networkidle`，而是用可观察的业务信号和元素状态来同步：

```yaml
steps:
  - action: goto
    url: "{{env.base_url}}/orders"
    wait_until: domcontentloaded     # SPA 建议只等 DOM，别等所有资源
  - action: wait_for
    target: {testid: skeleton}       # 1. 骨架屏消失
    state: hidden
  - action: wait_for
    target: {testid: order-table}    # 2. 关键区域可见
    state: visible
  - action: wait_for
    target: {role: button, name: 提交}  # 3. 按钮从 disabled 恢复可用
    state: enabled
  - action: click
    target: {role: button, name: 提交}
```

- `wait_for` 支持 `visible / hidden / attached / detached / enabled / disabled`，
  分别对应「关键元素可见」「骨架屏消失」「已挂载」「已卸载」「按钮可用/禁用」。
- 每次定位都要求唯一命中；某个策略命中多个元素时会继续尝试更精确的后备策略，
  只有所有策略都有歧义才报错，避免点错元素。
- 元素在点击/输入前被框架重渲染 `detached` 时，动作会重新定位并在步骤超时预算内重试，
  日志会记录 `遇到元素重渲染，重新定位后重试`；确定性错误（如选择器非法）不会重试。
- `fill` 写入后会**失焦触发浏览器原生 `change` 事件**：Playwright 的 `fill` 只派发
  `input`，而日期选择器等控件依赖 `change` 把显示文本解析成内部值，不触发就会出现
  「框里有值、提交为空」。随后回读确认值没有被清空（例如组合控件加载完成时清空输入框），
  被清空则在步骤超时预算内重新填入；若 `change` 把值规范化（如 `2026-12-08` →
  `2026/12/08`）则视为成功。
  其中 **jquery-simple-combobox（`.scombobox`）** 走专属路径：先等下拉选项加载完成，
  再优先用插件 `val()`（按显示文本反查 option value）写入，并校验真正提交的隐藏值
  `.scombobox-value`；文本与选项不匹配时会快速失败并提示原因，而不是默默提交空值。
- 所有等待都受步骤 `timeout` 约束，页面一直不就绪时会给出定位失败/超时，而不是无限挂起。

### 命令行参数（完整）

| 参数 | 说明 |
| --- | --- |
| `target` | 流程 YAML 或目录；目录即批量模式 |
| `--env <name>` | 对应 `configs/env.<name>.yaml`，默认 `dev` |
| `--headed` | 显示浏览器窗口，默认无头 |
| `--shots every\|key\|fail` | 截图策略，默认 `key` |
| `--dry-run` | 只校验，不开浏览器 |
| `--trace` | 记录 Playwright trace 到运行目录 |
| `--browser chromium\|firefox\|webkit` | 覆盖流程里的浏览器 |
| `--timeout <秒>` | 覆盖整场超时预算 |
| `--stop-on-failure` | 批量时遇到第一个失败流程即停止 |
| `--embed thumbnail\|full\|none` | 报告图片模式：缩略图（默认）/ 原图 / 只留链接 |
| `--no-dom` | 失败时不保存 DOM 快照（减小报告体积与 PII 暴露） |
| `--lang zh-CN\|ja` | 报告语言：中文（默认）/ 日语 |
| `--data <csv/json/yaml>` | 数据驱动：每行跑一遍流程，用 `{{data.列名}}` 引用 |
| `--workers <N>` | 并行进程数（仅批量且流程标记 `readonly: true` 时生效） |
| `--storage-state <文件>` | 启动时加载已有登录态 |
| `--from-step <N>` | 从第 N 步开始执行，前序步骤标记为 skipped |

### 其它子命令

```bash
# 从 result.json 重建报告（模板改动不用重跑浏览器）
sop report runs/20261123-114904_01_login
sop report --latest

# 点选元素，输出可粘贴进 YAML 的 Target
sop locate https://www.saucedemo.com --env dev

# 清理旧运行目录，只保留最近 N 个
sop clean --keep 10
```

---

## 录制流程：`sop record`

### 基本命令

```bash
# 从头录制一个完整流程
sop record https://www.saucedemo.com --env dev \
  --out flows/04_recorded.yaml --name 录制登录

# 只录登录之后的操作（复用已有片段）
sop record https://www.saucedemo.com/inventory.html --env dev \
  --include-steps flows/_partials/saucedemo_login.yaml \
  --page-object saucedemo \
  --out flows/04_recorded.yaml

# 本地服务
sop record http://localhost:8080 --env local --out flows/05_recorded.yaml
```

录制结束后自动执行一次 load + validate（等同 dry-run），并打印可直接运行的 `sop run <文件> --env <环境>`。

### 录制操作

打开有头浏览器后正常点击 / 输入 / 选择，页面右下角浮层提供：

| 按钮 / 快捷键 | 作用 |
| --- | --- |
| `截图 (Alt+S)` | 当前位置插入一条 `screenshot` |
| `等待出现 (Alt+W)` | 一次性模式，下一次点击生成 `wait_for` |
| `断言文本 (Alt+A)` | 一次性模式，下一次点击生成 `assert`；输入框会生成 value 断言 |
| `提取变量 (Alt+X)` | 进入模式后点击元素存成变量；disabled / 不可点击的控件把鼠标移上去再按一次 Alt+X（悬停高亮）；变量会出现在按钮上方的列表（最多完整显示 10 条，超出可滚动），点击可填入当前输入框，点 `×` 可删除单个变量 |
| `结束录制 (Alt+E)` | 保存 YAML 并关闭浏览器 |

额外规则：

- 点击后按钮进入 disabled 再恢复的异步操作，录制器会自动补一条 `assert state: enabled`
- 相同定位会收敛到顶部 `locators:`，后续手工修改只需改一处
- iframe 内的元素自动带 `frame`（优先用 iframe 的 `name`，没有 name 时用 URL）
- 点开的**新标签页**同样有右下角浮层；录制器会自动补 `new_tab`（触发点击被原地改写）或 `switch_tab {index}`，录出的流程可直接回放

### 录制原生对话框

遇到 `alert / confirm / prompt` 时，录制器会在终端询问「确定 / 取消」，prompt 还可填写确定时的输入值。触发弹窗的点击不会被记成 `click`，而是原地改写成一条 `dialog` 步骤：

```yaml
- action: dialog
  name: 处理 Confirm 的对话框
  target: {testid: confirm}
  decision: dismiss          # accept / dismiss
```

prompt 选择确定时会额外写入 `prompt_text`。回放时严格按 `decision` 执行 accept 或 dismiss，prompt 按 `prompt_text` 填写。

### 录制器如何生成定位

录制器不再只挑一条策略，而是把同一个元素的多种策略**一起写进 target**：

```
testid + role/name + text + xpath + css
```

执行时按 `testid → role/name → text → xpath → css` 依次尝试，前一条未命中或歧义时再试下一条。
例如录制的登录按钮会产出：

```yaml
login-button:
  testid: login-button
  role: button
  name: Login
  text: Login
  xpath: "//*[@id='login-button']"
  css: "#login-button"
  exact: true
```

生成规则：

- `testid`：元素带有配置的 test-id 属性（默认 `data-testid`，本项目为 `data-test`）
- `role + name`：role 合法且可访问名称不是动态文本；`exact: true`
- `text`：可见文本 ≤200 字符且不是动态文本；`exact: true`
- `xpath`：优先唯一 id → 唯一稳定 `data-*` → 最近唯一祖先锚点下的相对路径 → 绝对路径
- `css`：唯一 id → 唯一稳定 `data-*`（如 `data-generate`）→ 标签链 + `nth-of-type`
- 语义策略全局有歧义、且没有唯一 testid 时，向上找最近 3 层内带 id / testid / 稳定 `data-*` 的容器作为 `within`
- 高熵长串（密文、token、base64/hex）和非法 role 不会写入 target
- 旧版单策略 target 和手写 target 完全兼容，执行逻辑不变

录制器产出的 target 字段已经是多策略结构，后续手工删掉某条失效策略即可，不需要重新录制。
- locator 名用「容器-语义」（如 `encrypt-result-box-button-复制`），不用截断的 CSS 路径

### 敏感输入如何处理

- password 类型或字段名含 `pass / secret / token / key / credential` 的输入才会模板化
- 录制值正好等于某个 env 变量时，使用该变量（如 `{{env.password}}`）
- 否则写字段级占位符（如 `decrypt-password` → `{{env.decrypt_password}}`）并提示补齐配置，不会回退成通用 `password`
- 非敏感字段保持字面量，避免把明文 / 用户名意外绑定到密码

### 暂时录不到的操作

- hover、拖拽、双击、右键、文件上传 / 下载
- 用 Enter 提交表单（页面会提示改为点击提交按钮）
- 多标签页
- 剪贴板内容读取 / 校验
- 循环和数据驱动；复杂的嵌套容器可以录制后手工调整 `within`
- 任意异步结果的自动等待（目前自动覆盖：按钮 disabled → 恢复、`fill` 值被异步重置、jquery-simple-combobox 选项加载；其余请用 `Alt+W` 标记）

### 生成结果示例

```yaml
version: 1
name: recorded
description: 由 sop record 录制
env: dev
locators:
  username: {testid: username}
  password: {testid: password}
  login-button: {testid: login-button}
  Hello-World: {text: Hello World, exact: true}
steps:
- action: goto
  name: 打开页面
  url: "{{env.base_url}}"
- action: fill
  name: 输入 username
  target: username
  value: standard_user
- action: fill
  name: 输入密码
  target: password
  value: "{{env.password}}"
- action: click
  name: 点击 login-button
  target: login-button
- action: assert
  name: 断言文本 Hello World
  target: Hello-World
  text: Hello World
- action: screenshot
  name: 截图 1
```

## 写一条流程

```yaml
version: 1
name: 下单演示
description: 登录后把背包加入购物车
timeout: 90                 # 整场预算（秒）
default_step_timeout: 12    # 单步默认超时
retries: 1                  # 超时类错误重试次数（总尝试 2 次）
save_storage_state: .auth/demo.json   # 可选：结束后保存登录态

steps:
  - action: goto
    name: 打开登录页
    url: "{{env.base_url}}"

  - action: fill
    name: 输入用户名
    target:                 # 定位描述，按优先级兜底
      testid: username
      css: "#user-name"
    value: "{{env.username}}"

  - action: fill
    name: 输入密码
    target:
      testid: password
    value: "{{env.password}}"

  - action: click
    name: 点击登录
    target:
      testid: login-button
      role: button
      name: Login

  - action: wait_for
    name: 进入商品列表
    target:
      testid: inventory-container
    key: true               # shots=key 时这一步截图

  - action: assert
    name: URL 已跳转
    url_contains: /inventory.html

  - action: screenshot
    name: 商品列表

  - action: extract
    name: 提取商品名称
    target:
      testid: inventory-item
    all: true
    attr: inner_text
    as: products

  - action: run
    name: 校验商品数量
    file: scripts/check_products.py
    args:
      expected: 6
```

### 复用页面对象与步骤片段

流程文件支持把公共定位和公共步骤抽出来，避免每条流程复制登录逻辑：

```yaml
# flows/01_login.yaml
version: 1
name: 01_login
include_steps:
  - _partials/saucedemo_login.yaml   # 共享的登录步骤
requires:                            # 可选：声明依赖，批量执行时自动排序
  - 00_prepare
locators:
  inventory.container: pages.saucedemo.INVENTORY_CONTAINER
steps:
  - action: assert
    target: inventory.container      # 字符串简写等价于 {ref: inventory.container}
    state: visible
```

```yaml
# flows/_partials/saucedemo_login.yaml
locators:
  login.username: pages.saucedemo.LOGIN_USERNAME
  login.submit: pages.saucedemo.LOGIN_BUTTON
steps:
  - action: fill
    target: login.username
    value: "{{env.username}}"
  - action: click
    target: login.submit
```

- `locators` 可以写内联定位描述，也可以写 `pages.<module>.<CONST>`，从 `pages/` 下的 Python 页面对象读取字典。
- `target: login.username` 或 `target: {ref: login.username}` 都会在加载时解析成真正的定位描述。
- `include_steps` 支持相对当前流程文件的路径，片段里也可以继续 `include_steps`（会检测循环引用）。
- `requires` 用于声明流程依赖；批量执行会自动排序，单独执行时只给出提示。

### 步骤公共字段

| 字段 | 说明 |
| --- | --- |
| `name` | 步骤名，也是截图文件名的一部分 |
| `timeout` | 本步超时（秒），默认取 `default_step_timeout` |
| `retries` | 本步超时重试次数，覆盖流程级 `retries` |
| `retry_on_timeout` | 是否允许超时重试；不写则跟随动作的安全声明 |
| `optional` | 失败不中断流程，报告里标记为警告 |
| `key` | 标记关键步骤，`--shots key` 时截图 |
| `when` | 条件执行；不满足时标记为 skipped，不算失败 |
| `foreach` / `foreach_as` | 对列表变量逐项执行本步（默认变量名 `item`） |

`when` 示例：

```yaml
- action: click
  name: 出现优惠弹窗就关闭
  target: {testid: promo-close}
  optional: true
  when:
    visible: {testid: promo-dialog}     # 也支持 hidden / url_contains
```

```yaml
- action: assert
  text: 已登录
  when: {var: login_ok, truthy: true}   # 变量条件：equals/not_equals/contains/exists
```

数据驱动：

```bash
sop run flows/checkout.yaml --data data/users.csv
```

```yaml
- action: fill
  target: {testid: username}
  value: "{{data.username}}"
```

每行数据独立产出步骤结果与运行目录；批量报告中用 `流程名 [#1/N]` 区分。

## 动作一览

| action | 主要参数 | 说明 |
| --- | --- | --- |
| `goto` | `url`、`wait_until`、`expect_status`、`fail_on_http_error` | 打开页面；可断言 HTTP 状态，4xx/5xx 默认黄色警告 |
| `click` | `target`、`button`、`click_count` | 点击前会显式等待元素可见 |
| `fill` | `target`、`value`、`clear` | 默认覆盖输入，`clear: false` 为追加输入 |
| `select` | `target`、`value` 或 `label` | 下拉框选择 |
| `press` | `value`、`target`（可选） | 按键；有 target 时元素级，否则页面级（Enter/Escape/Control+A 等） |
| `hover` | `target` | 悬停元素，常用于展示菜单 / 提示 |
| `check` | `target`、`checked` | 勾选 checkbox / radio；`checked: false` 为取消勾选 |
| `dialog` | `target`、`decision`、`prompt_text`、`message_contains` | 触发并处理 alert / confirm / prompt；accept / dismiss，可断言消息内容 |
| `wait_for` | `target`、`state` | `visible / hidden / attached / detached / enabled / disabled` |
| `assert` | `target` / `text` / `url_contains`、`state` | 断言失败不重试 |
| `screenshot` | `name`、`full_page` | 显式截图，始终执行 |
| `extract` | `target`、`as`、`attr`、`all`、`secret` | 结果写入模板变量；`secret: true` 会脱敏日志与报告 |
| `upload` | `target`、`files` | 文件路径相对项目根目录 |
| `download` | `target`、`save_as` | 点击触发下载并保存 |
| `new_tab` | `target`、`as` | 点击打开新标签并接管；后续步骤跟随新页面，可保存 `{url, title}` 变量 |
| `switch_tab` | `index` / `url_contains` / `latest` | 切换到已有标签页；三种选法互斥，默认 `latest` |
| `close_tab` | — | 关闭当前标签并回到剩余最新标签；只剩一个时保护不关闭 |
| `run` | `file`、`function`、`args` | 自定义 Python 脚本兜底 |

## 定位描述

同一个 `target` 里可以同时写多个策略，运行时按固定优先级依次尝试，
命中哪个会记录在报告的执行日志里：

```
testid  →  role + name  →  text  →  xpath  →  css
```

```yaml
target:
  testid: login-button       # 1. get_by_test_id
  role: button               # 2. get_by_role + 可访问名称
  name: Login
  text: Login                # 3. 可见文本
  xpath: "//input[@id='login-button']"   # 4. 显式 XPath
  css: "#login-button"       # 5. CSS
```

`testid` 对应的 HTML 属性默认是 `data-testid`，可在 env 配置里用
`browser.test_id_attribute` 改成 `data-test` 等。

默认要求定位唯一命中，不会静默点第一个。如果多个元素都匹配，会继续尝试后续策略消歧；
只有所有能命中的策略都有歧义时才报“定位歧义”。确实需要取第一个/第 N 个时显式声明：

```yaml
target:
  text: Delete
  first: true        # 或 index: 2（从 1 开始）
```

`extract` 的 `all: true` 是明确的多元素读取，不受歧义检查影响。
注意：`first` / `index` 只作用于最终命中策略内部的多个元素；如果同一目标写了多个兜底策略，
仍然按 testid → role → text → xpath → css 的顺序选第一个唯一命中的策略。

### iframe 与容器作用域

后台页面常用 iframe 或表格行，这时可以先把查找范围切到 frame / 容器内：

```yaml
target:
  frame: "#editor-frame"   # 或 {name: editor} / {url: "*editor.html"}
  within:                  # 先在当前作用域找到这一行，再找行内按钮
    testid: row
    index: 2
  testid: row-delete
```

- `frame` 支持三种写法：CSS 字符串、`{name: editor}`、`{url: "*editor.html"}`（URL 通配符）。
- `within` 是父级定位描述，可以继续嵌套，同样受歧义检查约束（父容器多命中时要写 `first` / `index`）。
- 报告里的“定位命中”会显示完整作用域，例如 `frame(css=#editor-frame) > testid`。
- CSS/XPath 的括号、引号、`##` 等明显语法错误会在加载和 `--dry-run` 阶段直接报错；
  运行期才发现的非法选择器按确定性失败处理，不会重试。

## 模板变量

- `{{env.base_url}}`、`{{env.username}}`、`{{env.password}}`：来自 env 配置
- `{{products}}` 或 `{{vars.products}}`：`extract` 步骤产出的变量
- 整个值只有一个占位符时保留原始类型（列表 / 数字），否则按字符串拼接

```yaml
- action: goto
  url: "{{env.base_url}}/inventory.html"
```

## 截图、失败现场与报告

每次执行创建 `runs/<时间戳>_<流程名>/`：

```
runs/20261123-114904_01_login/
├── 01-打开登录页.png
├── 02-进入商品列表.png
├── 03-商品列表.png
├── result.json              # 结构化结果，报告可由它重建
├── console.log              # 流程级控制台错误汇总
├── failure-02-进入商品列表.html  # 失败步骤 DOM 快照（按步骤命名，不再互相覆盖）
├── console-02-进入商品列表.log
├── trace.zip                # --trace 时生成
└── report.html
```

- `--shots every`：每步成功后截图
- `--shots key`：只截 `key: true` 的步骤（`screenshot` 动作始终执行）
- `--shots fail`：只在失败时截图
- `--embed thumbnail`（默认）报告内嵌 JPEG 缩略图，体积小；`full` 内嵌原图；`none` 只留原图链接

任何失败都会额外保存：当前视口截图、全页截图、按步骤命名的 `failure-NN-*.html`、
`console-NN-*.log`，并给出可展开的完整 traceback。全页截图超过 1920×6000 会等比缩小。

报告顶部是汇总与定位策略命中分布；每个流程可折叠（失败默认展开），
支持「全部 / 失败 / 含警告」筛选。批量历史索引在 `runs/index.html`。

批量执行时，报告在 `runs/<时间戳>_batch/report.html`，每个流程各有子目录；
`runs/<时间戳>_batch/*/result.json` 可在删除报告后用 `sop report` 重建。

## 登录态复用

```yaml
# 流程 A：登录成功后保存
save_storage_state: .auth/demo.json

# 流程 B：启动时加载，跳过登录
storage_state: .auth/demo.json
```

`.auth/` 已加入 `.gitignore`。文件不存在时只会给出警告并忽略，不会中断执行。

## 自定义脚本（run）

脚本签名固定为 `run(ctx, **args)`：

```python
def run(ctx, expected=6):
    names = ctx.variables.get("products") or []
    if len(names) != expected:
        raise AssertionError(f"期望 {expected} 个商品，实际 {len(names)}")
    ctx.log(f"校验通过: {len(names)}")
```

可用对象：`ctx.page`、`ctx.variables`、`ctx.env`、`ctx.log(msg)`、
`ctx.set_var(name, value)`、`ctx.project_root`。项目根目录会自动加入
`sys.path`，因此可以 `from pages.saucedemo import ...` 复用页面对象。

## 扩展新动作

在 `core/steps/` 新建模块，提供四个名字即可被自动注册，不需要改内核：

```python
ACTION = "scroll"          # YAML 里的 action
LABEL = "滚动页面"          # 报告里的中文名
class Params(BaseModel):   # 参数校验（extra="forbid"）
    ...
def run(step, ctx):        # 执行逻辑，返回 None
    ...
```

如果需要在 `--dry-run` 时检查文件等前置条件，可选实现
`validate(step, project_root) -> list[str]`。

## 测试

```bash
.venv/bin/python -m pytest -q
```

测试使用本地 `tests/fixtures/page.html`，不依赖外网；覆盖定位优先级/歧义/frame/within、
模板插值、流程加载与片段复用、重试安全与预算、报告内嵌图片、动作注册契约，以及录制器的
定位挑选（动态文本/within/data-*）、输入合并、敏感值处理、提取变量、异步等待、YAML 生成与无头端到端录制。

## 已知边界

- 录制器覆盖 `click / fill / select / wait_for / extract / assert / screenshot / dialog`；更复杂的操作仍需手写流程或 `run` 脚本
- 批量默认串行并复用 browser；`--workers N` 只并行标记了 `readonly: true` 且无 `requires` /
  `save_storage_state` 的流程，有副作用的流程始终串行
- `goto` 默认对 4xx/5xx 只给黄色警告；需要严格校验时写 `expect_status: 200`
  或 `fail_on_http_error: true`
- 定位兜底只在超时预算内轮询，动态加载很慢的页面请调大 `default_step_timeout`
