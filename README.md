# 灰度多版本同名脚本 · 错误卡原始行列还原台

实现飞书原始题面（原文照录见 [`PROBLEM.md`](./PROBLEM.md)）：

> 灰度期间两代脚本具有相同的文件名，不同版本在相同生成位置附近产生的诊断会交错抵达。只涉及两个发布版本的32条错误卡，内部定位资料却被完整读取了32次。内部错误卡必须恢复各自发布版本的原始行列，不能把迟到记录挂到当前版本。32条诊断轮流属于两版，每版完整定位资料最多读取一次；切换到第三个发布版本再交错回放也要成立。

这是一个**零依赖、纯本地、纯前端**的可运行实现：真实的 Source Map v3 解析器 + 按发布版本键控的定位资料缓存 + 交错回放引擎 + 浏览器控制台界面 + Node/浏览器同一套真实测试 + 一键核验脚本。所有数据均为随题合成样例，只通过 `127.0.0.1` 本地静态服务访问，不联网、不安装依赖、不访问外部目标、不读取凭据、不上传任何数据。

---

## 1. 核心结论：事故根因与修复

| 事故现象 | 根因 | 本实现的修复 |
| --- | --- | --- |
| 32 张卡把内部定位资料完整读了 32 次 | 每张错误卡都重新加载/解析 Source Map，没有版本级缓存 | [`src/core/location-cache.js`](./src/core/location-cache.js) 以 `releaseId` 为键缓存 `SourceMapConsumer`；成功后每版只完整读取一次 |
| 迟到记录被挂到“当前版本” | 解析时读取全局“控制台当前版本”单例地图；同名 `bundle.js` 还会造成按文件名缓存串版 | [`src/core/enrich.js`](./src/core/enrich.js) 的 `enrichCard` **只认诊断记录自身的 `card.releaseId`**；当前版本选择器不进入正确管线 |
| 同一生成位置两版坐标相同/相近却应回到不同原始行列 | 两代脚本同名、生成布局不同，地图不可共用 | 三套合成地图对同一组生成坐标给出不同的 `source:line:column`（见 `data/maps/v{1,2,3}/`） |
| 并发交错时同一版本可能被重复加载 | 缓存未做 in-flight 去重 | 同一 `releaseId` 的并发 `get` 共享同一个 Promise（32 卡同时触发也只发一次读取） |
| 第三个版本回放也要成立 | 硬编码两版槽位 | 缓存/登记表是任意版本集合；场景 B 为 v1/v2/v3 三版交错 32 卡，各读一次 |

界面中的「旧逻辑对照」模式用 [`LegacyCurrentVersionResolver`](./src/core/enrich.js) 忠实复现事故：按当前版本取图、每卡完整重读。测试与浏览器自检用它做**差分对照**：同一批 32 卡，旧逻辑读取 32 次且出现 16 张串版，正确管线读取 2（三版场景为 3）次且 32 张全部与合成真值一致。

## 2. 目录结构

