# 04 定位系统（core/locator.py）

流程里不写裸选择器，而是给出一个「定位描述」对象 `Target`，运行时按固定优先级尝试多条策略，
第一个唯一可见命中的策略即为本次实际定位方式，并记录到日志与报告。

## 1. `Target` 定位描述

```yaml
target:
  frame: "#editor-frame"      # 可选：进入 iframe
  within:                     # 可选：先定位父容器
    testid: row
    index: 2
  testid: row-delete          # 以下按优先级兜底
  role: button
  name: Delete
  text: Delete
  css: ".row-delete"
  xpath: "//button[@class='row-delete']"
  exact: true
  first: true                 # 或 index: 2（二选一）
```

字段说明：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `testid` | str | `get_by_test_id`，属性名由 `browser.test_id_attribute` 决定 |
| `role` | str | ARIA role，必须在 `ARIA_ROLES` 集合内 |
| `name` | str | 可访问名称，必须与 `role` 一起使用 |
| `text` | str | 可见文本 `get_by_text` |
| `css` | str | CSS 选择器 |
| `xpath` | str | XPath 选择器（内部加 `xpath=` 前缀） |
| `exact` | bool | 是否精确匹配（作用于 role/text） |
| `first` | bool | 多命中时取第一个 |
| `index` | int (>=1) | 多命中时取第 N 个（从 1 开始） |
| `frame` | `FrameSpec \| str` | 进入 iframe |
| `within` | `Target` | 父容器作用域，可嵌套 |

### 校验规则（`model_validator`）

- 至少要有 `testid / role / text / css / xpath` 之一，否则报错。
- `name` 必须与 `role` 一起使用。
- `role` 必须是合法 ARIA role，否则 `未知的 ARIA role`。
- `first` 与 `index` 不能同时设置。
- `frame` 字符串不能为空；各定位字段不能为空字符串。
- `css` / `xpath` 会经过 `_selector_problem` 基础语法检查（括号/引号闭合、结尾逗号、
  `##`、XPath 以 `[` 开头），加载期即报错。

### `describe()`

生成人类可读描述，例如 `frame(css=#editor-frame) > within(testid="row" index=2) > testid="row-delete"`，
用于日志与错误信息。

## 2. `FrameSpec`

表达 iframe 的三种写法，**恰好设置一个**：

```yaml
frame: "#editor-frame"            # 字符串 = CSS
frame: {name: editor}             # iframe name 属性
frame: {url: "*editor.html"}      # URL 通配符（fnmatch）
```

`_validate` 强制满足「css / name / url 三者选其一且非空」。

## 3. 策略优先级

`_candidates(root, target)` 按顺序生成候选：

```
testid  →  role(+name)  →  text  →  xpath  →  css
```

`testid` / `role` 是自动化或可访问性提供的稳定锚点，始终排在最前；`xpath` 只在作者
显式书写时参与，优先级高于可能由录制器按 DOM 结构生成的 CSS。不建议把 XPath 放在
testid/role 之前——手写 XPath 同样容易受层级调整影响。

`_resolve_in_root` 在超时内**循环遍历所有候选策略**，返回第一个唯一命中的。命中记录为
`Resolved(strategy, locator)`；若有 frame/within，`resolve` 会在 strategy 前追加作用域前缀，
例如 `frame(css=#editor-frame) > testid`。

## 4. 关键函数

### `resolve(page, target, timeout_ms, *, state="visible", multiple=False) -> Resolved`

- 计算 `deadline = now + timeout_ms/1000`。
- `_prepare_root` 先处理 `frame` 再处理 `within`，得到最终查找根。
- `_resolve_in_root` 轮询候选，返回 `Resolved`。
- 默认 `state="visible"`：候选计数 > 0 后再 `wait_for(state, timeout<=300ms)`。
- `multiple=True` 时允许多命中（`extract all` 用）。

### `Resolved`

```python
@dataclass
class Resolved:
    strategy: str
    locator: Locator
    @property
    def first(self) -> Locator: return self.locator.first
```

### 多命中与歧义

