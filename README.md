# 场次就绪首屏 · 可选刻度面板按需加载（飞书原始题面实现）

本仓库在一个独立空工作区内实现题面描述的前端性能与正确性需求，**全部使用合成场次数据与 localhost 资源**：
不联网安装依赖、不访问外部目标、不读取凭据、不上传任何数据。

## 1. 题面要求 → 实现与核验对照

| 题面要求 | 实现方式 | 自动核验 |
| --- | --- | --- |
| 首屏只提供一个带当前场次编号的就绪按钮 | `index.html` 首屏唯一主操作是 `#ready-button`，按钮文案/`aria-label`/`data-session-id` 均携带场次编号；刻度面板容器首屏 `hidden` | E2E 用例 01 |
| 可选刻度脚本慢响应（约 250ms）时，首页按钮不应被拖住 | 刻度脚本不在首屏模块图中；按钮是普通 HTML、初始未禁用；就绪处理只读取本地数据并在同一任务内渲染 | E2E 用例 01/02/12（含反例对照） |
| 第一次点击首页按钮立即看到该场次的就绪结果 | `#ready-button` 点击 → `buildReadyView()` → 同步渲染 `#ready-result`（状态、场次编号、发行标签、打开面板入口），并记录 `performance` 耗时 | E2E 用例 02（断言 < 250ms，实测通常 < 5ms） |
| 按钮可用之前，可选模块请求应为零 | `src/app.js` 只静态导入 `session-model.js` 与 `scale-loader.js`；`scale-loader.js` 仅在函数内 `import('./scale-panel.js')`；首屏无任何 `scale-panel` 请求（CDP Network 与 ResourceTiming 双口径计数） | E2E 用例 01/02 |
| 真正打开刻度面板时给出本场次的刻度标识 | 首次点击“打开刻度面板”才动态导入 `src/scale-panel.js`，渲染 `#scale-identifier`（如 `SCALE-2026-A01-7F3A`）与刻度点 | E2E 用例 03 |
| 整次访问最多下载一次刻度脚本 | 浏览器 ES 模块图天然缓存 + `createMemoizedLoader` 记忆化进行中/已完成 Promise；关闭重开、连点、切换场次均复用 | E2E 用例 03/04/05/06/07（CDP 网络计数严格 `=== 1`）；单元测试覆盖加载器去重 |
| 不同场次的发行标签各自准确 | 单一数据源 `SESSIONS`（`src/session-model.js`）；URL `?session=`、面板内下拉、归一化解析都走同一 `resolveSession`；标签在就绪结果与面板头部同源于该场次 | 单元测试 + E2E 用例 05/06/07/08/09 |
| 边界：空参数、大小写/空白、未知场次、恢复 | 空 `session=` 回退默认；`' s-2026-02 '` 归一到 `S-2026-02`；未知场次显示错误卡片与恢复链接，不串用其它标签、不请求刻度 | E2E 用例 08–11；单元测试 |

另外提供一个**反例夹具** `tests/fixtures/legacy-eager.html`：它把慢刻度脚本作为 `<head>` 阻塞脚本急切加载并把按钮置 `disabled`，测试服务器对该脚本注入 300ms 延迟。E2E 用例 12 断言旧按钮启用时刻 ≥ 250ms，并与新实现的毫秒级初始化/就绪耗时形成量化对照——证明测试确实能复现题面症状，而不是空转。

## 2. 目录结构

```
.
├── index.html                     # 浏览器入口（首屏：唯一就绪按钮 + 隐藏的刻度面板容器）
├── assets/
│   └── styles.css                 # 全部样式（无外部字体/图片/CDN）
├── src/
│   ├── app.js                     # 入口/组合根：首屏渲染、事件、状态与测试钩子 window.__APP__
│   ├── session-model.js           # 合成场次目录、URL 解析、归一化、就绪视图模型（纯逻辑）
│   ├── scale-loader.js            # 刻度模块记忆化加载器（动态 import，失败可重试）
│   └── scale-panel.js             # 可选刻度面板模块（自包含刻度标识目录 + 渲染，懒加载）
├── tests/
│   ├── serve.mjs                  # 零依赖静态服务器（可对 scale-panel/反例脚本注入延迟）
│   ├── unit/
│   │   ├── session-model.test.mjs
│   │   └── scale-and-loader.test.mjs
│   ├── e2e/
│   │   ├── cdp.mjs                # 零依赖 Chrome DevTools Protocol 驱动（内置 WebSocket）
│   │   ├── run-e2e.mjs            # 12 项真实浏览器核验（正常 + 边界 + 性能/网络），可独立运行
│   │   ├── browser.test.mjs       # 上述核验的 node:test 包装（npm run test:browser）
│   │   ├── cli.test.mjs           # CLI 契约测试（子进程校验退出码与 12/12 汇总）
│   │   └── visual.test.mjs        # 可选：生成六个关键状态截图到 tools/shots/
│   └── fixtures/
│       ├── legacy-eager.html      # 反例：急切加载阻塞按钮的旧实现
│       └── legacy-scale.js        # 被延迟的旧刻度脚本
├── scripts/
│   ├── serve.sh                    # python3 静态服务启动脚本
│   └── verify.sh                   # 一键：语法检查 + 单元测试 + 浏览器 E2E
├── tools/
│   ├── probe-env.mjs              # 可选：探测 Node/Chrome/localhost 可用性
│   └── shots/                     # visual.test.mjs 生成的截图（生成物，gitignore）
├── package.json                   # 仅脚本定义，无任何运行时依赖
└── README.md
```

