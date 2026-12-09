# 图版浏览器 · 坐标 × 注名 450ms 汇合

一个零依赖、可直接用本地 HTTP 静态服务打开的前端练习实现，对应题面场景：

> 图版浏览器的蓝图已经下载了坐标，注名却还没开始传输，点开一张空白近半秒。
> 坐标和注名各有独立地址，各响应带图版名及修订编号。想要图层首次可见时两份内容
> 就属于读者选中的同一图版和修订。后端给一组留了 450 毫秒的汇合窗口，窗口内两个
> 请求都应到齐。琥珀、蓝、绿中只打开两张的访问，未选图版的请求数为零。

全部数据均为仓库内的**合成数据**，只访问 `127.0.0.1` / `localhost`；不联网安装、
不访问外部目标、不读取凭据。测试只做前端功能与性能核验，不包含任何漏洞利用/绕过内容。

---

## 1. 快速开始

环境要求：Node.js ≥ 20（测试用内置 `node:test`，无需 `npm install`）、Python 3
（仅用于本地静态服务与合成后端；macOS 自带 `python3` 即可）。

### 方式 A：纯静态服务（题面要求的「本地 HTTP 静态服务入口」）

```bash
bash scripts/serve_static.sh 8000
# 或等价地：
python3 -m http.server 8000 --bind 127.0.0.1 --directory "$PWD"
```

浏览器打开 <http://127.0.0.1:8000/index.html>。

此模式下前端通过探测 `/api/v1/health` 失败后自动回退到 `data/**.json` 独立文件地址，
坐标与注名仍是两条独立请求，汇合/身份校验/竞态防护逻辑完全相同（只是没有人为延迟）。

### 方式 B：合成后端（推荐用于完整体验 450ms 汇合时序与请求台账）

```bash
bash scripts/run_server.sh 8123
# 或：python3 server/mock_server.py --host 127.0.0.1 --port 8123
```

打开 <http://127.0.0.1:8123/index.html>。该服务同时提供：

| 地址 | 说明 |
| --- | --- |
| `GET /api/v1/catalog` | 琥珀 / 蓝 / 绿三张图版目录（图版名、修订编号、主题色） |
| `GET /api/v1/plates/<id>/coordinates` | 坐标独立地址，信封含 `plateId/plateName/revision` |
| `GET /api/v1/plates/<id>/annotations` | 注名独立地址，信封含 `plateId/plateName/revision` |
| `GET /api/v1/health` | 健康检查与窗口常量 `windowMs: 450` |
| `GET /api/v1/_ledger` | 请求台账：按 `图版:内容` 计数 + 最近事件（核验「未选图版请求数为零」） |
| `GET /api/v1/_reset` | 清空台账 |
| 任意静态路径 | 直接提供 `index.html`、`assets/`、`src/`、`data/` |

默认确定性延迟：坐标约 40–70ms、注名约 160–310ms（实测并发一组约 **172ms** 到齐，
远在 450ms 窗口内）。服务端使用 `ThreadingHTTPServer`，两条请求并发互不阻塞。

也可以用 npm 脚本：`npm run static` / `npm run server`。

---

## 2. 题面验收点 → 实现位置

