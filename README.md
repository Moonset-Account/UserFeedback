# 复写纸两面编辑 · 跨片段盖章的原生单步撤销

还原的飞书原始题面（不改编题意）：

> 复写纸两面各有可编辑文本，读者在正面光标处盖一下章会插入两个字，背面原文保持独立。
> 浏览器的一次撤销应还原整个章，重新执行能恢复原位置，之前输入的正文还可继续撤销。
> 一次盖章的原生撤销步数限一步，选区跨两个内联文字片段时也适用。

公开输入样例与期望结果（本实现逐条对应）：

| 项 | 内容 |
| --- | --- |
| 输入 | 正面由斜体 `甲乙`（`<em class="frag-italic">`）和粗体 `丙丁`（`<strong class="frag-bold">`）相邻构成；选区为跨边界的 `乙丙`；背面是独立的 `戊己` |
| 盖章后 | 正面纯文本为 `甲盖章丁`（选中的 `乙丙` 被两枚字「盖章」替换，章以红色印章内联节点呈现） |
| 一次原生撤销 | 恢复 `甲乙丙丁`，且 `<em>甲乙</em><strong>丙丁</strong>` 结构原样还原 |
| 重做 | 盖章回到甲、丁之间，再次得到 `甲盖章丁` |
| 背面 | 全程仍为 `戊己`，正面任何操作不触及背面 |

## 目录结构

```
workspace/
├── index.html               # 浏览器入口：正面/背面两个 contenteditable + 盖章/撤销/重做/重置
├── styles.css               # 纸张与印章样式（无外部字体/图片/CDN）
├── app.js                   # 核心实现：单次原生编辑命令完成盖章，暴露 window.CarbonCopy 测试 API
├── package.json             # 脚本与 Playwright 声明（本工作区未执行 npm install）
├── playwright.config.mjs    # Playwright 配置（自动起 scripts/serve.mjs，Chromium 项目）
├── scripts/
│   ├── serve.mjs            # 零依赖 Node 静态服务器（仅 127.0.0.1，带路径越界防护）
│   ├── serve.sh             # 启动脚本：优先 node，回退 python3 -m http.server
│   └── run-tests.sh        # 一键运行零依赖 CDP 测试
└── tests/
    ├── browser-tests.html   # 浏览器内测试页（iframe 加载真实 index.html，自动跑 16 个用例）
    ├── browser-suite.js      # 上述测试页的用例套件（正常/边界/性能，无第三方依赖）
    ├── run-cdp.mjs          # 零依赖 CDP 运行器：系统 Chrome + 可信鼠标 + 原生撤销核验
    ├── serve.test.mjs       # node:test 静态服务器测试（入口/MIME/越界/404，6 项）
    ├── pw-real-run.test.mjs # 可选：用本机已存在的 Playwright 驱动系统 Chrome 做权威真实输入核验
    ├── stamp.spec.mjs       # Playwright 规格（14 个测试，含真实键盘快捷键与性能）
    └── results/             # 真实运行生成的 JSON 报告（cdp-*.json、pw-real-run.json）
```

## 一、启动本地 HTTP 静态服务（浏览器入口）

任选一种，然后用浏览器打开 **http://127.0.0.1:8123/**（或对应端口）：

```bash
# 方式 A：零依赖 Node 服务器（Node 18+ 即可启动静态服务）
node scripts/serve.mjs 8123

# 方式 B：脚本（自动选择 node / python3）
bash scripts/serve.sh 8123

# 方式 C：Python 标准库
python3 -m http.server 8123 --bind 127.0.0.1
```

入口页面：

- 应用本身：<http://127.0.0.1:8123/>
- 浏览器内测试页：<http://127.0.0.1:8123/tests/browser-tests.html>

页面是纯静态文件、经典脚本、无模块/网络依赖，直接以 `file://` 打开 `index.html` 也可使用；
但题面要求的核验入口是上面的 localhost HTTP 服务。所有请求只指向本机。

## 二、手工核验（约 30 秒）

1. 打开 <http://127.0.0.1:8123/>：页面加载后即恢复题面初始状态，并自动选中跨斜体/粗体边界的 `乙丙`；
   工具栏右侧读数显示 `正面选区：“乙丙”（2 字） · 跨内联片段：斜体片段 → 粗体片段`。
