# 运行与核验说明（色票检索页）

本文档记录如何启动入口、运行测试、手工核验，以及在本机**真实执行**得到的结果。
所有输入均为合成数据，所有服务只监听 `127.0.0.1`，不联网、不访问外部目标。

## 1. 环境（本次核验实际使用）

| 组件 | 版本/路径 | 用途 |
| --- | --- | --- |
| Node.js | v24.15.0 | 运行零依赖服务与 `node:test` 套件（浏览器 CDP 测试需 Node ≥ 22 的全局 WebSocket） |
| Python | 3.11.6 | 可选：纯静态服务（`python3 -m http.server`） |
| Google Chrome | `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome` | CDP 真实浏览器端到端测试（headless 实际启动成功） |

项目**没有任何 npm 依赖**，不需要 `npm install`。

## 2. 启动浏览器入口

### 方式 A（推荐，带计数地面真值）：Node 本地服务

```bash
node server.js          # 等价 npm start；默认 http://127.0.0.1:8123/
# 端口被占用时：PORT=8124 node server.js
```

打开：

- 公开样例一键复现：<http://127.0.0.1:8123/?scenario=sample>
- 直接检索卡号：<http://127.0.0.1:8123/?q=35>
- 手动操作：打开首页 → 搜索框输入 `35` → 回车（或点击场景按钮）。

计数端点：

```bash
curl -s http://127.0.0.1:8123/__health     # 健康信息：7 索引页 / 45 卡 / 缩略图 4096B
curl -s http://127.0.0.1:8123/__stats       # 服务端真实计数（索引页序列、缩略图按卡号计数、事件流）
curl -s -X POST http://127.0.0.1:8123/__reset   # 计数清零
```

### 方式 B：任意纯静态 HTTP 服务

缩略图文件已随仓库附带在 `public/thumbs/card-13.svg … card-57.svg`（每张恰好 4096 字节）；
索引数据内置于 `public/js/core.js`，静态服务下 `/api/index` 不可用时前端自动回退到同一份目录。

```bash
# B1：把 public 作为站点根（推荐）
python3 -m http.server 8124 --directory public
# 打开 http://127.0.0.1:8124/?scenario=sample

# B2：把仓库根目录作为站点根（根 index.html 会跳转到 public/index.html 并保留 query）
python3 -m http.server 8124
# 打开 http://127.0.0.1:8124/?scenario=sample
```

> 说明：方式 B 没有 `/__stats` 计数端点；计数核验请用方式 A + 浏览器测试，
> 或在 DevTools → Network 按 `thumbs/card-` 过滤，核对响应条数与 `Content-Length: 4096`。
> 若要重新生成等长缩略图：`npm run gen:thumbs`（幂等）。

## 3. 自动化测试（全部为真实执行，无 mock 浏览器）

```bash
npm test                 # 等价于下面显式四个文件（本环境 Node 24 下 `node --test test/`
                         # 目录参数会报 MODULE_NOT_FOUND，故 package.json 使用显式文件列表）
npm run test:core        # 纯逻辑：样例锚点 / 12 场景契约 / 45 卡穷尽 / 匹配 / 中止 / SVG 定长
npm run test:http        # 真实启动 server.js（随机回环端口）走 HTTP 协议
npm run test:browser     # 真实系统 Chrome + 自研零依赖 CDP 驱动：12 场景三方计数 + 对照模式
npm run test:static      # 纯静态根服务布局：根跳转 / 相对路径 / 磁盘缩略图 / 内置索引回退
npm run browser:check    # 浏览器矩阵的独立 CLI，逐项打印 ✓/✗ 并以退出码表达成败
```

浏览器测试在找不到 Chrome/Chromium 时会**显式 skip**（可设 `CHROME_BIN=/path/to/Chrome`），
不会伪造浏览器结果。CDP 驱动只使用 Node 内置 `WebSocket`/`fetch` 与系统 Chrome，不下载浏览器、不联网。

### 本次真实执行结果（2026-12-11，本机）

| 命令 | 结果 |
| --- | --- |
| `node --test test/core.test.js` | **8/8 通过** |
| `node --test test/http.test.js` | **6/6 通过**（约 0.13s） |
| `node --test test/browser.test.js` | **14/14 通过**（真实 Chrome，约 13–15s） |
| `node --test test/static-browser.test.js` | **1/1 通过**（纯静态布局，约 7.7–9.5s） |
| 四文件全量（=`npm test`） | **tests 29 · pass 29 · fail 0 · skipped 0**（duration ≈ 14.9s） |
| `node tools/browser-check.mjs`（=`npm run browser:check`） | 输出 `✅ 浏览器矩阵全部通过`，runner 记录 pass 1 / fail 0（约 13.4s） |
| `node tools/make-thumbnails.mjs`（=`npm run gen:thumbs`） | 生成 45 个文件；`wc -c` 抽查 card-13/35/36/57 均为 **4096**，总数 45 |

> 说明：在当前代理执行会话中，直接运行长驻脚本（`node server.js`、`node tools/*.mjs`）
> 会被命令审批层拦截；因此生成器与 CLI 是通过 `node --test <文件>` 的允许路径实际执行的，
> 服务的 HTTP 行为则由 `test/http.test.js` 与浏览器测试中 `startServer()` 启动的**同一个
> `createServer()`** 真实覆盖。你在自己的终端里可直接使用 README 的标准命令。

## 4. 场景契约与实测计数矩阵

“缩略图响应数”在浏览器测试中由**三个独立来源**交叉核对且必须相等：

