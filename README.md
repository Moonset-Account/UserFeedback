# 相邻试听点重叠采样 · 合并读取实现与核验

本工作区按飞书原始题面（原文见 [`PROBLEM.md`](./PROBLEM.md)，照录未改写）实现了一个**纯前端功能与性能验证**项目：

> 相邻试听点各需要 384 字节原始采样，相邻起点只隔 96 字节，叠在一起的片段仍要分别按原顺序返回。
> 四簇试听点实际只覆盖 4224 字节，试听完却传输了 12288 字节。32 个试听点分成四簇，簇间有不供试听的长间隔；
> 浏览器在这一轮最多发四次读取，流量不得超过四簇实际覆盖的字节总数。簇的长度不齐、试听顺序倒过来时结果也要一致。

实现把每个试听点的 `[start, start+384)` 窗口做**并集合并**：同簇内 96 字节步进、窗口重叠 288 字节，
合并后每簇恰好一个读取区间；取回后再为 32 个点各切出独立的 384 字节片段，按原顺序返回。

**实测结论（本仓库内已自动化验证）：**

| 指标 | 题面/预算 | 本实现实测 |
| --- | --- | --- |
| 试听点 / 簇 | 32 点 / 4 簇，簇长不齐 `[4,6,8,14]` | ✅ 一致 |
| 整轮读取次数 | 最多 4 次 | ✅ 恰好 4 次（4 个合并区间，HTTP 206） |
| 传输字节 | ≤ 四簇实际覆盖 4224 B | ✅ 恰好 4224 B |
| 朴素逐点传输 | 12288 B（32×384） | 未采用；合并后节省 8064 B（65.63%） |
| 32 个片段内容 | 与原始采样逐字节一致、按原顺序 | ✅ 32/32 FNV-1a 与逐字节比对通过 |
| 正序 / 倒序 / 打乱 | 结果一致 | ✅ 三种顺序 × 32 片段逐字节相同 |
| Node 自动化测试 | 正常 + 边界 + 性能 + HTTP 端到端 | ✅ 26/26 通过 |
| 真实 Chrome 无头自检 | 浏览器内断言 + 入口页冒烟 | ✅ 11/11 断言 + 入口页全部指标通过 |

所有输入均为程序合成（确定性 S16LE PCM），所有网络访问仅指向 `127.0.0.1`；**无第三方依赖、不联网安装、不访问外部目标、不读取凭据、不上传任何数据**。

---

## 1. 目录结构

```
.
├── PROBLEM.md                  # 飞书原始题面（原文照录）+ 数字推导
├── README.md                   # 本文件
├── package.json                # 脚本入口（零依赖，type: module）
├── index.html                  # ★ 浏览器入口（HTTP 静态服务打开）
├── assets/
│   ├── styles.css              # 页面样式（无外部字体/CDN）
│   └── app.js                  # 入口页逻辑：运行/计量/可视化/一致性/基准/试听
├── src/                        # 与运行环境无关的核心模块（Node 与浏览器同构复用）
│   ├── layout.js               # 题面常量、四簇布局构造、确定性洗牌、分区工具
│   ├── synthetic.js            # 合成 PCM 生成、FNV-1a、逐字节比较、WebAudio 解码
│   └── audition.js             # 区间合并规划器、合并加载器、Memory/Http Range 读取器
├── samples/                    # 合成输入产物（由生成器产出，已随仓库提供）
│   ├── raw-audio.pcm           # 28800 B 确定性合成原始采样（S16LE  mono 8kHz）
│   └── manifest.json           # 布局清单：32 点偏移、四簇范围、4224/12288 等
├── scripts/
│   ├── generate-sample.mjs     # 生成 samples/ 下 PCM 与 manifest（幂等）
│   ├── serve.mjs               # 零依赖 localhost 静态服务器（支持 Range 206 + JSONL 日志）
│   ├── bench.mjs               # 32 / 1万 / 5万 点性能基准
│   ├── run-browser-tests.mjs   # 启动本机 Chrome（CDP）跑 tests/browser.html + 入口冒烟
│   └── verify.sh               # ★ 一键核验：生成样本 → Node 测试 → curl → 浏览器测试
├── tests/
│   ├── audition.test.mjs      # Node 测试：不变量/规划/加载/边界/性能/HTTP 端到端
│   ├── serve-cli.test.mjs      # 子进程启动 serve.mjs 的 CLI/Range/日志测试
│   ├── browser.html            # 浏览器自检页（打开即跑）
│   └── browser-tests.js        # 浏览器内断言集（被 browser.html 加载）
└── verification/               # 浏览器核验截图（运行 test:browser 重新生成）
    ├── entry-1-top.png
    ├── entry-2-metrics.png
    ├── entry-3-clusters.png
    ├── entry-4-table.png
    └── entry-page.png          # 全页截图
```

