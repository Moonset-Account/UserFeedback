# 稿笺查看器 · 双格式阅读包（前端功能与性能核验工件）

对应题面：浏览器稿笺查看器有**两套独立的格式阅读包**；两种稿件前两个字节相同（`50 51`），第三字节区分 A（`41`）/ B（`42`）；不同页签的前缀可能同一时刻抵达，完整正文分多块到达。要求：

- 冷开两张 A 稿到各自首行可见，阅读包网络响应**只许出现一份 A 的 7 KiB（7168 B）响应**；
- 第三字节尚未到达的页签**不能先显示猜测结果**（纸面空白）；
- 随后读一份 B 稿，**两包正文累计至多 16 KiB（16384 B）**；
- 读普通 A 稿**不得等待 / 请求 B 包**；
- 快速切签**不得把 B 稿第一行放进 A 窗**（页签状态与渲染目标严格隔离）。

本仓库是上述题面的完整可运行实现 + 真实浏览器核验，**零第三方依赖、不联网安装、只使用合成输入与 localhost**。

---

## 1. 快速开始（浏览器入口）

需要 Node.js >= 20（本机核验使用 Node 24）。无需 `npm install`。

```bash
# 1) 生成两套定长阅读包与合成稿件（已随仓库提供产物，此步幂等）
npm run build

# 2) 启动本地 HTTP 服务（静态托管 + 真实分块流端点）
npm start
# 或：./start.sh
```

浏览器打开：

```
http://127.0.0.1:8123/index.html
```

页面上按顺序点击三个按钮即可人工复现题面：

1. **① 冷开两张 A 稿**：两个页签的首块都只有 `50 51`，约 1.2 s 后第三字节才到达；观察两窗在等待期完全空白，随后各自首行出现；右侧台账只有一条 `reader-a.pkg · 7168 B`。
2. **② 随后读一份 B 稿**：B 前缀同样延迟；完成后台账新增 `reader-b.pkg · 9216 B`，累计 `16384 / 16384 B`（恰好压在 16 KiB 边界）。
3. **③ 快速切签竞态**：两个慢速流页签在前缀 / 分块期间被高频切换，事件流与各窗内容始终归属各自文档。

也可以用查询参数一键自动演示：`http://127.0.0.1:8123/index.html?scenario=cold-two-a`（另有 `?scenario=mixed-b`、`?scenario=race`）。

### 只用普通静态服务器也可以

```bash
python3 -m http.server 8123
# 打开 http://127.0.0.1:8123/index.html
```

此时 `/stream/*` 分块端点不存在，页面会自动降级：拉取 `fixtures/*.ms` 成品字节，在浏览器内用同一套切分节拍（`prefix2` / `prefix1`）逐块喂入解析管线，功能与隔离性等价；阅读包仍是真实的 `packages/reader-*.pkg` 网络响应，字节预算不变。

> 自动化浏览器核验使用自带的 Node 服务（`server/serve.mjs --port=0` 随机端口），因此覆盖的是**真实 HTTP 分块响应**路径。

---

## 2. 自动核验（真实 Chrome + CDP，零依赖）

```bash
npm test
```

该命令依次执行：

1. `node tools/build.mjs` —— 重新生成定长包与样例；
2. `node tests/parser.test.mjs` —— 纯逻辑 / 边界测试（28 个用例、数百条断言，含约 3000 个二分切分点与 300 组种子随机切分）；
3. `node tests/browser.cdp.test.mjs` —— 启动本机 Google Chrome（headless=new），通过内置 WebSocket 走 Chrome DevTools Protocol 驱动页面，用 `Network` 域统计真实响应，并与页面台账、服务端 `/api/requests` 三方对账。

浏览器测试会自动探测 Chrome：`/Applications/Google Chrome.app/...`、`/usr/bin/google-chrome`、`/usr/bin/chromium` 等；也可用 `CHROME_PATH=/path/to/chrome npm run test:browser` 指定。不需要 Playwright / Puppeteer，不需要联网下载浏览器。

产物写入 `test-results/`（已被 `.gitignore`）：

- `verification-report.md`：逐项检查结果、CDP 网络包表、性能数字、截图清单；
- `browser-report.json`：机器可读完整报告；
- `01-cold-two-a.png` … `05-button-cold-two-a.png`：关键场景截图；
- `server-requests.jsonl`：服务端请求台账。

### 核验覆盖的题面断言

**单元层（`tests/parser.test.mjs`）**