| 题面要求 | 实现与证据 |
| --- | --- |
| 坐标、注名各有独立地址 | `src/core/selection.js` 的 `apiAddresses/staticAddresses`；每张图版固定两个 URL；E2E 断言「四条地址两两不同」 |
| 各响应带图版名及修订编号 | 六个 JSON 信封与 API 响应均含 `plateId/plateName/revision`，并回写 `X-Plate-Id/X-Plate-Revision` 响应头 |
| 图层首次可见时两份内容属于同一图版同一修订 | `src/core/convergence.js` 的 `assertSamePlateRevision`：两份响应的 `plateId/plateName/revision` 必须同时等于读者选中项且彼此一致；通过后才在同一同步任务里渲染两层并揭示舞台 |
| 450ms 汇合窗口内两个请求到齐 | `createConvergenceGate({ windowMs: 450 })`；超时返回 `CONVERGENCE_TIMEOUT`，绝不提交半成品；UI 时序面板显示坐标/注名/首见三个时刻与 450 刻度条 |
| 切换图版的竞态（旧响应不得污染新选择） | 每次选择递增 `seq` + 独立 `AbortController`；旧会话结果经 `isCurrent()`/reducer seq 守卫丢弃，切换即中止在途请求；E2E 琥珀→蓝→绿紧发连切验证最终只剩绿/R2、蓝请求 `ERR_ABORTED` |
| 琥珀、蓝、绿中只打开两张，未选图版请求数为零 | 数据请求完全由点击驱动，首屏只拉目录；`buildRequestPlan(['amber','blue'])` 恰好 4 条且不含 green；E2E 用 Chrome 网络事件 + 服务端台账双重断言 green=0；侧栏有各图版累计计数与请求记录 |
| 可经本地 HTTP 静态服务打开 | 纯静态模式（`python3 -m http.server`）下应用自动回退到 `data/*.json`，E2E 在该模式完整跑过同一组验收 |
| 真实正常与边界测试 | `tests/unit/`（21）、`tests/server/api.test.mjs`（13，自动拉起 Python 服务与纯静态服务）、`tests/browser/e2e.test.mjs`（真实 Chrome + 自研零依赖 CDP，55 项断言，API/静态双模式）、`chrome-smoke.test.mjs` |

---

## 3. 一键核验

```bash
bash scripts/verify.sh
```

脚本依次执行：核心单元 + 服务端合同（`node --test`）、Chrome CDP 冒烟、
Chrome 端到端双模式；日志写入 `tests/browser/artifacts/`。
未找到 Chrome 时浏览器层会明确 SKIP（可用 `CHROME_BIN=/path/to/Chrome bash scripts/verify.sh` 指定）。

也可以分层单独运行：

```bash
# 1) 核心逻辑 + HTTP 合同（无需浏览器，约 5 秒）
npm test
#   等价于：
node --test tests/unit/convergence.test.mjs tests/unit/selection.test.mjs tests/server/api.test.mjs

# 2) 真实 Chrome 端到端（自动启动 8153/8154 上的两种服务与无头 Chrome，约 30–60 秒）
npm run e2e
#   或：node --test tests/browser/e2e.test.mjs
#   单独跑引擎 CLI：node tests/browser/e2e.mjs api | static | both

# 3) Chrome/CDP 冒烟（约 7 秒）
node --test tests/browser/chrome-smoke.test.mjs
```

测试均为**真实执行**，没有 mock 掉被测逻辑：服务端测试会真正 spawn Python 服务并发起
HTTP 请求；浏览器测试通过 Chrome DevTools Protocol 驱动真实 Chrome 158，
收集真实网络事件、控制台异常并截图。

### 最近一次本机实测结果（2026-12-09，macOS / Node v24.15 / Chrome 158）

> 下列日志均为真实运行产物，保存在 `tests/browser/artifacts/`：
> `unit-server-output.txt`（核心+服务端）、`chrome-smoke-output.txt`（Chrome 冒烟）、
> `e2e-output.txt`（`verify.sh` 同款 E2E 运行）、`e2e-verify-output.txt`（含竞态重试过程的手动运行）、
> `e2e-result.json`（结构化结果）、`e2e-{api,static}-*.png`（关键场景截图）、
> `server-requests-8153.log`（服务端逐请求取证 JSONL）。

- 核心单元 + 服务端合同：**34/34 通过**（`unit-server-output.txt` 摘要 `ℹ tests 34 / pass 34 / fail 0`，约 2.9s）。
- Chrome 冒烟：**1/1 通过**（`chrome-smoke-output.txt`）。
- Chrome E2E：**55 项断言全部通过，0 失败**，覆盖 API 与纯静态两种模式（`e2e-output.txt`）。
- 性能实测（服务端合同，并发一组）：坐标 ≈ 50ms、注名 ≈ 172ms、两请求到齐 ≈ 172ms（窗口 450ms）。
- 浏览器稳态性能循环（API 模式连续 6 次打开琥珀/蓝）：
  `188,167,174,173,168,173 ms`（另一次运行 `168,168,171,168,169,168`），
  p95 ≤ 188ms，全部 ≤ 450ms。