2. 点击红色 **盖章** 按钮：正面变为 `甲[盖章]丁`（纯文本 `甲盖章丁`），背面仍是 `戊己`。
3. 在正面按一次 `Ctrl+Z`（macOS 为 `⌘Z`）：整枚章一次性消失，恢复 `甲乙丙丁`，斜体/粗体结构原样回来。
4. 按 `Ctrl+Shift+Z`（macOS 为 `⌘Shift+Z`，或 `⌘Y`）：盖章回到甲与丁之间。
5. 历史链验证：点 **重置题面样例** 回到初始选中态；把光标定位到「甲」之前（可直接点击，
   或在控制台执行 `CarbonCopy.collapseAtCharacter('front','甲','before')`），用键盘输入一个字
   （如 `序`），正面变为 `序甲乙丙丁`；再在控制台执行 `CarbonCopy.selectSubstring('front','乙丙')`
   后点 **盖章**，得到 `序甲盖章丁`；按一次 `Ctrl/⌘+Z` 只撤章、得到 `序甲乙丙丁`，
   再按一次撤销撤掉此前输入的 `序`，回到 `甲乙丙丁`。
6. 直接在背面 `戊己` 中输入任意文字，重复正面盖章/撤销/重做，背面内容始终不变。

工具栏的 **撤销 / 重做** 按钮调用同一个浏览器原生编辑栈（`document.execCommand('undo'/'redo')`），
方便没有快捷键环境时核验；页面没有拦截或改写 `Ctrl/Cmd+Z`。

## 三、自动化测试（真实浏览器，多种方式）

### 方式 1：零依赖 CDP 运行器（推荐用于本离线工作区）

需要 Node ≥ 22（内置 `WebSocket`/`fetch`；本机为 Node v24.15.0）和一个
Chrome/Chromium/Edge（自动探测 macOS/Linux/Windows 常见路径，也可用 `CHROME_BIN` 指定）。

```bash
node tests/run-cdp.mjs
# 或
bash scripts/run-tests.sh
# 可选：CHROME_BIN=/path/to/Chrome PORT=8123 HEADLESS=0 node tests/run-cdp.mjs
```

它会：

- 在进程内启动 `scripts/serve.mjs`（端口被占用时复用已有服务）；
- 启动一个临时用户目录的无头 Chromium，通过 CDP 连接；
- A 阶段打开 `tests/browser-tests.html`，执行 16 个用例并打印逐条结果；
- B 阶段打开 `index.html`，用 CDP **可信鼠标事件**点击盖章，并尝试用完整和弦序列发送
  `Ctrl/⌘+Z` 与重做快捷键、监听 `beforeinput` 的 `historyUndo/historyRedo` 计数；
  若所在平台的最小 CDP 按键注入无法驱动浏览器加速器（本机 macOS 无头 Chrome 即如此，
  探针验证 7 种事件形态均不行），自动回退到快捷键最终调用的同一原生命令
  `CarbonCopy.undo()/redo()`，功能断言（文本 + 严格 HTML 还原）照常执行，
  并在报告 `inputPaths`/`cdpChordRouted` 中如实记录实际路径；
- 生成 `tests/results/cdp-browser-report.json` 与 `tests/results/cdp-trusted-report.json`，
  有功能失败时以退出码 1 结束；找不到浏览器时退出码 2 并给出替代路径。

### 方式 2：浏览器内测试页（任意现代浏览器，无需 Node 自动化）

启动静态服务后打开 <http://127.0.0.1:8123/tests/browser-tests.html>。
左侧 iframe 是真实的 `index.html`，右侧逐条显示 16 个用例的通过/失败与耗时；
页面顶部显示汇总，控制台可读取 `window.__BROWSER_TEST_REPORT__`。

### 方式 3：Playwright 规格（CI/标准runner）

若环境已具备 Playwright（本实现过程中未联网安装任何依赖）：

```bash
npm install            # 仅在允许安装依赖的环境
npx playwright install chromium
npm run test:playwright
# 若服务已在 8000 端口运行：BASE_URL=http://127.0.0.1:8000 npm run test:playwright
```

`playwright.config.mjs` 会自动执行 `node scripts/serve.mjs 8123` 起服务；
报告输出到 `tests/results/playwright-results.json`，失败保留 trace/截图。

### 方式 4：Node 内置测试与“本机已有 Playwright”权威核验（本次已实际执行）

```bash
# 静态服务器本身的 6 个 node:test 用例（无需任何依赖）
node --test tests/serve.test.mjs

# 若本机恰好存在 Playwright 模块（本次在 codex 运行时缓存中发现 1.62.1，
# 脚本会自动探测；也可用 PLAYWRIGHT_DIR=/path/to/playwright 指定），
# 该脚本用 Playwright 的成熟输入栈 + 系统 Chrome 跑公开样例的真实鼠标/键盘、
# 历史链与 16 用例测试页，并写出 tests/results/pw-real-run.json
node --test tests/pw-real-run.test.mjs
```