## 3. 本地运行（只需浏览器 + 任意静态服务器）

> ES 模块要求通过 HTTP 访问，不要用 `file://` 直接打开 `index.html`。

### 方式 A：Python 静态服务（最通用）

```bash
bash scripts/serve.sh 8123
# 或：python3 -m http.server 8123 --bind 127.0.0.1
```

打开：

- 默认场次：<http://127.0.0.1:8123/index.html>
- 指定场次：<http://127.0.0.1:8123/index.html?session=S-2026-02>
- 长标签边界：<http://127.0.0.1:8123/index.html?session=S-2026-03>
- 未知场次边界：<http://127.0.0.1:8123/index.html?session=S-2026-9999>

手动核验网络瀑布：打开 DevTools → Network，刷新首页：

1. 首屏只有 `index.html`、`styles.css`、`src/app.js`、`src/session-model.js`（以及站点图标等，若有），**没有 `scale-panel.js`**；
2. 点击“查看就绪结果”，结果立即出现，Network 仍无刻度请求；
3. 点击“打开刻度面板”，才出现一条 `src/scale-panel.js`（200）；
4. 关闭面板再打开、或在面板下拉中切换场次，**不再出现第二条 `scale-panel.js`**；
5. 切换 `S-2026-02 / S-2026-03`，刻度标识与发行标签随场次变化。

### 方式 B：Node 测试服务器 + 慢脚本复现

```bash
npm run serve:slow-scale     # 等价于 node tests/serve.mjs --port 8123 --delay-ms 300
# 或自定义：SCALE_DELAY_MS=500 node tests/serve.mjs --port 8123
```

此时 `src/scale-panel.js` 与反例 `tests/fixtures/legacy-scale.js` 会被延迟 300ms 返回。
在正式入口上，你会看到：就绪按钮和就绪结果完全不受这 300ms 影响；只有打开刻度面板后才出现“刻度脚本加载中”，随后渲染标识。
打开反例 <http://127.0.0.1:8123/tests/fixtures/legacy-eager.html> 可看到旧实现的按钮被阻塞约 300ms。

## 4. 自动化测试与核验

环境要求：Node.js >= 20（开发机实测 Node 24）；E2E 需要本机 Chrome
（自动探测 `/Applications/Google Chrome.app/...`、Chromium 与 PATH；也可用 `CHROME_BIN=/path/to/chrome` 覆盖）。
**不需要 `npm install`**（项目零依赖，CDP 驱动使用 Node 内置 `fetch`/`WebSocket`）。

一键完整核验：

```bash
bash scripts/verify.sh
```

或分步执行：

```bash
# 1) 语法检查
find src tests -type f \( -name '*.js' -o -name '*.mjs' \) -print0 | xargs -0 -n1 node --check

# 2) 纯逻辑单元测试（node:test）
node --test tests/unit/*.test.mjs

# 3) 真实 Chrome 无头 E2E（自动起测试服务器、自动关闭）
node tests/e2e/run-e2e.mjs
# 也可以把 E2E 作为 node:test 用例运行：
node --test tests/e2e/browser.test.mjs
# 可选调整慢脚本延迟：SCALE_E2E_DELAY_MS=300 node tests/e2e/run-e2e.mjs
```

E2E 共 12 项检查（`tests/e2e/run-e2e.mjs`）：