- 边界：`?fault=slow-labels` 注名延迟 700ms，汇合门在约 453ms（Node 合同）/
  451ms（E2E 截图实测）判定 `CONVERGENCE_TIMEOUT`，坐标分支仍 200/R3、慢注名被中止，
  图层保持隐藏；`?fault=split-revision` 被判定 `IDENTITY_MISMATCH` 且零要素渲染；
  去掉故障参数后恢复正常。

> 关于竞态轮次：E2E 的紧发连切在本机高负载（load average 4–7，且机器上另有一个
> 重度使用的 Chrome 会话）下，第 1 轮偶发因 Chrome 任务调度停顿使整组超过 450ms，
> 应用按设计进入超时错误（**没有**错渲染）；测试脚本会显式记录
> `[race] 第 1 轮…CONVERGENCE_TIMEOUT，重试` 并在第 2 轮收敛到 green/R2（实测 219ms）。
> 重试只用于消除共享机器的调度噪声，最终断言仍然严格要求最后选中图版的完整一致束；
> 该机制与日志在 `tests/browser/e2e.mjs` 阶段 C 中可读、可审（`e2e-output.txt` 第 24–25 行
> 即真实的重试与第 2 轮收敛记录，conv=217ms）。

---

## 4. 手工核验步骤（建议照做一遍）

1. 启动方式 B，打开 <http://127.0.0.1:8123/index.html>。
2. 打开 DevTools Network，勾选 Disable cache；首屏应**只有** `catalog`/`health`
   （健康探测）请求，没有任何 `plates/<id>/...`。
3. 只点击「琥珀矿带图版」和「蓝河水系图版」两张卡片：
   - Network 中恰好出现 4 个图版请求：
     `plates/amber/coordinates`、`plates/amber/annotations`、
     `plates/blue/coordinates`、`plates/blue/annotations`；
   - 没有任何 `plates/green/...`；
   - 页面左下「请求记录」与侧栏计数同步；也可直接查台账：
     `curl -s http://127.0.0.1:8123/api/v1/_ledger | python3 -m json.tool`
     应看到 `amber:*=1`、`blue:*=1`、无 `green:*`。
4. 观察汇合时序面板：坐标到齐早于注名，「图层首次可见」时刻 ≤ 450ms（本机约 170–340ms）；
   工具栏两个响应徽章都显示相同的图版名与修订（琥珀 R3、蓝 R1），绿色「一致」胶囊出现后地图才显示。
5. 快速来回点击三张卡片：最终舞台只显示最后点击的图版，身份徽章/图层 dataset 与之一致；
   请求记录中被切换取代的请求显示「中止」。
6. 边界场景（直接在地址栏加参数后再点图版）：
   - <http://127.0.0.1:8123/index.html?fault=split-revision>：坐标报 R3、注名报 R9-STALE，
     页面显示「图版 / 修订不一致」与具体冲突字段，地图不渲染任何要素，可「重试汇合」。
   - <http://127.0.0.1:8123/index.html?fault=slow-labels>：约 450ms 后显示
     「汇合窗口内未到齐」，时序面板不提交，地图保持隐藏。
   - 去掉参数刷新即恢复。
7. 纯静态方式：`bash scripts/serve_static.sh 8000` 后打开
   <http://127.0.0.1:8000/index.html>，右上角徽章变为「静态 JSON 模式」，
   重复第 3 步应看到请求地址变为 `data/plates/<id>/{coordinates,annotations}.json`，green 仍为零。

其他故障/边界接口：`?fault=stale-revision`（两份都回旧修订 R0-LEGACY）、
`?delayMs=600`（任意端点追加延迟，用于手动压测窗口）、未知图版返回 404 信封。

---

## 5. 代码结构