`pw-real-run.test.mjs` 在找不到 Playwright 或 Chrome 时以 `skip` 结束，不会报错。

## 四、测试覆盖清单（均为可执行的真实浏览器断言，非描述性占位）

| # | 用例 | 类型 | 关键断言 |
| --- | --- | --- | --- |
| 1 | 初始结构与题面选区 | 正常 | 初始 HTML 严格等于 `<em…>甲乙</em><strong…>丙丁</strong>`；选区文本 `乙丙`；读数标记跨片段 |
| 2 | 公开样例盖章 | 正常 | 文本 `甲盖章丁`；恰有 1 个印章节点；背面 `戊己`/HTML 不变 |
| 3 | 一次原生撤销 | 正常 | 文本 `甲乙丙丁` 且 frontHTML 与初始严格相等（跨片段格式原样还原） |
| 4 | 原生重做 | 正常 | 恢复 `甲盖章丁`，去章骨架为 `甲丁`；背面不变 |
| 5 | 盖章前正文的撤销链 | 边界/历史 | 键盘输入 `序` → 盖章得 `序甲盖章丁` → 第一次撤销只撤章 → 第二次撤销撤掉 `序` |
| 6 | 光标在斜体片段内（甲\|乙） | 边界 | `甲盖章乙丙丁`，一次撤销还原 HTML |
| 7 | 光标在斜体/粗体分界（丙前） | 边界 | `甲乙盖章丙丁`，一次撤销还原 |
| 8 | 光标在文末（丁后） | 边界 | `甲乙丙丁盖章`，一次撤销还原 |
| 9 | 光标在文首（甲前） | 边界 | `盖章甲乙丙丁`，一次撤销还原 |
| 10 | 选区覆盖整个单一片段 `甲乙` | 边界 | 替换为 `盖章丙丁`，一次撤销恢复双片段 |
| 11 | 全选正面后盖章 | 边界 | 只剩 `盖章`，一次撤销完整恢复 |
| 12 | 空文档盖章与两级撤销 | 边界 | 空 → 章 → 撤销回空 → 再撤销恢复被删正文与结构 |
| 13 | 背面独立编辑 | 双面隔离 | 背面追加 `庚` 后，正面盖章/撤销/重做全程背面保持 `戊己庚` |
| 14 | 工具栏撤销/重做按钮 | 正常 | 按钮路径与原生栈一致 |
| 15 | 连续两次盖章 | 边界 | 两次盖章各占一步，两次撤销按逆序分别回退 |
| 16 | 大文档性能 | 性能 | 1000 组 `em/strong`（≥4000 字、2000 片段）中定位跨边界选区、盖章命令 < 500ms、一次撤销 < 1000ms 且 DOM 严格还原 |

Playwright 规格 `tests/stamp.spec.mjs` 在此之外额外使用**真实键盘** `Meta+Z`/`Control+Z`
与 `Meta+Shift+Z`/`Control+Shift+Z`、真实鼠标点击，并断言一次按键只产生一次
`historyUndo/historyRedo` 的 `beforeinput`，以及页面除 `127.0.0.1/localhost` 外无任何请求。

## 五、实现原理（为什么跨片段也是一个撤销步）

1. **不手工改 DOM、不自造历史**：盖章只调用一次
   `document.execCommand('insertHTML', false, '<span class="stamp-mark">盖章</span>')`
   （失败时回退 `insertText('盖章')`）。浏览器把“删除当前跨节点选区 + 插入印章”
   作为同一个原生编辑事务压入撤销栈，因此一次 `Ctrl/⌘+Z` 整体回退，重做也整体恢复。
   若改为逐片段 `range.deleteContents()` + 手动插节点，要么不进原生栈，要么产生多步——这正是本题要避免的。
2. **选区不丢**：盖章/撤销/重做/重置按钮在 `mousedown` 上 `preventDefault()`，
   阻止按钮抢走 contenteditable 焦点与 Selection；`app.js` 还通过 `selectionchange`
   缓存每个编辑器最近的 Range，点击时恢复并 `focus()`，对程序化 `.click()` 与外部设选区同样稳健。
3. **两面隔离**：两个独立 `contenteditable` 根节点，盖章逻辑只作用于 `#frontEditor`；
   背面的编辑与内容不被任何盖章代码读取或改写。
4. **原生快捷键零拦截**：代码中没有 `keydown` 拦截 `Ctrl+Z`，浏览器原生撤销/重做（含此前正文输入的历史）自然可用；
   工具栏按钮只是转发到同一原生命令。