```
workspace/
├── index.html                     # 浏览器入口（应用挂载 + ?autorun / ?verify=all 模式）
├── PROBLEM.md                     # 飞书原始题面原文照录
├── README.md                      # 本文件：运行与核验说明
├── package.json                   # 脚本：test / build:fixtures / serve / verify（无依赖）
├── src/
│   ├── styles.css                 # 控制台样式（无外部字体/图片）
│   └── core/
│       ├── vlq.js                 # VLQ Base64 编解码（Source Map 基础）
│       ├── source-map.js          # Source Map v3 解析 + 二分定位（1-based 对外坐标）
│       ├── location-cache.js      # releaseId 键控缓存 + in-flight 去重 + 读取计数
│       └── enrich.js              # enrichCard / replayBatch / LegacyCurrentVersionResolver / 统计
│   └── ui/
│       └── app.js                 # 界面控制器（mountApp，可被浏览器测试复用）
├── data/                          # 随题合成样例（可由脚本确定性再生成）
│   ├── releases.json              # v1 / v2 / v3 / bad-map 登记（均声明 fileName=bundle.js）
│   ├── diagnostics-alternating.json  # 场景 A：32 卡 v1↔v2 严格交替（含 expected 真值）
│   ├── diagnostics-threeway.json     # 场景 B：32 卡 v1/v2/v3 交错（11/11/10）
│   ├── diagnostics-edge.json         # 场景 C：6 张边界卡
│   ├── maps/v1|v2|v3/bundle.js.map   # 三套真实 Source Map v3（VLQ mappings + sourcesContent）
│   ├── maps/bad/bundle.js.map        # 损坏地图（非法 VLQ）
│   └── bundles/v1|v2|v3/bundle.js    # 三个同名生成脚本样例（热点行带列锚点）
├── scripts/
│   ├── build-fixtures.mjs         # 确定性生成全部 data/（无随机、无网络）
│   ├── serve.mjs                  # 零依赖静态服务器，仅绑定 127.0.0.1
│   └── verify.mjs                 # 一键核验：Node 测试 + HTTP 取件 + 无头 Chrome
└── tests/
    ├── harness.js                 # 极小断言/用例套件（Node 与浏览器共用）
    ├── core-cases.js              # 全部核心用例（同一套，双端执行）
    ├── run-tests.mjs              # Node 入口（先刷新样例，再跑核心用例 + 静态防御检查）
    └── browser-tests.html         # 浏览器测试页（核心用例 + 真实 DOM/UI 用例）
```

## 3. 运行环境

- 浏览器：任意现代浏览器（Chrome/Edge/Safari/Firefox），无需构建。
- Node.js **>= 16**（仅用于运行测试、生成样例、本地静态服务与核验脚本；不安装任何 npm 依赖）。
- 可选：Python 3（用 `python3 -m http.server` 托管也可以）。
- 可选：本机 Chrome/Chromium（`npm run verify` 会自动调用无头模式做真实浏览器核验；找不到则跳过浏览器步骤并明确提示）。

## 4. 启动浏览器入口（本地 HTTP 静态服务）

在本目录（`workspace/`）下任选一种：

```bash
# 方式一：自带零依赖 Node 静态服务器（默认 8123，仅监听 127.0.0.1）
npm run serve
# 然后浏览器打开：
#   http://127.0.0.1:8123/
# 浏览器测试页：
#   http://127.0.0.1:8123/tests/browser-tests.html
```

```bash
# 方式二：Python 静态服务
python3 -m http.server 8123 --bind 127.0.0.1
# 打开 http://127.0.0.1:8123/
```

> 直接双击 `index.html`（`file://`）也能打开界面骨架，但 ES Module 与 `fetch` 样例在部分浏览器下会被本地策略拦截；**请使用上面的 HTTP 方式**，这也是题面要求的核验入口。

可选：重新确定性生成合成数据（仓库已附带生成结果，通常无需执行）：

```bash
npm run build:fixtures
```

### 页面操作与看点

1. 场景选择：
   - **A · 两版交替 32 卡**：32 张卡按 `ERR-A-0001(v1)、0002(v2)…` 严格轮流；每对卡共享同一生成坐标（如 `bundle.js:12:3`），但分别还原到 `src/checkout.js:13:10`（v1）与 `src/checkout.js:6:17`（v2）。
   - **B · 三版交错 32 卡**：按 v1/v2/v3 循环；默认在回放过半时自动把“当前发布版本”切到 **v3**。三元组首组同一生成位置分别回到 `src/checkout.js:13:10`、`src/checkout.js:6:17`、`src/order/checkout.ts:12:17`。
   - **C · 边界样例 6 卡**：未知版本 `vX-unknown`、无映射行（第 7 行）、非法坐标（line=0）、损坏地图（`maps/bad`）、超范围行（line=999）、一张正常卡。
