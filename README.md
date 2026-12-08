# FDC1 并行诊断因果卡 · 最小化导出与公开读回工作台

针对题面的独立本地实现：浏览器里一组并行处理产生带因果关系的诊断卡；多张卡可指向同一个
共用原因，关联链可以回指到先前的卡；导出经过 **Web Worker**，公开读者拿到一份**可独立
读取的 UTF-8 下载包**后，能按原顺序展开每一项、识别共用原因与回指；内部堆栈文字与主机
备注在导出边界被剥离，绝不进入下载包。

全部输入均为随仓库构造的**合成数据**；应用与测试**零运行时依赖、不联网、不访问外部站点、
不读取凭据**，只在 `127.0.0.1 / localhost` 上提供静态服务。

---

## 1. 题面约束 → 实现位置 → 自动验证

| 题面要求 | 实现 | 验证 |
| --- | --- | --- |
| 32 个入口，各引用四个共用原因 | `src/dataset.js` `buildRound32()`（32 卡 × 4 原因，128 条因果边） | `test/checks.js` R32 系列用例 |
| 整份可独立读取的 UTF-8 下载包 ≤ 6 KiB（6144 B） | 行式紧凑协议 `FDC1`（`src/protocol.js`），原因去重、id 引用、无重复内嵌 | 预算用例硬断言 `utf8Bytes(text) <= 6144`；`npm run verify` 门禁 |
| 关联关系都能读回（含回指长链 32→31→27→23→19→15→11→7→3→1） | 编解码 + 引用完整性校验；UI 回指芯片跳转高亮 | R32 回指/长链/往返用例；浏览器 autotest 点击 `#32→#1` |
| 45 个入口；两个同名原因互换次序后各自身份不变 | `buildRound45({swapTwins})`：id=5 与 id=9 同名「内存压力」，仅交换 C 行序 | R45 同名身份 + A/B 互换语义一致用例；autotest 第 6/7 步 |
| 经过工作线程再导出 | `web/export.worker.js`（模块 Worker）调用 `src/export-core.js`；不支持时回退主线程同一流水线 | 浏览器自检页含**真实 Worker 用例**；`npm run browser-check` |
| 公开读者按原顺序展开每一项、识别共用原因与回指 | `web/app.js` 诊断卡板 + 读回视图（折叠/展开、原因筛选、回指跳转、全部展开） | 浏览器 autotest 渲染/交互断言；手动流程见第 5 节 |
| 内部堆栈文字与主机备注不得外发 | `src/redact.js` 公开投影 + 禁字段递归检查 + 包文本外泄扫描；Worker 流水线强制 | 脱敏用例（堆栈帧/`hostNote`/标记/主机名零命中）；清单逐项显示 |
| 题面提到的朴素包 22881 字节张力 | `src/naive.js` 朴素全量 JSON 对照导出（仅测试/核验使用，**应用导出路径不调用**） | 对照用例断言其 > 6144 且含内部字段；`verify` 输出实测字节并与 22881 基线对照 |

> 关于 22881：它是题面给出的“朴素全量下载包”基线数字。本仓库用同构的合成全量图
> （重复内嵌原因对象 + 堆栈 + 主机备注）生成朴素对照包，`npm run verify` 会打印其**实测
> 字节数**并与题面 22881 并列；真正交付的 FDC1 包由硬门禁保证 ≤ 6144 B。

## 2. 下载包格式 FDC1（可独立阅读的 UTF-8 文本）

```text
FDC1                                  # 魔数
D|<datasetKey>|<entryCount>|<causeCount>
# FDC1 v1 grammar: ...                # 可选的 # 注释行，供文本阅读器理解文法，解码器跳过
C|<causeId>|<name>|<tag>|<detail>     # 每个原因一行；行序=展示序，身份看 id
E|<entryId>|<title>|<level>|<metric>|<causeIdsCsv>|<backIdsCsv>|<summary>
END
```

- 字段以 `|` 分隔、记录以 LF 结束；文本字段禁止 `|` 与换行（编码侧拒绝，解码侧严格校验）。
- 以 `#` 开头的行是注释（编码端写入一行文法说明），解码时跳过；其余未知记录类型一律报错。
- 因果/回指全部用**稳定正整数 id** 引用；原因行可以任意重排（同名原因互换次序不改变指代）。
- 解码时校验魔数、字段数、头部计数、重复 id、所有引用存在、END 完整性；畸形输入抛出
  `FdcError`（`code` 以 `FDC_` 开头），不返回残缺图。
- 字节数一律按 UTF-8 计（`TextEncoder` / Node 全局 `TextEncoder`），中文每字 3 字节。

## 3. 目录结构