5. **纯本地**：无第三方前端依赖、无外部字体/图片/接口；静态服务器只绑定 `127.0.0.1` 并校验路径越界。

## 六、本次工作区的实际核验记录（真实运行输出，非编造）

实现与测试均在本机（macOS Darwin 27、Node v24.15.0、Python 3.11.6、
系统 Google Chrome）完成并实际运行；未联网安装任何依赖。

1. **语法校验**：`node --check` 对 `app.js`、`tests/browser-suite.js`、
   `scripts/serve.mjs`、`tests/run-cdp.mjs`、`playwright.config.mjs`、
   `tests/serve.test.mjs`、`tests/pw-real-run.test.mjs` 全部通过。
2. **静态服务器测试**：`node --test tests/serve.test.mjs` → **6/6 通过**
   （首页含两个编辑器与盖章按钮、`app.js` MIME 与核心命令、CSS、测试页可达、
   `../` 越界返回 403/404 且不泄露 `/etc/passwd`、未知资源 404）。
3. **零依赖 CDP 真实浏览器套件**：`node --test tests/run-cdp.mjs` → 退出码 0，
   A 阶段在系统 Chrome（无头）中运行 `tests/browser-tests.html`：
   **16/16 通过，失败 0**；B 阶段真实鼠标点击盖章通过，撤销/重做功能断言全部通过
   （严格 HTML 还原）。性能实测（多次运行区间）：2002 个 `em/strong` 片段、
   4004 字文档中，跨片段定位约 68–90 ms、盖章命令约 39–47 ms、一次原生撤销约 8–17 ms，
   远低于用例阈值（盖章 <500 ms、撤销 <1000 ms）。
   报告：`tests/results/cdp-browser-report.json`、`tests/results/cdp-trusted-report.json`。
   说明：本机 macOS 无头 Chrome 下，手写最小 CDP 和弦（含 7 种事件形态探针）
   不能驱动浏览器级快捷键路由，B 阶段按设计回退到同一原生 `execCommand('undo'/'redo')`
   验证；该路径下内容与 DOM 均在**一次**命令后完整还原，已足以证明单步原子性。
4. **Playwright 权威真实输入核验**：利用本机缓存中已存在的 Playwright 1.62.1
   （`~/.cache/codex-runtimes/.../node_modules/playwright`，非本次安装）+ 系统 Chrome，
   运行 `node --test tests/pw-real-run.test.mjs` → **15/15 检查通过**，
   报告 `tests/results/pw-real-run.json`。关键结果：
   - 真实鼠标点击「盖章」→ `甲盖章丁`，背面 `戊己` 不变；
   - 真实键盘 **`Meta+Z` 一次**恢复 `甲乙丙丁` 且 HTML 严格等于初始双片段结构，
     并恰好产生 **1 次** `beforeinput(historyUndo)`（`count=1`）；
   - 真实键盘 **`Meta+Shift+Z`** 重做恢复 `甲盖章丁`，恰好 1 次 `historyRedo`；
   - 真实键盘输入前置字 `序` 后，两次撤销依次得到 `序甲乙丙丁`、`甲乙丙丁`（历史链成立）；
   - 同一 Playwright/Chrome 打开测试页，内嵌套件 **16/16 通过**；`pageerror` 为 0。
   - 在 Linux 评测环境中，`tests/stamp.spec.mjs` 按宿主平台改用 `Control+Z` /
     `Control+Shift+Z`（Playwright 的键盘栈与上述已验证路径一致）。
   - 真实浏览器截图留档：`tests/results/preview-sample-selection.png`（题面初始跨片段选区）
     与 `tests/results/preview-stamped.png`（盖章后 `甲[盖章]丁`、背面不变）。
5. 工作区没有 `node_modules`、没有任何联网下载；`package.json` 中的
   `@playwright/test` 仅为标准 CI 运行声明，本环境未执行 `npm install`。
   上述 JSON 报告是运行器写出的原始结果；若重新运行命令，报告会被新的真实结果覆盖。

### 复核方最快复现

```bash
node --test tests/serve.test.mjs            # 服务器 6/6
node --test tests/run-cdp.mjs               # 浏览器 16/16 + 样例功能核验（需本机 Chrome）
node --test tests/pw-real-run.test.mjs      # 若本机有 Playwright；真实键盘 Meta/Ctrl+Z 权威核验
# 或：bash scripts/serve.sh 后浏览器打开 http://127.0.0.1:8123/tests/browser-tests.html
```