1. 首屏按钮可用、文案带场次号、首屏刻度请求为 0（CDP + ResourceTiming 双口径）；
2. 真实鼠标点击就绪按钮 → 就绪状态/场次/发行标签正确，渲染耗时 < 250ms，刻度请求仍为 0；
3. 打开面板 → 刻度标识 `SCALE-2026-A01-7F3A`、标签正确、刻度点数量正确、脚本恰好 1 次且 200、ResourceTiming 显示约 300ms 慢响应；
4. 关闭重开 + 连点入口 → 请求数仍为 1；
5. 面板内切 `S-2026-02` → 刻度 `SCALE-2026-B02-2B91`、标签 `REL-2026-B02…` 同步到按钮/就绪结果/面板，请求数仍为 1；
6. 切 `S-2026-03` 长标签（含 `③·—`）→ 两处标签逐字一致、刻度 `SCALE-2026-C03-C5D8`；
7. 全新访问 `?session=S-2026-02` → 独立计数下标签/刻度正确、打开前 0 请求、打开后恰好 1 次；
8. `?session=` 空值回退默认；
9. `?session=%20s-2026-02%20` 空白/大小写归一；
10. 未知场次 `S-2026-9999` → 错误卡片 + 点击反馈回显编号、不出现任何已知 `REL-2026-*` 标签、无刻度入口与请求；
11. 未知场次页点击“返回默认场次”链接可恢复；
12. 反例对照：旧急切加载页面按钮启用时刻 ≥ 250ms（页面时钟），并量化对比新实现。

成功时输出 `--- 结果：12/12 项通过 ---` 与性能汇总，进程退出码 0；任一失败退出码 1 并打印具体期望/实际值。

可选的视觉截图核验（用真实 Chrome 把首屏/就绪结果/刻度面板/长标签场次/未知场次/反例六个状态输出为 PNG 到 `tools/shots/`）：

```bash
node --test tests/e2e/visual.test.mjs
```

另有 CLI 契约测试（以子进程运行独立 E2E 入口并校验退出码与 `12/12` 汇总）：

```bash
node --test tests/e2e/cli.test.mjs
```

> 若当前会话的命令权限禁止派生 Chrome，可在你自己的终端执行 `bash scripts/verify.sh`；
> 单元测试与静态服务不依赖 Chrome，可单独运行 `node --test tests/unit/*.test.mjs` 与 `bash scripts/serve.sh`。

### 本机已执行的核验记录（合成环境，localhost）

- 运行时：Node `v24.15.0`、Python `3.11.6`、Google Chrome `158.0.8127.90`（无头 CDP）。
- `node --test tests/unit/session-model.test.mjs tests/unit/scale-and-loader.test.mjs`：**12/12 通过**。
- `node --test tests/e2e/browser.test.mjs`（内部执行同一套 12 项浏览器检查，刻度脚本注入 300ms 延迟）：**12/12 通过**；实测首次点击→就绪结果渲染约 26–62ms（阈值 250ms），首屏与点击后刻度请求均为 0，首次开面板 `scale-panel.js` 恰好 1 次（ResourceTiming 可见约 300ms 延迟），重复打开/连点/跨场次切换后计数始终为 1，反例旧按钮启用时刻约 521–771ms（≥250ms 症状复现）。
- `node --test tests/e2e/cli.test.mjs`：子进程运行 `tests/e2e/run-e2e.mjs` 退出码 0，输出 `结果：12/12 项通过`。
- 全部 `src/**`、`tests/**/*.js|mjs`、夹具脚本均通过 `node --check`。
- 视觉截图已人工查看：`tools/shots/01-first-screen.png` … `06-legacy-eager.png`（截图目录为生成物，已被 `.gitignore` 忽略）。

## 5. 实现要点说明

- **为什么首屏零刻度请求**：`index.html` 不引用 `scale-panel.js`；`app.js` 的静态 import 图只含 `session-model.js`，
  而 `scale-loader.js` 对刻度模块使用动态 `import('./scale-panel.js')`，该调用只存在于 `openScalePanel()` 事件流程中。
- **为什么最多下载一次**：同一文档内 ES 模块按 URL 进入模块映射、只求值一次；`createMemoizedLoader` 再把
  加载 Promise 记忆化（并发打开共享同一个 Promise）。加载失败会清除记忆以便重试——这是唯一允许“再次发起”的路径，
  且仅发生在失败时；成功访问内计数严格为 1。
- **为什么标签不会串场**：场次目录是唯一数据源；URL 参数、hash、下拉切换都经过 `resolveSession()`
  （trim + 大小写归一 + 未知显式报错）。就绪卡片与刻度面板头部都渲染同一个 `session.releaseLabel`，
  刻度标识由懒加载模块内目录按规范场次 id 查找。
- **可测试性钩子**：`window.__APP__` 提供 `getState()` 与 `openScalePanel/closeScalePanel/selectSession`；
  关键元素带稳定 id 与 `data-testid`（`#ready-button`、`#ready-result`、`#ready-release-label`、
  `#open-scale-button`、`#scale-panel`、`#scale-identifier`、`#scale-session-select`、`#session-error`）。
- **安全与合规**：静态服务器做了路径穿越防护、只绑定 127.0.0.1；所有输入仅作场次 key 查找，不拼接路径或执行；
  测试只做前端功能与性能验证，不包含任何漏洞利用/绕过/入侵内容。