```text
workspace/
├─ index.html                 # 根入口（跳转到 web/index.html，方便 python http.server）
├─ package.json               # 零依赖脚本：test / verify / serve / measure / browser-check
├─ README.md
├─ src/
│  ├─ protocol.js             # FDC1 编码/解码、UTF-8 字节统计、图统计、FdcError
│  ├─ redact.js               # 公开投影、DENY_KEYS 递归检查、包文本外泄扫描
│  ├─ export-core.js          # Worker/Node 共用导出流水线（投影→编码→统计→扫描→自检）
│  ├─ naive.js                # 朴素 verbose JSON 对照器（仅测试/核验）
│  └─ dataset.js              # 合成数据集：round32 / round45(A/B) / 空图 / Unicode 边界
├─ web/
│  ├─ index.html              # 浏览器工作台入口（HTTP 静态服务打开）
│  ├─ styles.css
│  ├─ app.js                  # UI 渲染、交互、Worker 调用、下载/导入、读回清单、?autotest=1
│  ├─ export.worker.js       # 模块 Web Worker 薄封装
│  ├─ selftest.html          # 浏览器自检页（运行与 Node 同一份断言 + 真实 Worker 用例）
│  └─ selftest.js
├─ test/
│  ├─ checks.js               # 27 个 Node 用例 + 1 个浏览器 Worker 用例（共 28）
│  └─ run-tests.mjs           # node --test 风格的零依赖运行器（Node >= 16）
└─ scripts/
   ├─ serve.mjs               # 零依赖 127.0.0.1 静态服务器（正确 JS MIME、防穿越）
   ├─ verify.mjs             # 断言 + 产物 + 尺寸/脱敏/关系门禁 + .verify-out/report.json
   ├─ measure.mjs            # 快速尺寸测量（开发校准）
   └─ browser-check.mjs      # 本机 Chrome/Edge 无头跑 selftest 与 index?autotest=1
```

## 4. 运行与核验命令

环境要求：Node.js ≥ 16（本机为 v16.13 已验证可解析 ESM）或 Python 3 任一静态服务器；
浏览器使用支持模块 Worker 的现代 Chrome/Edge/Firefox/Safari。**无需 `npm install`**。

### 4.1 启动本地静态服务并打开入口

方式 A（推荐，仓库自带服务器，MIME 与安全头已配置）：

```bash
npm run serve
# 或：node scripts/serve.mjs 8123
```

然后浏览器打开：

- 工作台：<http://127.0.0.1:8123/web/index.html>
- 浏览器自检：<http://127.0.0.1:8123/web/selftest.html>

方式 B（Python 标准库）：

```bash
python3 -m http.server 8123 --bind 127.0.0.1
```

打开 <http://127.0.0.1:8123/index.html>（自动跳转）或直接
<http://127.0.0.1:8123/web/index.html>。

> 必须经 HTTP 打开：ES 模块与模块 Worker 在 `file://` 下会被浏览器安全策略阻止。
> 服务器只绑定回环地址，不对外暴露。

### 4.2 运行自动化测试（正常 + 边界 + 防御 + 协议畸形）

```bash
npm test
# 或：node test/run-tests.mjs
```

覆盖清单（`test/checks.js`，浏览器与 Node 共用）：

- **正常**：R32 结构/顺序；4 个共用原因 × 32 卡 = 128 边；21 条回指全部指向先前卡；
  长链逐跳读回；FDC1 往返深相等；确定性编码；导出流水线；R45 的 45 卡/10 原因/180 边；
  同名原因身份与 A/B 互换语义一致；R45 包无泄漏。
- **尺寸/性能**：round32 包 UTF-8 字节硬断言 ≤ 6144，并输出占比与余量；朴素对照包尺寸对照。
- **防御/最小化**：公开投影无禁字段；包文本不含 `SYNTH_INTERNAL_ONLY`、`禁止外发`、
  `parallelPool.js`、`bridge.js`、`synth-host-`、`stackTrace`、`hostNote` 等；
  扫描器零命中。
- **边界**：空图；单卡中文+emoji+破折号；CRLF 容忍；2000 汉字超长标题；
  编码侧拒绝含 `|` 文本。
- **畸形输入**：错误魔数、E/C 记录字段数错误、头部计数不符、未知记录、空行、
  悬空原因引用、悬空回指、重复 id、缺 END、END 后多余内容。
- **真机 Worker（仅浏览器）**：自检页在真实模块 Worker 中导出 round32，断言预算、零泄漏、
  读回 32 项。

### 4.3 一键核验并生成产物

```bash
npm run verify
```

该命令运行全部断言，并把真实产物写入 `.verify-out/`（已被 `.gitignore` 忽略）：