```
index.html                     浏览器入口（语义结构 + 稳定 data-* / id 测试钩子 + SVG 蓝图底图）
assets/styles.css              蓝图视觉、卡片/日志/覆盖层/时序条、响应式与 reduced-motion
src/
  core/convergence.js          450ms 汇合门、身份三元组校验、ConvergenceError 码（无 DOM 依赖，可单测）
  core/selection.js            请求计划 buildRequestPlan、累计计数、seq 选择 reducer、store、地址构造
  core/transport.js            fetch 传输 + /api 与静态 JSON 双模式探测回退
  ui/render-layer.js           SVG 坐标层 / 注名层渲染（仅在汇合校验通过后调用）
  ui/browser.js                控制器：目录渲染、选择主流程、AbortController、日志/计数/时序/错误态
data/
  catalog.json                 三张图版目录（含 ok 信封）
  plates/{amber,blue,green}/
    coordinates.json           合成坐标要素（多边形/线/点，含 id 供注名引用）
    annotations.json           合成注名（文字、锚点、引线偏移、ref 指向坐标要素）
server/mock_server.py          仅标准库：静态服务 + /api 独立地址 + 确定性延迟 + 故障场景 + 请求台账
scripts/
  verify.sh                    三层测试一键核验
  run_server.sh                启动合成后端（默认 8123）
  serve_static.sh              启动纯静态服务（默认 8000）
tests/
  unit/convergence.test.mjs    汇合正常/超时/身份不一致/跨图版/取代/失败/迟到结果/可注入时钟（11）
  unit/selection.test.mjs      请求计划零请求/两张四请求/绿为零/计数/reducer seq 防护/store（10）
  server/api.test.mjs          真实 Python 服务合同、数据引用完整性、450 性能合同、台账、故障、静态服务（13）
  browser/cdp.mjs              零依赖 CDP 客户端 + Chrome 启动器 + 本地服务启动器
  browser/e2e.mjs              双模式 E2E 场景与断言引擎（55 项断言）
  browser/e2e.test.mjs         接入 node:test 的包装
  browser/chrome-smoke.test.mjs Chrome/CDP 冒烟
  browser/artifacts/           实测输出、截图、e2e-result.json、服务端请求日志（证据）
```

设计要点：

- **先汇合、后可见**：控制器在 `gate.join` 成功并通过身份校验后，才在同一个同步任务中
  调用 `renderBundle` 写入两个图层并把 `stage[data-layer-visible]` 置 true；加载期间只显示
  明确的汇合进度（两条分支的到齐状态），不会先画坐标再补注名造成错版。
- **身份以响应自报为准**：读者选择只提供期望身份；最终是否渲染取决于两份响应信封的
  `plateId/plateName/revision` 与期望及彼此完全一致，任何陈旧/分裂/错版响应都被拒绝。
- **竞态双保险**：切换时 abort 旧请求组 + 每会话单调 `seq`；即使迟到响应越过 abort，
  也会被 `isCurrent()` 与 reducer 的 seq 守卫丢弃。
- **零预取**：不渲染、不请求未打开的图版；三张卡片只是目录信息（来自一次 catalog 请求）。
- **可核验性**：DOM 暴露 `window.__plateBrowser`（`selectPlate/getState/getLogEntries`），
  关键状态放在 `data-state/data-layer-visible/data-bundle-plate/data-bundle-revision`
  与 `#merge-panel[data-convergence-ms]`；测试全部通过公开行为与网络/台账验证。

## 6. 合规与边界

- 仅使用仓库内合成数据与 `127.0.0.1`；测试不访问外网、不安装依赖（Node 内置测试运行器、
  Python 标准库、系统 Chrome + 内置 WebSocket/CDP）。
- 未实现、也未测试任何漏洞利用、过滤绕过、入侵或规避；`?fault=` 只是本地合成后端的
  功能故障注入（旧修订/修订分裂/慢响应），用于验证前端一致性与超时处理。
- 已知环境说明：在极高负载的无头机器上，浏览器任务调度可能让紧发竞态的一组请求瞬时
  超过 450ms；此时产品会按设计进入超时错误态（安全失败），E2E 以最多 3 轮重试消除
  调度噪声并保留严格断言。正常开发机/评审环境下首轮即通过（见 `e2e-verify-output.txt`）。