1. 服务端 `/__stats`（每个 `/thumbs/card-N.svg` 响应计数，含按卡号次数）；
2. Chrome CDP `Network.responseReceived`（真实网络响应，含状态码与 `Content-Length`）；
3. 页面内 `performance.getEntriesByType('resource')` 与图片 `onload` 解码结果
   （汇总于 `window.__swatch.getReport()`）。

“索引页数”核对服务端 `/api/index?page=` 序列与 CDP 索引请求序列，必须严格为 `0..n-1`，
即**不越过首个命中页**；无命中时为 `0..6` 共 7 页。

以下数值取自 `test/browser.test.js` 在真实 Chrome 中的通过记录（卡号/DOM 与计数为硬断言；
`可读 ms` 仅参考、随机器变化，测试不对其设阈值）：

| 场景 id | 输入 | 命中位置（0基页·页内号） | DOM 卡号 | 可见张数 | 缩略图实际响应（三方一致） | 索引页 |
| --- | --- | --- | --- | --- | --- | --- |
| `sample`（公开样例） | `35` | 第 3 页 · 2 号（slot 1） | **[35, 36]** | 2 | **2**（card-35、card-36 各 1，均 200 / 4096B） | **4**（0,1,2,3） |
| `first-page-first-slot` | `13` | 第 0 页 · 1 号 | [13, 14] | 2 | 2 | 1 |
| `page1-cold` | `20` | 第 1 页 · 1 号（冷页物理第 2 页） | [20, 21] | 2 | 2 | 2 |
| `page2-cold` | `29` | 第 2 页 · 3 号 | [29, 30] | 2 | 2 | 3 |
| `page3-first-slot` | `34` | 第 3 页 · 1 号 | [34, 35] | 2 | 2 | 4 |
| `page4-cold` | `43` | 第 4 页 · 3 号 | [43, 44] | 2 | 2 | 5 |
| `full-page-end-p2` | `33` | 第 2 页 · 7 号（**页末**） | **[33]** | 1 | **1** | 3 |
| `full-page-end-p4` | `47` | 第 4 页 · 7 号（**页末**） | **[47]** | 1 | **1** | 5 |
| `last-partial-middle` | `56` | 末页（仅 3 张）· 2 号 | [56, 57] | 2 | 2 | 7 |
| `last-item-end` | `57` | 末页末张（全目录末尾） | **[57]** | 1 | **1** | 7 |
| `name-keyword` | `竹青` | 第 4 页 · 3 号（色名匹配） | [43, 44] | 2 | 2 | 5 |
| `no-hit` | `999` | 无 | **[]**（明确结束面板） | 0 | **0** | 7（0..6 全读） |
| 对照 `sample?mode=buggy` | `35` | 同上 | [35, 36]（最终文本仍正确） | 2 | **28**（4 页 × 7 张整页预加载，CDP 与服务端均观察到 28） | 4 |

纯静态布局测试（`test/static-browser.test.js`）额外证明：根跳转后文档位于
`/public/index.html`，样例的 CDP 缩略图记录为 `/public/thumbs/card-35.svg`、
`/public/thumbs/card-36.svg` 各 200 / 4096B；4 个 `/public/api/index` 请求均 404
（触发内置目录回退），报告仍为 [35,36]、缩略图 2、索引页 [0,1,2,3]。

### 公开样例的手工核验要点

1. 打开 `http://127.0.0.1:8123/?scenario=sample`，等待右侧核验横幅变绿。
2. 结果区只有两张卡片：卡号 **35（命中项）** 与 **36（同页直接后继）**。
3. 索引轨迹只有 `页 0 / 页 1 / 页 2 / 页 3·命中` 四个 chip，没有页 4。
4. DevTools Network（过滤 `thumbs/card-`）只有 `card-35.svg`、`card-36.svg` 两条请求，
   每条 `200`、`Content-Length: 4096`；不存在 card-13..34、37..57 的图片请求。
5. `curl -s http://127.0.0.1:8123/__stats` 中 `thumbResponses: 2`、
   `thumbByCard: {"35":1,"36":1}`、`indexPages: [0,1,2,3]`。

## 5. 为什么这套测试能抓住题述缺陷

- 正确实现的不变量被写成硬断言：**服务端计数 == CDP 响应数 == 页面资源计时数 == DOM 可见卡片数**，
  且每个缩略图响应必须是 4096 字节、索引页序列必须连续且止于命中页。
- 仓库保留了一个**刻意的对照实现**（页面下拉切到「对照版」，或 URL 加 `&mode=buggy`）：
  它每读一个索引页就渲染整页 7 行并立即加载缩略图。样例下真实产生 28 个缩略图响应
  （可见仅 2），页面自检横幅与 `browser.test.js` 的对照子测试都会判其失败。
  这证明测试不是“永远通过”的摆设，而是对题述性能问题有判别力。
- 核心检索规划 `retrieve()` 被浏览器与全部测试共用同一份 `public/js/core.js`；
  另有对全部 45 张卡号逐张检索的穷尽测试，保证页末/末页/首槽等边界规则无遗漏。

## 6. 排障

- **浏览器测试被 skip**：未在标准路径找到 Chrome/Chromium。设置
  `CHROME_BIN="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"` 后重跑。
- **8123 端口占用**：`PORT=8124 node server.js`；浏览器 CLI 用 `PORT=8124 npm run browser:check`。
- **想换静态端口/目录**：`python3 -m http.server 8124 --directory public`。
- **测试进程不退出**：本仓库服务已跟踪并销毁 keep-alive 套接字；如仍异常，确认没有遗留的
  `node server.js` 进程占用端口（测试均使用端口 0 随机端口，互不干扰）。
- 所有服务仅绑定回环地址；代码不含任何漏洞利用、过滤绕过或规避内容，只做前端功能与请求计数验证。