- `round32.fdc.txt`：32 入口验收下载包（可直接用文本编辑器打开阅读）；
- `round45-order-a.fdc.txt` / `round45-order-b.fdc.txt`：同名原因互换前后两份包；
- `round32-naive-verbose.json`：本地对照用朴素包（含合成内部字段，**不进入应用导出**）；
- `report.json` / `VERDICT.txt`：机器可读报告与 PASS/FAIL 结论。

任一断言失败或门禁不达标，进程以非零码退出。

### 4.4 真实浏览器无头核验（可选，需要本机 Chrome/Chromium/Edge）

```bash
npm run browser-check
# 或指定浏览器：CHROME_BIN=/path/to/chrome npm run browser-check
```

脚本会自动启动静态服务、用独立临时 profile 无头打开自检页与
`/web/index.html?autotest=1`（后者驱动真实 UI 走完数据集切换、Worker 导出、读回渲染、
回指跳转、原因筛选、45 互换身份全流程），解析页面写入的 JSON 报告，输出 PASS/FAIL；
DOM 快照保存在 `.verify-out/selftest-dom.html` 与 `.verify-out/app-autotest-dom.html`。

## 5. 手动操作核验流程（建议在浏览器里走一遍）

1. 打开工作台，默认载入「32 入口 · 四共用原因」：左侧 32 张卡按 `#01…#32` 原顺序排列，
   右侧原因图例为 4 个共用原因，统计卡显示 128 条因果边、21 条回指边。
2. 点击「通过 Worker 导出并下载紧凑包」：状态条显示 Worker 进度；完成后浏览器下载
   `fdc-round32-32entries.fdc.txt`；右侧统计卡显示实际字节与 `≤ 6 KiB 达标` 条；
   下方出现「公开读者读回视图」与逐项核验清单（全部 ✓）。
3. 展开任意卡（或「全部展开」）：可见公开结论、四个原因芯片与回指芯片；
   点击 `#32` 卡内的「↩ 回指 #1」，页面会滚动到 `#01` 卡、展开并黄色高亮；
   点击原因芯片或图例可按共用原因筛选。
4. 打开下载的 `.fdc.txt`：它是 `FDC1` 行式 UTF-8 文本，无堆栈、无主机备注；
   用页面上的「导入 .fdc.txt 读回」选择该文件，读回视图应同样呈现 32 项与全部关系，
   清单追加「本地文件导入」一项。
5. 切换到「45 入口 · 同名原因身份」数据集，勾选「互换两个同名原因『内存压力』的行序」，
   再次导出：图例与包内 `C|5|` / `C|9|` 次序交换，但 `#5`（tag=`gc`，Young GC 停顿）
   与 `#9`（tag=`cache`，缓存对象堆积）身份不变；核验清单的同名身份项通过。
6. 打开 <http://127.0.0.1:8123/web/selftest.html>，应看到全部绿色 PASS（含 Worker 用例）。

## 6. 防御与数据最小化说明

- **边界投影**：发送给 Worker 的是完整合成图；Worker 流水线第一步 `toPublicGraph`
  只保留 `id/title/level/metric/causes/back/summary` 与原因的 `id/name/tag/detail`，
  `stack/stackTrace/hostNote/host/hostname/pid/env/internal/...` 等字段被整体丢弃。
- **双重检查**：投影后递归扫描禁字段名（`findDeniedKeys`，命中即抛错、绝不编码）；
  编码后再对包文本做原始值 + 键名扫描（`scanPackageText`），Worker 把 `leaks` 回传，
  UI 清单与自动化测试都要求 0 命中。
- **渲染安全**：所有来自数据的文本经 `escapeHtml` 后再插入 DOM。
- **解析健壮性**：下载包按严格文法解码并做引用完整性校验，畸形包报错而非渲染异常数据。
- **网络面**：应用不 `fetch` 任何远程地址、不加载外部字体/脚本/图片；静态服务器仅监听
  `127.0.0.1`，并做路径穿越防护与 `nosniff`/`no-referrer` 头。
- **对照物隔离**：朴素全量导出器只被 Node 测试与 `scripts/verify.mjs` 引用，浏览器界面
  没有任何导出内部字段的按钮。

## 7. 故障排查

- 页面空白/控制台报模块 MIME 或 Worker 错误：确认是经 `http://127.0.0.1` 访问而非
  `file://`；优先用 `npm run serve`（已为 `.js/.mjs` 设置 `text/javascript; charset=utf-8`）。
- 端口被占用：`PORT=8124 npm run serve` 或 `node scripts/serve.mjs 8124`，并同步改 URL。
- 浏览器无头检查找不到 Chrome：设置 `CHROME_BIN` 指向 Chrome/Edge/Chromium 可执行文件。
- 想在不改代码的情况下查看包：`npm run verify` 后直接看 `.verify-out/round32.fdc.txt`。