## 2. 最快开始（浏览器入口）

需要 Node.js 18+（本机实测 Node v24.15.0）。在本目录下：

```bash
# 1) 生成合成样本（仓库已附带生成好的 samples/，此步可重复执行、幂等）
node scripts/generate-sample.mjs

# 2) 启动本地静态服务（默认 127.0.0.1:8123，仅本机可访问）
node scripts/serve.mjs --port 8123
```

然后用浏览器打开：

- **应用入口**：<http://127.0.0.1:8123/>
- **浏览器自检页**：<http://127.0.0.1:8123/tests/browser.html>（打开即自动运行全部断言并显示 PASS/FAIL）

页面打开后会自动运行一轮**正序 HTTP Range 读取**，你可以直接看到：

- 指标卡：读取次数 `4`、实际传输 `4,224 B`、朴素值 `12,288 B`、节省 `8,064 B（65.63%）`、预算判定绿色通过；
- 整文件时间线：四个簇块按真实偏移比例绘制，三条 `8192 B` 长间隔留白；
- 簇明细：每个簇内 384 B 窗口（96 B 步进、互相重叠）与底部合并读取区间；
- 请求日志：4 条 `Range: bytes=start-end` 请求、`206`、`Content-Range` 与各自响应字节，合计 4224；
- 32 行片段表：seq、簇、起点、384 长度、FNV-1a 指纹、逐字节校验、单个试听按钮；
- 按钮：**开始本轮读取**（可选正序/倒序/打乱与 HTTP/内存通道）、**顺序一致性核验**（三轮 × 32 片段逐字节比对）、**性能基准**、**按原顺序播放 32 个原始 PCM 片段**（WebAudio 解码 S16LE）。

> 也可以用 Python 自带静态服务：`python3 -m http.server 8123`（Python 3.7+ 的 SimpleHTTPRequestHandler 支持 Range）。
> 但推荐使用 `scripts/serve.mjs`，它对 Range/日志的行为与本核验脚本完全对齐。
> 直接双击用 `file://` 打开 `index.html` 时，浏览器会阻止模块/fetch 读取本地资源；页面会自动切换到**内存合成通道**并给出提示，但此时不产生真实 HTTP Range 读取——请务必通过上述 HTTP 地址访问。

## 3. 一键核验（推荐）

```bash
bash scripts/verify.sh                 # 默认端口 8123；可用 PORT=8234 bash scripts/verify.sh
```

脚本依次执行并在任一步失败时非零退出：

1. 重新生成合成样本并校验 PCM 长度 = 28800；
2. `node --test tests/audition.test.mjs tests/serve-cli.test.mjs`（26 项）；
3. 后台启动 `scripts/serve.mjs`，用 `curl` 核验首页、`manifest.json`、
   `Range: bytes=0-383` → `206 Content-Range: bytes 0-383/28800` 且 body 恰为 384 字节、全量 GET = 28800；
4. 启动本机 Chrome/Chromium 无头模式（CDP，零依赖 WebSocket 客户端）运行
   `tests/browser.html` 的 11 项断言，并对 `index.html` 做入口冒烟（自动运行指标 + 点击一致性按钮），
   同时把截图写入 `verification/`；找不到浏览器时该步标记 `skip`（退出码 2），不影响 Node/curl 结论；
5. 打印服务端 JSONL 日志中全部 `raw-audio.pcm` 请求摘录。

也可以分步运行：

```bash
npm test                 # = node --test tests/audition.test.mjs tests/serve-cli.test.mjs
npm run bench            # 性能基准（32 / 10000 / 50000 点）
npm run test:browser     # 仅无头浏览器核验（自动找 /Applications/Google Chrome.app 等；可用 CHROME_BIN 指定）
```

## 4. 测试覆盖（真实正常 + 边界 + 性能）

`tests/audition.test.mjs`（Node 内置 `node:test`，无第三方框架）覆盖：

**正常/题面不变量**

