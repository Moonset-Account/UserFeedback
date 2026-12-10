# 成排折叠键盘组

纯前端实现，无构建步骤、无第三方依赖、无外部网络请求。所有输入均为本地合成数据，
核验只走 `localhost` / `file://`。

## 1. 题面到实现的映射

| 题面要素 | 实现方式 |
| --- | --- |
| 成排折叠键盘组，只有当前组可用 | 每组渲染为一个 `<section><fieldset>`；非活动组 `fieldset.disabled = true`，浏览器原生禁用组内全部控件，同时键排用 CSS 折叠，只留组标签一行 |
| 组内第二键原本禁用 | 键编号从 0 开始，编号 `1` 即第二键；样例中每组该键 `button.disabled = true`（键自身锁定） |
| 有效禁用状态须与组状态及键锁定同时吻合 | 浏览器原生语义保证：`button.matches(':disabled')` 恒等于「组非活动（fieldset 传导）**或** 键自身锁定」。页面状态表逐键实时展示这三者对照 |
| 锁定组里的单个键可以在后台被另行解锁，下一次打开看到新状态 | 后台组的单键解锁直接改该按钮的 `disabled`（此时它仍被 fieldset 传导为有效禁用）；状态保存在引擎里，切回该组（fieldset 解除禁用）后立即呈现新状态 |
| 一次 37 键整组交接 disabled 变更最多两处 | 交接只翻转旧、新两个 fieldset 的 `disabled` 属性，与组内键数无关。MutationObserver 实测计数，17 键与 37 键均为恰好 2 处 |
| 单键解锁另计一处 | 单键锁定/解锁只写该按钮自己的 `disabled`，实测恰好 1 处；同态重复操作为 0 处 |

> 折叠组的组标签放在 `<legend>` 内。按 HTML 规范，legend 后代不受 fieldset 的
> `disabled` 传导，因此折叠后仍可点击标签切回该组（测试用例 11、15 专门核验这一点）。

## 2. 目录结构

```
workspace/
├── index.html            # 浏览器入口（操作面板 + 折叠键盘 + 状态对照表 + 事件日志）
├── css/styles.css        # 全部本地样式
├── js/
│   ├── keyboard.js       # KeyboardEngine（纯状态）+ KeyboardView（渲染与变更预算）
│   └── app.js            # 页面装配、合成配置、事务级计数展示
├── tests/
│   ├── test.html         # 19 个真实浏览器用例（含题面样例全流程）
│   ├── node_test.js      # 零依赖 Node 等价核验（DOM 垫片模拟 :disabled 与 MutationObserver）
│   └── output/           # 运行产物（已 gitignore）
└── scripts/
    ├── run_tests.sh      # 本地静态服务 + headless Chrome 一键核验
    └── parse_results.py  # 测试 DOM 结果解析（标准库，-I 隔离运行）
```

## 3. 打开方式

### 方式 A：本地 HTTP 静态服务（推荐）

```bash
cd workspace
python3 -m http.server 8000 --bind 127.0.0.1
# 浏览器打开：
#   入口页  http://127.0.0.1:8000/index.html
#   测试页  http://127.0.0.1:8000/tests/test.html
```

### 方式 B：零依赖 Node 核验（无需浏览器/网络/安装）

```bash
node tests/node_test.js
```

该运行器用最小 DOM 垫片加载**同一份** `js/keyboard.js`，按 HTML 规范模拟
fieldset 的 `:disabled` 传导（legend 例外）与 MutationObserver 的属性变更计数，
执行与 `test.html` 同源的 18 条断言；iframe 入口冒烟为浏览器专属，自动跳过。

### 方式 C：直接双击 `index.html`（file://）

功能与 18 个用例完全可用；测试页第 19 个 iframe 冒烟用例会自动标记“跳过”
（file:// 下 iframe 跨源受限，属浏览器安全策略，非功能问题）。

## 4. 自动化核验

```bash
bash scripts/run_tests.sh          # 默认端口 8765，可用 PORT=xxxx 覆盖
```

脚本做的事（全程只绑定 127.0.0.1，不访问外部地址）：

1. 启动 `python3 -m http.server` 本地静态服务，结束时自动关闭；
2. 用本机 Chrome 的 `--headless=new --dump-dom` 跑 `tests/test.html`
   （`--virtual-time-budget=10000` 保证异步事务与 iframe 冒烟完成）；
3. `parse_results.py` 解析每条用例结果并给出退出码（0 全过、1 有失败、2 页面未执行）；
4. 对入口页截图留痕到 `tests/output/screenshot-index.png`。

Chrome 路径默认取 `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`，
可用环境变量 `CHROME_BIN` 覆盖。

## 5. 用例清单（19 个，均为合成输入）

1. 样例初始化：两组各 17 键、每组编号 1 初始锁定、第一组活动
2. 有效禁用语义：`matches(':disabled')` = 组非活动 或 键锁定
3. 整组交接后状态吻合（第二组 #1 锁定保持，第一组全体禁用）
4. **17 键交接实测 disabled 变更恰好 2 处**
5. **题面完整路径**：激活第二组期间后台解锁第一组 #1（1 处）→ 切回（2 处）→ #1 可用，第二组全体禁用且其 #1 原锁定仍在
6. 后台单键状态变更持久化，下次展开可见
7. **37 键 × 2 组压力**：交接仍恰好 2 处，74 个键状态逐一吻合
8. 切换到当前组是无操作（0 处变更）
9. 同态重复锁定/解锁（0 处变更）
10. 活动组单键锁定/解锁各 1 处，有效禁用即时翻转
11. 非活动组折叠且 legend 标签不被禁用、可点击切回
12. 可用键 click 触发 `key-press`；禁用键 click 不触发任何事件
13. 后台锁定原本可用的键，展开后禁用（对称边界）
14. 多轮切换后引擎 `isKeyEnabled` 与 DOM `:disabled` 全量一致
15. fieldset 原生传导与 legend 例外的规范核验
16. 事务返回值（changed / mutations）
17. 非法输入：空组、重复 id、不存在的活动组、空键数组、越界编号等全部抛错
18. 连续 5 次来回切换：每次 2 处、累计 10 处，无额外写入
19. 入口页 iframe 冒烟（仅 HTTP 运行时执行；file:// 自动跳过）

## 6. 手动核验题面样例（约 30 秒）

1. 打开 `index.html`，默认即题面样例：第一组活动，两组的 `#1` 带 🔒 标记；
2. 点「切换到第二组」：第一组折叠为一行，第二组展开；右上角计数显示
   “本次操作 disabled 变更：2 处”；第二组 `#1` 仍是锁定态；
3. 点「在第二组后台解锁其 #1 键」（当前在第二组，按钮作用于另一组即第一组）：
   计数显示 1 处；
4. 点「切回第一组」：计数 2 处；此时第一组 `#1` 已可正常点击（新状态生效）；
   第二组折叠，其内 `#1` 的 🔒 锁定保持不变；
5. 点「重建为 37 键 × 2 组」后重复切换，计数仍稳定为 2 处。

## 7. 边界与约束说明

- 键编号为 0 基整数，越界（负数、超界）与不存在的组 id 一律抛错，不产生静默脏状态；
- 初始渲染的属性赋值不计入任何事务，MutationObserver 在首帧渲染完成后才挂载；
- 折叠/展开通过 class 与 CSS `display` 实现，不产生 `disabled` 属性写入，不占用预算；
- 未实现、也未测试任何漏洞利用、过滤绕过、入侵或规避类内容；仅做功能与属性变更预算的性能核验。