2. 实现模式切换到 **旧逻辑对照** 再回放 A：统计条“定位资料完整读取次数”变为 **32**，卡片流出现 16 张红色“串版/错行列”行；事件日志逐条记录每次读取与版本切换。
3. 右侧「版本定位资料缓存」实时显示每个 `releaseId` 的完整读取次数与缓存状态；「事件日志」可看到 `map-read #1 …` 只在每个版本首次出现一次，以及“当前版本切换不影响正确管线”的说明。
4. 自动化演示 URL：
   - `http://127.0.0.1:8123/?autorun=alternating&fast=1`：打开即快速跑完场景 A（适合截图/检查）。
   - `http://127.0.0.1:8123/index.html?verify=all`：顺序执行 4 组浏览器自检并在页面底部输出 JSON 报告（`data-status="passed"`），标题变为 `VERIFY_PASSED`。

## 5. 测试与核验

### 5.1 Node 测试（正常 + 边界 + 性能 + 静态防御）

```bash
npm test
# 等价于 node tests/run-tests.mjs
```

运行器会先调用 `scripts/build-fixtures.mjs` 刷新 `data/`（保证测试针对“生成器→落盘样例”同一真相），然后执行 `tests/core-cases.js` 的 20 个核心用例并追加 4 个 Node 专属检查（静态防御 ×2、产物齐备、地图真实性）。预期结尾：

```
合计 24 项：通过 24，失败 0
```

（用例数量以当前文件为准；失败时进程退出码为 1。浏览器测试页在此之外再挂载 5 个真实 DOM/UI 用例，共 25 项。）

### 5.2 浏览器真实测试（同一套用例 + 真实 DOM）

先启动静态服务，再打开：

```
http://127.0.0.1:8123/tests/browser-tests.html
```

页面在真实浏览器中：

- 运行与 Node **完全相同**的 `tests/core-cases.js`（通过 `fetch` 读取 HTTP 上的合成地图/诊断）；
- 挂载真实的 `src/ui/app.js`，编程式跑 A/B/旧逻辑/边界四组回放并断言 DOM 行数、样式类、统计数字、读取芯片、事件日志与具体坐标文本；
- 结束后深色报告框显示 `PASS/FAIL` 明细，`<pre id="summary" data-status="passed">`，`document.title = BROWSER_TESTS_PASSED`。

### 5.3 一键端到端核验（推荐）

```bash
npm run verify
# 等价于 node scripts/verify.mjs
```

该脚本会：

1. 运行 Node 测试套件；
2. 在 `127.0.0.1` 随机端口启动静态服务器；
3. 用真实 HTTP 请求校验 `/`、`index.html`、核心 JS、`tests/browser-tests.html`、`releases.json`、三套诊断与四张地图的状态码、MIME 与关键内容，并验证编码路径穿越被拒；
4. 若找到 Chrome/Chromium，以无头模式 `--dump-dom --virtual-time-budget` 分别抓取 `tests/browser-tests.html` 与 `index.html?verify=all` 的完成标记（首次预算不足会自动用 45s 预算重试一次）；
5. 打印 `RESULT: PASS — …` 并以退出码 0/1 表达结论。

也可以指定 Chrome：`CHROME_BIN=/path/to/Chrome npm run verify`。

### 5.4 手动 HTTP 抽查（curl）

```bash
npm run serve &
curl -s -o /dev/null -w "%{http_code} %{content_type}\n" http://127.0.0.1:8123/
curl -s http://127.0.0.1:8123/data/diagnostics-alternating.json | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const j=JSON.parse(s);console.log(j.cards.length, j.cards[0].releaseId, j.cards[1].releaseId)})"
# 期望输出：32 v1 v2
curl -s http://127.0.0.1:8123/data/maps/v3/bundle.js.map | node -e "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>{const m=JSON.parse(s);console.log(m.version,m.file,m.sources[0])})"
# 期望输出：3 bundle.js src/order/checkout.ts
```

## 6. 测试覆盖与题面验收点对照