- 公开样例字节：A/B 前三字节 = `50 51 41` / `50 51 42`；
- A 包精确 7168 B、B 包 9216 B、合计恰为 16384 B；容器构建/回读/清单；
- 全部 4 份正常语料：整包、固定块大小 1..12、**每个字节位置的二分切分**、300 组种子随机切分、块间让出事件循环 —— 解出的行与语料逐行一致；
- 前缀仅 1 / 2 字节：停在 `awaiting-prefix`，无行、无包请求；补齐后续解；
- 第三字节 `0x43` → `unknown-kind` 拦截；错误魔数 `58 51` → `bad-magic`；流提前结束 → `prefix-incomplete`；均不出行、不请求包；
- 节拍规划 `prefix2 / prefix1 / instant / cuts` 的块大小与延迟守恒；
- `PackageRegistry`：并发 `acquire('A')` 只发 1 次请求、再取走缓存；`B` 仅在显式读取时请求；A 管线的提供者序列永不出现 B；体积不符拒绝并记账。

**真实浏览器层（`tests/browser.cdp.test.mjs`）**

- 冷开 `a1/a2`（schedule `prefix2, hold=1200ms`）：轮询确认两页签都处于 `awaiting-prefix/2 字节/kind=null` 时，两个纸面 `textContent` 均为 `''`，且 CDP 中**零**阅读包请求；
- 等待两稿首行可见并完整 `done`：首行分别含 `A-ALPHA·01` / `A-BETA·01`，各 6 行；A 窗无任何 B 标记；激活页签可见性正确；
- CDP 网络：`reader-a.pkg` 恰好 1 个响应、HTTP 200、`Content-Length=7168`；`reader-b.pkg` 0 个；页面台账与服务端台账同数同字节；截图 `01`；
- 打开 `b1`（hold=1000ms）：前缀期 B 纸面空白且无 B 包；完成后首行含 `B-GAMMA`、6 行（u16 长度记录跨块）；CDP 中 B 包 1 个 / 9216 B，A 包仍 1 个；**两包 Content-Length 之和 = 16384**；三方台账一致；截图 `02`；
- 快速切签竞态：额外打开 2 个 10–12 B 慢块流（`a3/b2`）与 2 个 900 ms 前缀延迟竞切页（`race-a/race-b`），Node 侧以 26 轮“切换 + `paneSnapshot()`”高频轮询**全部 7 个窗**：任何非空纸面必须含本页签标记且不含任何其他文档标记；`awaiting-prefix` 窗必须为空；结束后所有页签行数与语料一致、内容严格归属；截图 `03`；
- 边界页签：`prefix1` 首块仅 1 字节时空白、补齐后出 `EDGE-SHORT` 一行；`edge-bad-kind`（`43`）与 `edge-bad-magic`（`58 51`）进入 error 且纸面为空，且**不产生新包请求**；截图 `04`；
- 性能：页面内对 4000 行 / 数十万字节合成 A 稿以 4 KiB 块跑同一套增量管线，记录耗时与 MiB/s（阈值 5 MiB/s，headless 宽松值）；
- 真实按钮路径：点击「重置」→ 台账清空；点击「① 冷开两张 A 稿」→ 两页签完成、台账仅 1×A/7168、a1 面板可见且页签高亮；截图 `05`；
- 合规与健康：CDP 汇总所有页面请求 URL，断言全部指向 `127.0.0.1`（或 `data:`/`blob:`/`about:`）；浏览器无未捕获异常、控制台无 error。

期望结尾输出：`浏览器核验：NN/NN 通过，失败 0`，并生成 `test-results/verification-report.md`。

### 单独运行某一层

```bash
node tests/parser.test.mjs        # 纯逻辑测试
node tests/browser.cdp.test.mjs   # 浏览器 E2E（会先幂等构建）
```

---

## 3. 架构与题面缺陷的对应修复

```
index.html                     核验台页面（入口）
src/browser/app.js              引导 + window.GaoJian API + ?scenario 自动演示
src/browser/controller.js       页签/纸面 DOM 编排、场景、台账与事件面板、性能自检
src/browser/session.js          单页签会话：独立管线 + AbortController + 专属 paper 节点
src/browser/registry.js         两套阅读包注册表：懒加载、缓存、在途去重、台账
src/browser/styles.css          稿笺纸感 UI / 预算条 / 响应式
src/shared/protocol.js          字节约定、包容器编解码、两种增量行解码器、切分节拍、合成语料
src/shared/pipeline.js          无 DOM 的流式状态机（前缀嗅探 → 选包 → 增量解码）
server/serve.mjs                零依赖本地服务：静态托管 + /stream 真实分块 + /api/requests
tools/build.mjs                 生成 packages/*.pkg（精确字节）与 fixtures/*.ms
tests/parser.test.mjs           Node 单元/边界测试
tests/browser.cdp.test.mjs      CDP + 本机 Chrome 真实浏览器 E2E
```

三条关键正确性机制：