- `count == 0`：继续下一个策略。
- `count > 1`：
  - `index` 设置了且 `count >= index` → `nth(index-1)`；`index` 超过命中数时视为本轮未命中，继续等待。
  - `first` → `.first`。
  - `multiple=True` → 返回整个 locator。
  - 否则**先记下歧义并继续尝试后续策略**，由更精确的策略（如 xpath/css/testid）消歧。
- 只有当所有能命中的策略都有歧义、且没有正在等待可见性的候选时，才抛
  `StepAmbiguity("定位歧义: ... 命中 N 个元素（testid=3、text=5）；请用 first: true 或 index: N 明确选择")`。

歧义是确定性错误，不重试。这样一条过宽或过期的策略（例如旧 testid 命中多个隐藏弹窗元素）
不会拖垮整条兜底链，后续精确策略仍有机会命中。

## 3.1 异步渲染时序

`_resolve_in_root` 用 `time.sleep(0.1)` 作为轮询间隔（不是固定等待），在步骤超时预算内
反复检查所有策略，因此 Vue/React/jQuery 异步渲染出的元素会被自动捕获，不依赖
`networkidle`。

动作层通过 `core.steps._util.perform` 执行交互：

1. 每次尝试都重新 `resolve`，拿到最新节点；
2. 动作抛出 `Element is detached` / `execution context was destroyed` 等瞬态错误时，
   在剩余预算内重新定位并重试；
3. 确定性错误（选择器非法、strict mode violation 等）不重试。

`wait_for` 额外支持 `enabled / disabled`，用于等待按钮从 disabled 恢复为可用。

### `count_matches(page, target, timeout_ms=500) -> int`

即时统计第一个可用策略的命中数量，不做超时轮询。录制器用它挑选唯一命中的策略。

### `wait_absent(page, target, timeout_ms, *, state)`

等待元素 `hidden`（不可见或不存在）或 `detached`（从 DOM 移除）。用于 `assert hidden/detached`
与 `wait_for hidden/detached`。超时抛 `LocatorTimeout`。

### `_open_frame(page, root, spec, deadline)`

- `FrameSpec.url`：只在最外层（`root` 为 `Page`）支持，遍历 `page.frames` 用 `fnmatch`
  匹配 URL，轮询到 `deadline`。
- `FrameSpec.css`：用 css；`FrameSpec.name`：用 `iframe[name="..."]`。
- 通过 `root.frame_locator(selector)` 返回 `FrameLocator`；若 `root` 不支持 `frame_locator`
  （例如 within 之后），抛 `LocatorInvalid`。

### `_prepare_root(page, root, target, deadline)`

先 `frame` 再 `within`：`within` 用 `state="attached"` 在当前根内解析容器，再以容器 locator 为新根。

## 5. 非法选择器处理

`_SELECTOR_ERROR_MARKERS` 匹配 Playwright 的选择器语法错误消息特征（如
`while parsing css selector`、`unknown engine`、`invalid xpath`）。命中则抛
`LocatorInvalid`（确定性失败，不重试），避免被误当成「定位超时」长时间等待。

配合 `Target` 的加载期 `_selector_problem` 检查，形成「加载期早发现 + 运行期确定性失败」的双层保护。

## 6. `ARIA_ROLES`

`ARIA_ROLES` 是 Playwright 支持的 ARIA role 白名单，用于：
- `Target` 校验 `role` 拼写；
- 录制器 `choose_target` 判断 role/name 策略是否可用。

## 7. 与动作层的关系

动作层通过 `_util.resolve_or_timeout` 调用 `resolve`，把异常映射成语义异常：

```python
def resolve_or_timeout(ctx, target, *, state="visible", multiple=False) -> Resolved:
    try:
        resolved = resolve(ctx.page, target, ctx.timeout_ms, state=state, multiple=multiple)
    except LocatorTimeout as exc:
        raise StepTimeout(str(exc)) from exc      # 可重试
    except LocatorInvalid as exc:
        raise StepFailure(str(exc)) from exc      # 不重试
    ctx.log(f"定位命中: {resolved.strategy}（{target.describe()}）")
    return resolved
```

因此「定位超时」进入重试通道，「非法选择器」直接确定性失败。
