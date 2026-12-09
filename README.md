# 飞书题面实现：双包堆栈定位与公开摘要数据最小化（本地前端防御性验证）

> 本题为**独立空工作区中的原始题面实现**，未改写题面。所有输入均为随题合成样例，
> 全部验证只在本机 `127.0.0.1` 与合成代码上进行；**不联网安装依赖、不访问外部目标、
> 不读取凭据、不上传任何数据**。零第三方运行时依赖（仅用 Node 内置模块与项目内映射核心）。

## 1. 题面（原始诉求）

内部定位包同时装有**生成位置**（source map mappings）和**原始文本**（`sourcesContent`，即内部校准用原文）；
公开客户包只允许看到**单元名称**与**原始行列**。客户下载的样例为 **7057 字节**，
从中可以读出内部校准原文（旧打包方式的泄漏证据）。要求：

1. 两种包都能对**同一条实际浏览器堆栈**给出正确位置；
2. 公开下载的 HTTP 响应里**不得出现校准原文**；
3. 公开摘要**最多 2 KiB（2048 字节）**；
4. 切换不同构建、原始行号改变时，**旧摘要不可沿用**（构建指纹失效）。

## 2. 目录结构

```
workspace/
├─ package.json                 # 脚本入口（无 dependencies）
├─ README.md                    # 本说明
├─ .gitignore
├─ src/
│  ├─ mapping/mapper.js         # 共享映射核心（Node/浏览器通用）：VLQ 编解码、
│  │                             #   V8 堆栈解析、双包映射、buildId 校验、列约定实测
│  ├─ build-a/units/            # 构建 A 合成原始单元（校准核心为旧行号版本，含校准原文）
│  └─ build-b/units/            # 构建 B 合成原始单元（校准原文扩写，同一逻辑帧行号下移）
│     └─ ../shared/             # column-probe.js（列级预言机）、lab-bootstrap.js（捕获引导）
├─ tools/
│  ├─ build.js                  # 确定性构建：bundle + 标准 Source Map v3(VLQ) + 内部包 + 公开摘要
│  ├─ make-leaky-sample.js      # 生成恰好 7057 字节的旧客户泄漏样例（阳性证据夹具）
│  ├─ http-server.js            # 零依赖回环静态服务器
│  ├─ serve.js                  # 静态服务 CLI：node tools/serve.js --port 8123
│  ├─ chrome-util.js            # 定位本机 Chrome + headless --dump-dom
│  ├─ cdp.js                    # 极简 CDP/WebSocket 轮询驱动（浏览器自测首选）
│  ├─ capture-stack.js          # headless Chrome 捕获 A/B 真实浏览器堆栈 → fixtures/
│  ├─ browser-test.js           # headless Chrome 运行 web/selftest.html 并判定
│  ├─ verify-deliverable.js    # 大小/泄密扫描/真实 HTTP 响应体/构建隔离核验
│  └─ run-all.js                # 一键全流程编排
├─ tests/run-tests.js           # 真实测试套件（正常 + 边界 + 双包一致性 + 性能）
├─ web/
│  ├─ index.html + app.js + styles.css   # 浏览器交互入口（构建切换/双包对照/安全面板）
│  ├─ selftest.html + selftest.js        # 浏览器内自测（Chrome 自动执行）
│  └─ capture-a.html / capture-b.html   # 真实堆栈捕获页
├─ fixtures/
│  ├─ customer-sample-7057.json          # 生成的 7057B 泄漏样例（含校准原文，阳性对照）
│  ├─ real-browser-stack.buildA.json/.txt  # capture-stack 生成的 Chrome 真实堆栈
│  └─ real-browser-stack.buildB.json/.txt  # 同上（运行捕获后出现）
└─ dist/                        # build 产物（运行构建后生成）
   ├─ app.buildA.js / app.buildA.js.map
   ├─ app.buildB.js / app.buildB.js.map
   ├─ packages.json             # 两包索引与 buildId
   ├─ internal/location-package.buildA|b.json   # 内部包：mappings + sourcesContent
   └─ public/public-summary.buildA|b.json      # 公开摘要：仅单元名 + 行列行表（≤2048B）
```