| 题面/约束 | 自动化断言位置 |
| --- | --- |
| VLQ/Source Map 解析正确（含手写独立地图，不依赖生成器自证） | `core-cases.js`「VLQ」「Source Map」6 组用例 |
| 32 卡严格交替 v1/v2、id 唯一、成对共享生成坐标 | 「场景 A」用例 |
| 每张卡恢复**自身版本**原始行列（32/32 对照 `expected` 真值） | 「核心 A」用例，含锚点 `A0→src/checkout.js:13:10`、`A1→…:6:17` |
| 每版完整定位资料最多读取一次（32 卡并发 + 延迟加载器强制重叠 + in-flight 去重） | 「核心 A」断言加载器调用 `v1×1、v2×1`、`successfulReads=2` |
| 交错回放回调顺序与结果顺序 | 「回放引擎」用例 |
| 迟到/切换当前版本不串版；旧逻辑对照必然复现 16 张串版、32 次读取 | 「对照旧逻辑」3 组用例（固定 v1、半程切 v2、三版强制 v3） |
| 第三版本交错回放成立（32 卡 11/11/10，三版各读一次，三元组三坐标） | 「核心 B」用例 + 浏览器 UI B 用例 + `?verify=all` 第 2 项 |
| 边界：未知版本/无映射/非法坐标/损坏地图/超范围/失败重试/缓存隔离 | 「边界场景」「缓存韧性」「缓存键隔离」用例 |
| 性能：3000 张两版交错卡 < 2s 且地图仍只读 2 次 | 「性能」用例（阈值宽松，针对本机） |
| 防御性数据最小化：src 与入口无任何外部 URL、无 beacon/WebSocket/XHR；fetch 全走相对 `data/`；未涉及版本地图不预读 | `run-tests.mjs` 静态检查 + 「核心 A」`!stats.perRelease.v3` |
| 真实浏览器 DOM/统计/日志/坐标渲染 | `tests/browser-tests.html` 中 4 个 UI 用例；`scripts/verify.mjs` 无头 Chrome 双页抓取 |
| HTTP 静态服务可用、MIME/内容/路径穿越防护 | `scripts/verify.mjs` 步骤 3 |

## 7. 坐标与地图约定（便于二次开发）

- 诊断卡 `generated.line/column` 与对外结果 `original.line/column` 均为 **1-based**（与错误栈展示一致）；Source Map 内部 mappings 为 0-based，解析器在边界处转换。
- 定位规则：在目标生成行取 `generatedColumn(0-based) <= 目标列-1` 的最后一个段（标准“最近前导段”），二分查找；目标列早于首段或该行无段时返回 `null`，上层降级为 `unmapped`。
- 三套地图由 `scripts/build-fixtures.mjs` 用同一套 VLQ 编码器生成，mappings 中包含跨生成行保持的原始行/列增量状态与负增量（行首锚段回到列 0），不是简单的单段假地图。
- 浏览器加载器注入点：`LocationMapCache({ loadMap: (release) => fetchJson(release.mapPath) })`；Node 测试注入 `fs` 读取。核心模块不依赖 DOM，可直接在两种运行时复用。

## 8. 安全与范围说明

- 本任务只做**本地前端功能、性能与防御性数据最小化验证**：所有输入是仓库内合成 JSON/Source Map，所有网络访问仅限 `127.0.0.1` 本地静态服务。
- 不包含、也不尝试任何漏洞利用、过滤绕过、入侵或规避技术；`LegacyCurrentVersionResolver` 仅是为了在本地差分测试中复现题面描述的错误行为，用于证明修复有效。
- 不读取任何凭据/环境密钥，不发起外部请求，不上传数据；`scripts/serve.mjs` 只绑定 loopback 并做路径穿越校验。
- 若在受限环境中无法运行 Bash/Chrome，可直接阅读 `tests/core-cases.js` 与 `tests/browser-tests.html` 中的断言作为核验清单，并在具备 Node/浏览器的环境执行上述命令；`npm run verify` 的设计目标是在干净环境中一键给出可审计的 PASS/FAIL。