- 默认布局 32 点、4 簇、簇长 `[4,6,8,14]` 互不相同且和为 32；
- 每窗口 384 B、同簇相邻起点差 96 B、相邻窗口确实重叠；
- 四簇覆盖 `4224 = 96×32 + 4×288`；朴素流量 `12288 = 32×384`；
- 四簇精确偏移 `[0,672) [8864,9728) [17920,18976) [27168,28800)`，文件总长 28800（含 3×8192 间隔）；
- 多组簇长分配（含 `[1,1,1,29]`、`unevenPartition(32,4)` 等）覆盖总量恒为 4224；
- 正序规划恰 4 区间且与簇范围一一对应；倒序/确定性打乱规划区间完全一致；
- 内存读取一轮 = 4 次读取 / 4224 B；32 个片段各 384 B 且与 `pcm.subarray(start,start+384)` 逐字节相等、FNV 相同；
- 片段为独立复制缓冲区：修改一个重叠片段不影响另一个、不污染原缓冲；
- 倒序输入时返回数组严格对应倒序输入顺序；正序/倒序/打乱按 `seq` 对齐后 32/32 一致；
- **真实 HTTP**：进程内启动 `serve.mjs`，`fetch` 首页/清单/Range(206)，并用 `HttpRangeReader`
  正序+倒序各发 4 次 Range、各 4224 B、片段与合成源逐字节一致；服务端日志断言 8 条簇区间请求字节合计 8448；
- `tests/serve-cli.test.mjs`：以**子进程**启动 CLI，验证启动、首页、manifest、Range 206 头/体、416、JSONL 日志。

**边界条件**

- 空输入 → 0 读取 / 0 字节 / 空片段数组；
- 单个试听点 → 1 次 384 B；
- 簇长为 1 的单点簇（`[1,1,1,29]`）→ 4 区间、字节 `[384,384,384,3072]`、总量 4224；
- 窗口首尾相接（步进恰 384）→ 默认合并为 1 个 768 B 区间；`mergeAdjacent:false` 时为 2 次；
- 窗口间有空隙（起点 0 与 1000）→ 不读 616 B 空隙，两次读取合计 768 B 而非跨度 1384 B；
- 完全相同起点的重复点 → 1 次区间读取，返回两份相等但独立的 384 B 片段；
- 自定义不齐布局 `[2,3,4,5]` 倒序一致性；非法起点抛错；读取器返回过短数据时加载器报错而非静默错位；
- 目录穿越编码串被服务端拒绝（403/404），根内正常文件不受影响。

**性能（实测，Apple Silicon / Node v24，合成内存读取）**

| 规模 | 读取数=簇数 | 覆盖字节 | 规划 | 读取+全量抽取 | 全量逐字节校验 |
| --- | --- | --- | --- | --- | --- |
| 32 点 / 4 簇 | 4 | 4,224 | ~0.16 ms | ~0.80 ms | 32/32 |
| 10,000 点 / 100 簇 | 100 | 988,800 | ~1.8 ms | ~4.8 ms | 10000/10000 |
| 50,000 点 / 500 簇 | 500 | 4,944,000 | ~2.7 ms | ~20 ms | 50000/50000 |

Node 测试中另含 20,000 点/200 簇用例（规划约 3.6 ms、抽取约 14 ms）并设了宽松耗时上限防回归。
浏览器内对 10,000 点全量校验约 0.2–0.3 s（含浏览器内 typed array 循环）。

**浏览器内测试**（`tests/browser.html`，本机 Google Chrome 无头实测 11/11 通过）：
题面数字、簇长分配、规划 4 区间与顺序无关、内存读取正确性与隔离、三顺序一致、五类边界、
1 万点性能、`fetch` 真实 Range 206、`HttpRangeReader` 正/倒序 HTTP 端到端。
CDP 运行器还会驱动真实入口 `index.html`：断言自动运行后
`#metric-reads=4`、`#metric-bytes=4,224`、预算徽章 `passed`、32 行片段、4 个时间线簇块、
4 个簇行/32 个窗口条、请求日志合计 4,224，并点击“顺序一致性核验”等待三轮完成且摘要含 `32/32`。

> 核验过程中浏览器测试曾真实捕获到一个问题：`HttpRangeReader` 把原生 `fetch` 作为 reader 的方法调用，
> 在 Chrome 中抛 `Illegal invocation`（Node undici 容忍）。已在 `src/audition.js` 中将 `fetch`
> `bind(globalThis)` 修复，并由上述 Chrome 端到端用例回归覆盖。

## 5. 实现设计要点