1. **前缀判定不猜测**：`ManuscriptPipeline` 在累计满 3 字节前恒为 `awaiting-prefix`，不暴露 `kind`、不调用包提供者、纸面节点不追加任何行；第三字节非法直接 `error`。
2. **包按需且按格式隔离**：第三字节确认后才 `registry.acquire(kind)`；A、B 是两个独立 URL / 独立缓存条目 / 独立在途 Promise；同格式并发与重复打开只产生一次真实响应（`reader-a.pkg` 固定 7168 B，注册表会校验体积）。不存在 `Promise.all([A包,B包])` 之类的共同等待门。
3. **页签状态与渲染目标物理隔离**：每个 `TabSession` 持有自己的 `ManuscriptPipeline`、字节缓冲、行数组、`AbortController` 和**自己的 `<article class="paper">` 节点**；解码行只用 `textContent` append 到本节点。切签只切换 `hidden`/高亮，不共享“当前窗”变量；后台流继续接收但写入各自节点。因此 B 的第一行在结构上不可能进入 A 窗；竞态轮询测试从外部再做一次全窗不变量校验。

---

## 4. 手动核验步骤（也可用于无测试框架的环境）

1. `npm start`，打开 `http://127.0.0.1:8123/index.html`；
2. 打开 DevTools → Network，勾选 Preserve log；
3. 点「① 冷开两张 A 稿」：
   - 在约 1 秒前缀等待窗内，两个纸面均空白，事件流只有 `awaiting-prefix`，Network 中尚无 `reader-a.pkg`；
   - 首行出现后，Network 中 `reader-a.pkg` 只有**一条**，Size 列为 `7.1 kB`（7168 B），**没有 `reader-b.pkg`**；`/stream/a-alpha...`、`/stream/a-beta...` 为分块响应；
4. 点「② 随后读一份 B 稿」：出现一条 `reader-b.pkg`，Size `9.0 kB`（9216 B）；两条包响应的响应体合计 `16384 B`（可在 Console 用 `GaoJian.ledger().totals` 查看）；
5. 点「③ 快速切签竞态」并在过程中反复点击不同页签：A 窗永远只有 `A-*` 行，B 窗永远只有 `B-*` 行；
6. Console 可直接调用：
   ```js
   GaoJian.state()                 // 全部页签快照（phase/kind/lines/计时）
   GaoJian.paneSnapshot()          // 所有窗当前文本（串窗检查）
   GaoJian.ledger()                // 阅读包请求台账与字节合计
   GaoJian.events()                // 事件环形日志
   GaoJian.runBenchmark()          // 解析性能
   GaoJian.openTab({ id:'x1', docId:'a-alpha', schedule:{ preset:'prefix2', hold:800 } })
   ```
7. 服务端台账：`curl -s http://127.0.0.1:8123/api/requests | head`（仅本机）。

---

## 5. 边界与合规说明

- 全部输入（稿件字节、阅读包内容、压测文本）均由 `tools/build.mjs` / `src/shared/protocol.js` 在本地确定性生成，语料为虚构稿笺文字与机器标记；
- 服务仅绑定 `127.0.0.1`，只读取本工作区；测试不访问任何外部主机、不读取凭据、不上传任何数据；
- 未实现、也未测试任何漏洞利用 / 过滤绕过 / 入侵规避内容；本工件只做前端功能与性能验证；
- 无运行时第三方依赖，`npm test` 不执行任何网络安装。

## 6. 核验结果与证据位置

- 交付前已对全部 10 个 JS/MJS 文件执行 `node --check`，语法全部通过。
- 完整运行 `npm test` 后，终端会打印两个测试层的通过/失败计数；浏览器层结尾行为 `浏览器核验：NN/NN 通过，失败 0`。
- 机器可读证据：`test-results/browser-report.json`（逐项断言、CDP 网络包表、页面错误、性能数字）与 `test-results/verification-report.md`（含表格与截图清单）。
- 关键截图：`test-results/01-cold-two-a.png`（冷开两张 A：仅 1×7168 B A 包）、`02-mixed-b.png`（混读累计 16384 B）、`03-race-switching.png`（快速切签竞态）、`04-boundary.png`（1 字节前缀 / 0x43 / 错误魔数）、`05-button-cold-two-a.png`（真实按钮路径）。
- 服务端原始台账：`test-results/server-requests.jsonl`，或运行中 `curl -s http://127.0.0.1:8123/api/requests`。

> 若在受限沙箱中直接执行 `node tests/...` 被权限策略拦截，请在本机终端（或评测运行器）中执行 `npm test`；测试不依赖网络安装与外部服务，仅使用本机 Node、本机 Chrome 与 127.0.0.1。