## 3. 两个包的边界（实现要点）

- **内部定位包** `dist/internal/location-package.build<X>.json` 就是标准
  [Source Map v3](https://sourcemaps.info/spec.html) 对象：`version:3`、`sources`、
  `sourcesContent`（完整合成校准原文，含独有标记
  `CALIB_ORIGINAL_TEXT_MARKER_a7f3c9e2_7057` 与中文校准段落）、`mappings`（VLQ，
  构建器对每条原始行的每一列生成稠密段，保证列级精确），并带 `buildId/channel` 扩展字段。
- **公开客户摘要** `dist/public/public-summary.build<X>.json` 只有：
  `format:"location-summary/1"`、`buildId`、`channel`、`bundle`、`units[]`（**单元名称**，
  如 `src/units/calibration-core.js`）、`lines[]`（每项
  `[生成行(1-based), 单元索引, 原始行(1-based)]`）。构建变换是**逐行原样拼接、零列偏移**，
  因此原始列可由堆栈列按实测 V8 约定直接换算；摘要内**没有任何源码文本、没有
  `sourcesContent`/`sources` 内容数组**，且构建时强制 `Buffer.byteLength <= 2048`。
  实测体积约 1.3–1.5 KiB（构建报告与测试输出会打印精确字节数）。
- **构建指纹失效**：`buildId = build<X>-<sha256(逻辑名+原文有序序列)[:10]>`。
  构建 B 扩写校准单元后行号下移（校准越界抛出点 A=第 25 行 → B=第 38 行），
  buildId 必然改变。映射入口 `checkBuildMatch` 在坐标查找前校验
  摘要 buildId 与堆栈所属构建（bundle 内嵌 `BUILD_ID`、夹具/页面捕获的 `LocationLab.buildId`、
  堆栈文件名 `app.buildA/B.js` 通道）；不匹配直接返回 `BUILD_MISMATCH`，
  摘要缓存 `createSummaryCache` 也按 buildId 隔离。测试还演示：即使绕过指纹，
  用 A 行表映射 B 堆栈也会得到错误行/无记录——证明失效机制必要。
- **列约定不是猜的**：`mapper.detectColumnConvention()` 在真实 V8（Node 与 Chrome）中
  用一行已知列位置的未定义调用探针实测堆栈列是 1-based 还是 0-based；
  测试与浏览器自测再用 `column-probe.js` 中独有的 `COLUMN_PROBE_TARGET_XYZ`
  token 做端到端字符级预言机（映射列必须精确落在源码 token 首列）。

## 4. 环境要求

- Node.js **≥ 16**（开发机实测 `v16.13.0`；只用内置模块与本仓库代码，`npm install` 无需执行）。
- 可选：本机 Google Chrome / Chromium（macOS 路径会自动探测，也可用环境变量
  `CHROME_BIN=/path/to/chrome` 指定）。没有 Chrome 时，Node 测试套件仍会用
  Node 内置 V8 对**真实执行的构建 bundle** 产生真实堆栈并完成全部映射断言；
  Chrome 捕获/浏览器自测步骤会打印 SKIP（不会伪造夹具）。
- 浏览器：任意现代浏览器（手动入口）；自动化浏览器测试使用本机 Chrome headless。

## 5. 运行方式

### 5.1 一键完整流程（推荐）

```bash
cd <workspace>
node tools/run-all.js
# 或：npm run all
```

顺序：确定性构建 A/B → 生成 7057 字节样例 → headless Chrome 捕获真实堆栈 →
Node 测试套件（自动消费 Chrome 夹具）→ 交付核验（含 HTTP 响应体扫描）→
Chrome 浏览器内自测（CDP 优先、dump-dom 回退）。

### 5.2 分步命令

```bash
node tools/build.js                 # 生成 dist/ 全部产物（含两个包，打印锚点行与摘要字节）
node tools/make-leaky-sample.js     # 生成 fixtures/customer-sample-7057.json（恰好 7057B）
node tests/run-tests.js             # 真实测试套件（会自动重建产物；退出码 0/1）
node tools/verify-deliverable.js    # 交付核验：大小/泄密/HTTP 响应/阳性对照/构建隔离
node tools/serve.js --port 8123     # 启动仅 127.0.0.1 的静态服务（Ctrl+C 停止）
node tools/capture-stack.js         # （可选）Chrome 捕获真实堆栈夹具
node tools/browser-test.js          # （可选）Chrome 跑浏览器内自测
```

也可以用系统自带静态服务器打开入口（任选其一）：

```bash
python3 -m http.server 8123 --bind 127.0.0.1
# 然后打开 http://127.0.0.1:8123/web/index.html
```

### 5.3 浏览器入口

- 交互实验台：<http://127.0.0.1:8123/web/index.html>
  - 切换构建 A/B（页面会动态加载对应真实 bundle 并捕获 `Error.stack`）；
  - 逐帧对照内部包（含原始源码行摘录）与公开摘要（仅单元名+行列），显示双包一致性；
  - ③ 面板演示旧摘要被 `BUILD_MISMATCH` 拒绝与缓存隔离、A→B 行号漂移量化；
  - ④ 面板对**fetch 到的真实 HTTP 响应文本**做 ≤2KiB 与泄密扫描。
- 浏览器内自测页：<http://127.0.0.1:8123/web/selftest.html>
  （`node tools/browser-test.js` 会自动打开并解析结果；结果另存
  `test-results/browser-selftest.json`）。
- 捕获页：`/web/capture-a.html`、`/web/capture-b.html`。

> 必须经 HTTP 打开；直接 `file://` 双击时浏览器会限制 fetch/脚本，页面会显示启动命令提示。

## 6. 测试与核验覆盖（真实正常 + 边界条件）

`node tests/run-tests.js` 包含约 20 个断言组，全部使用真实执行产生的堆栈或确定性合成输入：

- **VLQ/源图**：正负整数与边界值往返；已知零段 `AAAA`；多行 mappings 编解码往返；非法字符抛错。
- **堆栈解析**：标准 V8 `fn (url:l:c)`、无函数名帧、eval 嵌套括号帧；空串/垃圾输入不抛错；通道识别。
- **真实堆栈双包一致性**：测试进程内 `require(dist/app.buildA|B.js)` 并调用
  `LocationLab.captureStack()`，得到 Node V8 真实堆栈（6 个左右 bundle 帧，覆盖
  `CalibrationFault` 构造 → `calibrateCoordinate` → `appendLedgerRecord` →
  `dispatchRequest` → `runLocationDemo` → `captureDemoStack` 全链）；
  同一堆栈分别用内部 VLQ 包与公开行表摘要映射，逐帧断言
  `(unit,line,column)` 完全相等。
- **列级正确性**：`columnProbeCall` 真实 ReferenceError 帧经双包映射后，
  列坐标必须等于从源码独立计算的 `COLUMN_PROBE_TARGET_XYZ` 首列（1-based=10），
  并做字符切片预言机校验；列约定由运行时探针实测。
- **锚点行**：构造帧 `super(message)`、越界抛出 `CALIB_OUT_OF_RANGE`、
  台账/分发/入口/引导各调用行，全部命中从源码动态查找的真实行号。
- **构建切换**：B 的抛出点行号相对 A 平移（25→38）；B 堆栈用 B 双包正确；
  A 摘要/内部包映射 B 堆栈一律 `BUILD_MISMATCH`；缓存按 buildId 隔离；
  绕过指纹的跨构建行表映射被证明得到错误行或 `NO_GENERATED_LINE`。
- **数据最小化**：两个公开摘要字节数 ≤2048 且结构合规；`dist/public` 全目录
  对校准标记、全部中校准段落与源码字面量零命中、无 `sourcesContent`；
  **阳性对照**：7057 字节样例恰好 7057B 且确实含标记/中文原文/`sourcesContent`，
  扫描器必须能命中它（防止检测空转）；内部包按设计含原文。
- **Chrome 夹具（捕获后自动生效）**：`fixtures/real-browser-stack.buildA|B.json`
  中的 headless Chrome 真实堆栈执行同一套双包/列预言机/跨构建隔离断言，
  并比对 Chrome 与 Node 的 V8 列约定一致。
- **边界**：空堆栈、无 `at` 行、帧序号越界、坏摘要格式、`checkBuildMatch` 空对象、
  未知生成行（前置注释行/他文件）、源图无映射段。
- **性能**：2000 次公开摘要映射 + 500 次 VLQ 源图映射在宽松阈值内完成并打印耗时。

`node tools/verify-deliverable.js` 额外启动回环服务，对以下**真实 HTTP 响应体**核验：
`/dist/public/public-summary.buildA|B.json`（200、`body.length ≤ 2048`、无敏感片段）、
`/fixtures/customer-sample-7057.json`（200、恰 7057B、含原文）、
`/dist/internal/location-package.buildA|B.json`（含原文的内部边界）、
`/web/index.html` 与 `/src/mapping/mapper.js` 可达。

成功时末尾打印 `ALL TESTS PASSED` 与 `VERIFY OK`；浏览器自测输出
`BROWSER TESTS PASSED`，`test-results/browser-selftest.json` 含每条断言。

## 7. 安全与合规边界

- 本任务是**防御性数据最小化**验证：实现的是“如何把定位包拆到最小公开数据”与
  “如何核验泄漏/失效”，以及一个静态泄漏证据夹具；**不包含**任何漏洞利用、
  过滤绕过、入侵或规避技术。
- 源码映射仅使用本仓库 `src/` 下随题合成样例与构建产物；不获取、不引用任何外部 source map。
- 服务器只绑定 `127.0.0.1`，带路径穿越防护与 `Cache-Control: no-store`；
  Chrome 自动化参数关闭后台网络/扩展/同步，CDP 驱动只连本机调试端口并拒绝非 localhost URL。
- 所有页面动态内容均经 `textContent`/DOM API 渲染。

## 8. 故障排查

| 现象 | 处理 |
|---|---|
| `公开摘要超过 2KiB 上限` | 缩减 `src/build-*/units` 行数或压缩摘要字段；构建会硬失败并报告字节数 |
| 浏览器打开页面显示“初始化失败” | 先运行 `node tools/build.js` 与 `node tools/make-leaky-sample.js`（`run-all` 会自动做） |
| `未找到 Chrome/Chromium` | 安装 Chrome 或 `export CHROME_BIN=/path/to/Chrome`；Node 测试与手动浏览器入口不受影响 |
| 8123 端口被占用 | `node tools/serve.js --port 8124` 后访问对应端口；捕获/自测脚本内部使用端口 0 自动分配 |
| `node tools/run-all.js` 中 Chrome 步骤失败 | 查看 `test-results/browser-selftest.dom.html` 与 `browser-selftest.json`；CDP 不可用时会自动回退 dump-dom |
| 想确认 7057 样例确实“能读出原文” | 浏览器直接打开 `/fixtures/customer-sample-7057.json`，搜索 `CALIB_ORIGINAL_TEXT_MARKER` 或“内部校准原文” |

## 9. 附：本次实现的关键可核验事实（由构建/测试运行时输出确认）

- 泄漏样例字节数严格等于题面 **7057**（`tools/make-leaky-sample.js` 用确定性填充校准并断言）。
- 公开摘要为紧凑 JSON，字节数在构建报告与测试日志中打印，硬上限 **2048**。
- 构建 A/B 的 `buildId` 由源码指纹决定且互不相同；B 校准抛出点原始行 25→38。
- 同一条真实 V8 堆栈（Node 与 headless Chrome 各一份）经两种包映射的
  `单元/行/列` 逐帧一致，并通过源码 token 字符级列预言机。