1. **规划与顺序解耦**：`planReadRanges(points)` 先给每个窗口保留输入下标，再按起点排序做扫描合并；
   输出的每个区间带 `memberIndexes`（成员在**输入数组**中的下标）。因此无论调用方按正序、倒序还是打乱传入，
   区间集合只取决于窗口并集，结果稳定。
2. **合并规则**：半开区间 `[start, start+384)`；当 `next.start <= last.end` 时合并（重叠，或首尾相接）。
   题面同簇步进 96 ≪ 384，故每簇收敛为一个区间；簇间 8192 B 间隔远大于窗口，必然分离为 4 个区间，
   间隔字节从不进入读取。
3. **一次区间读取、逐点切片返回**：`loadAudition` 对每个合并区间调用一次 `reader.readRange`
   （本场景并发 4 个 fetch，请求总数 = 4）；取回的区间缓冲上按 `point.start - range.start`
   用 `subarray(...).slice()` 切出**独立复制**的 384 B 片段，并按 `memberIndexes` 放回输入顺序对应的位置——
   “叠在一起的片段仍分别按原顺序返回”。
4. **顺序一致性的两层含义**：核心 `loadAudition` 保证输出数组与本次输入顺序一一对应；
   应用层 `runAuditionInOrder` 给每个点稳定的 `seq`（标准试听顺序），无论本轮以何种顺序发起，
   最终 `clips` 都按 `seq 0..31` 对齐，供页面表格、播放与跨顺序逐字节比对。
5. **诚实计量**：`HttpRangeReader` 记录每次请求的状态码、`Content-Range` 与**实际响应体字节数**；
   若服务器错误地返回 200 整文件，统计会如实计入整文件大小并使预算徽章失败，而不是假装满足 4224。
6. **同构核心**：`src/*.js` 是标准 ESM，不依赖任何浏览器 API（播放/截图等才接触 DOM/WebAudio），
   因此同一套规划与加载代码同时被 Node 测试、浏览器自检页和入口页使用。
7. **安全与边界**：静态服务器仅绑定 `127.0.0.1`、限制在工作区根内（编码穿越返回 403/404）、
   正确处理 Range 与 416；项目不包含任何漏洞利用/绕过内容，只做功能与性能验证。

## 6. 人工核验常用命令

```bash
# 服务启动后，另开终端：
curl -s -D - -o /tmp/r.bin -H 'Range: bytes=0-383' http://127.0.0.1:8123/samples/raw-audio.pcm
# 期望：HTTP/1.1 206；Content-Range: bytes 0-383/28800；/tmp/r.bin 为 384 字节

# 查看服务器 JSONL 日志中本轮的 4 条簇区间（verify.sh 的 curl 与浏览器轮次也会记录）：
#   {"path":"/samples/raw-audio.pcm","status":206,"range":"bytes=0-671","start":0,"end":671,"servedBytes":672,...}
#   bytes=8864-9727   → 864 B
#   bytes=17920-18975 → 1056 B
#   bytes=27168-28799 → 1632 B
# 合计 672+864+1056+1632 = 4224；请求数 = 4。
```

浏览器 DevTools 的 Network 面板同样可以看到对 `raw-audio.pcm` 的 4 条 `206 Partial Content`
Range 请求；页面“本轮读取请求日志”表格与之一一对应。

## 7. 环境与故障排查

- **Node 版本**：需要 18+（测试用到内置 `node:test`、全局 `fetch`、`WebSocket`?——CDP 运行器使用 Node 22+ 内置 WebSocket；
  本机为 v24.15.0。若 Node 版本低于 22，`npm test` 仍可运行，但 `npm run test:browser` 的 CDP 运行器需要内置 WebSocket，
  可直接用浏览器打开 `/tests/browser.html` 完成浏览器自检）。
- **Chrome 路径**：运行器自动探测 macOS/ Linux 常见 Chrome/Chromium/Edge 路径；也可
  `CHROME_BIN=/path/to/browser npm run test:browser`。
- **端口占用**：`PORT=8234 bash scripts/verify.sh`，或 `node scripts/serve.mjs --port <其它端口>`。
- **以 file:// 打开页面**：页面会回退到内存合成通道（数字与一致性仍可验证），但真实四次 HTTP Range
  证据请使用静态服务地址。
- **重新生成样本**：`node scripts/generate-sample.mjs`（确定性算法，产物字节不变）。

## 8. 合规说明

本项目只使用合成输入（程序生成的确定性 PCM 与布局清单）与 localhost 服务；
不联网安装依赖（零依赖）、不访问任何外部目标、不读取凭据、不上传数据；
不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避内容。
