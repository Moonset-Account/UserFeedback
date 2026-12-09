# 校版页模块工作线程 · 代码分割与冷访问预算核验

纯前端实现，无第三方依赖、无构建步骤。所有数据均为本地合成输入，服务只绑定
`127.0.0.1`，不访问任何外部目标、不读取凭据、不上传任何数据。

## 题面规则到实现的对应

| 题面要素 | 实现位置 |
| --- | --- |
| 轮廓 / 色阶 / 网版三种模式，各有模块工作线程 | `src/workers/lazy-worker.mjs`（按模式各起一个全新 `new Worker(url, { type: 'module' })`，编排见 `src/core/controller.mjs`） |
| 轮廓正文 1 KiB、色阶 2 KiB、网版 4 KiB | `src/modes/contour.mjs` / `tone.mjs` / `screen.mjs`，由 `tools/generate-modes.mjs` 精确补齐到 1024 / 2048 / 4096 字节 |
| 每个线程为 24–37 个输入返回当前模式自己的标识 | 线程内校验输入数量区间，逐条输出 `{ mode, marker: "CONTOUR#1" 等, handledBy }` |
| 两个全新线程各拉走三套脚本共 14 KiB（反模式） | `src/workers/eager-worker.mjs` 顶层静态导入三套脚本，仅作对照 |
| 冷访问只开轮廓+网版，线程收到的脚本正文 ≤ 5 KiB | 懒线程动态 `import('../modes/<本模式>.mjs')`，实测严格等于 1024+4096=5120 B |
| 冷访问只开色阶+网版 ≤ 6 KiB | 实测严格等于 2048+4096=6144 B |
| 未打开模式不能拖慢首次响应 | 未打开模式不出现在任何线程的 `import()` 中，Resource Timing 条目数为 0 |

核心机制：懒线程顶层**不**静态导入任何 `modes/*`，首个任务到达时才动态
`import()` 本模式脚本（原生 ESM 代码分割）。每次运行给模块 URL 附加随机冷访问令牌
（`?cold=<runId>`），保证浏览器发起真实抓取、`transferSize` 可用于核验冷访问。

## 目录结构

```
src/
  index.html               校版页核验台入口
  styles/page.css
  ui/app.mjs               页面交互与结果渲染
  core/scenario.mjs        同构规则：模式体量、24–37 边界、预算与资源汇总
  core/controller.mjs      主线程编排：每模式一个全新模块线程
  workers/lazy-worker.mjs  懒加载线程（动态 import，正式方案）
  workers/eager-worker.mjs 急加载线程（静态全量导入，反模式对照）
  modes/*.mjs              1/2/4 KiB 三套处理脚本（生成器产物）
tests/
  browser/harness.html          浏览器自动化测试页（真实 Worker + Resource Timing）
  browser/suite.mjs             11 项浏览器测试
  node/static.test.mjs          体量/边界/源码结构静态核验
  node/worker.test.mjs          worker_threads 驱动同一份线程源码的功能测试
  node/orchestration.test.mjs   多线程编排端到端（两次题面冷访问场景）
  node/http.test.mjs            临时 localhost 服务的真实 fetch 集成核验
tools/
  generate-modes.mjs       精确字节数脚本生成器
  static-server.mjs        零依赖 localhost 静态服务器
```

## 运行方式

### 1. 生成三套模式脚本（已随仓库提供，修改后重新生成）

```bash
node tools/generate-modes.mjs
```

### 2. 启动本地静态服务（二选一）

```bash
node tools/static-server.mjs          # http://127.0.0.1:8127/
# 或
python3 -m http.server 8127 --bind 127.0.0.1
```

浏览器打开：

- 校版页核验台：<http://127.0.0.1:8127/src/index.html>
- 浏览器自动化测试页：<http://127.0.0.1:8127/tests/browser/harness.html>

> 模块工作线程要求 `http(s)` 协议，不能用 `file://` 直接打开。

### 3. Node 端测试（不需要浏览器）

```bash
npm test          # 等价于 node --test tests/node/
```

## 核验说明（真实测试，非模拟）

### Node 端（`npm test`，当前 32 项全部通过）

- 三个模式脚本文件大小严格为 1024 / 2048 / 4096 字节，生成器重复运行体量幂等；
- 24、37 边界接受；23、38、非整数、空值等拒绝；空/未知/重复模式列表拒绝；
- 预算自洽：1+4=5 KiB、2+4=6 KiB、全套 7 KiB；反模式两线程 14 KiB；
- 源码结构断言：懒线程无任何 `modes/*` 静态导入、只有动态 `import()`；急线程静态导入全部三套；
- 用 `node:worker_threads` 以 module 模式驱动**同一份** `lazy-worker.mjs` /
  `eager-worker.mjs`，验证 24/37 输入下每条输出的模式标识，以及超界输入被线程拒绝；
- 端到端编排：模拟浏览器 controller「每模式一个全新线程」，覆盖轮廓+网版（5 KiB）、
  色阶+网版（6 KiB）两次题面冷访问，以及三模式标识互斥；
- HTTP 集成：临时 `127.0.0.1` 服务 + 真实 `fetch`，核验入口页 MIME、模式脚本
  content-length、冷访问查询串、404/403 路径，并扫描全仓确认无外部主机引用、无第三方依赖。

### 浏览器端（harness 页面，11 项）

- T1 轮廓+网版、24 输入（下边界）：实际抓取正文恰为 5120 B，未开色阶零抓取；
- T2 色阶+网版、37 输入（上边界）：实际抓取正文恰为 6144 B，未开轮廓零抓取；
- T3 两次题面冷访问中未打开模式 Resource Timing 条目为 0，且冷抓取 `transferSize > 0`；
- T4 三模式各自线程输出互斥标识（`CONTOUR#n` / `TONE#n` / `SCREEN#n`）；
- T5/T6 输入数量与模式选择的边界及错误路径；
- T7 全新线程 + 冷令牌：同模式两次冷访问各自独立抓取；
- T8 单模式体量 1 KiB / 4 KiB；
- T9 反模式复现：eager 两线程各拉三套共 14336 B（14 KiB），超出 5 KiB 预算；
- T10 预算表与脚本体量自洽；
- T11 Resource Timing 的 encoded/decoded 正文大小与 1/2/4 KiB 逐一吻合。

测试结果同时挂在 `window.__TEST_RESULT__`，可在 DevTools 控制台进一步检查。

## 边界条件清单

- 输入数量：24（下边界）、37（上边界）、23/38（越界）、非整数、空值；
- 模式选择：空列表、未知模式、重复模式、单模式、双模式、全模式；
- 线程语义：同线程连续任务的模块复用、全新线程不复用、冷访问令牌防缓存；
- 资源语义：未打开模式零请求、eager 全量请求的反模式对照。

## 不在范围内的内容

本工程只做前端功能与性能核验，不包含、也不测试任何漏洞利用、过滤绕过、
入侵或检测规避逻辑；没有外部网络请求，没有任何凭据读取或数据上传。
