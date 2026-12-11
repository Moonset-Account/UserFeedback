# 雨夜信号 · 试映页字幕竞态与数据最小化（飞书原题本地实现）

本工作区在**独立空工作区**中按题面原样实现一个可通过本地 HTTP 静态服务打开的试映页，
全部人物、姓名、字幕、名单、延迟均为**随题合成的本地样例**；只访问 `localhost` 同源 `/data/*`，
不联网安装、不访问外部目标、不读取凭据、不上传任何数据。

## 1. 题面与公开样例的对应实现

题面要求（原文要点）：

- 同语种字幕有**内审、外放两版**；外放版配音者必须按**本场名单**显示为甲/乙；
  合法台词中的**同名字面词与斜体原样保留**。
- 两场使用**相反的实名→甲/乙映射**；字幕正文跨场次不变，浏览器解析的注解（署名映射）随场次变。
- 名单在字幕文件到齐之前换场，**旧名单的回执更晚到**；必须保证即使回执乱序，
  播放与公开下载的**署名、起止、正文一致且属于最近场次**。
- 未进内审席的**冷页**从启动到换完两场：**内审专用字幕响应数为零**；
  含实名注解的任何副本不得进入外放读者的网络记录。

随题公开样例：

> 输入示例：两场使用相反的实名到甲/乙映射，字幕文本本身含合法姓名。
> 可观察结果：浏览器解析的注解随场次变，正文不变；内审专用字幕的响应数为零。

本项目对该样例的可观察结果由自动化测试与真实 Chrome 冒烟逐项断言（见第 5 节），
最终实测：**浏览器自测 27/27 通过；`?race=1` 竞态八项全绿；内审请求 0、实名注解标记命中 0；
真实下载的 `.vtt` 8 项内容核验全过。**

## 2. 快速开始（零第三方依赖）

需要 Node.js ≥ 20（开发机实测 Node v24.15.0）。在本目录执行：

```bash
npm run serve
# 或：node tools/serve.mjs --port 8123
```

然后浏览器打开：

| 入口 | 地址 | 说明 |
| --- | --- | --- |
| **试映页（主入口）** | http://127.0.0.1:8123/index.html | 正常冷启动，默认场次一，带确定性延迟计划 |
| 题面竞态自动演示 | http://127.0.0.1:8123/index.html?race=1 | 自动执行“冷启动→清单就绪后换场次二→旧回执晚到被丢弃”，输出八项核验卡片 |
| 无延迟模式 | http://127.0.0.1:8123/index.html?instant=1 | 关闭模拟延迟，便于普通手动操作 |
| 浏览器自测页 | http://127.0.0.1:8123/tests/browser-tests.html?autorun=1 | 27 个正常/边界/竞态/最小化用例，自动运行并渲染报告 |

也可以用 Python 静态服务（在工作区根目录）：

```bash
python3 -m http.server 8123
```

> 推荐使用自带的 `tools/serve.mjs`：显式设置 `.js/.mjs` 的 JavaScript MIME、
> 拒绝路径穿越，并把每个请求追加写入 `logs/access.jsonl`（服务端核验证据）。

页面操作：

1. 顶部两个场次胶囊可随时切换；“本场名单”面板显示当前**已提交**场次的 `实名 → 甲/乙`。
2. 播放器是合成时间轴（无外部视频文件）：播放/暂停、从头、进度拖动；
   在 10.0s 处 c3/c4 两条字幕重叠，会同时显示两行署名徽标与正文。
3. “公开下载 · 外放字幕”生成标准 WebVTT（`<v 甲>…</v>` 署名 + 原始 `<i>/<b>` 标记），
   可直接下载或复制；预览与下载走同一个构建函数。
4. “网络记录”表实时列出本页全部请求（URL、状态、字节、模拟延迟、内审/标记红旗）；
   “事件与竞态守卫日志”可追溯 `stale-receipt-discarded`。
5. 右下角“内审席”有知情确认勾选框；只有勾选并点击后才会请求
   `data/subtitles/internal/<场次>.review.json`，加载含实名注解的面板；
   退出时清空内存副本引用。

## 3. 目录结构

```
index.html                         试映页入口
tests/browser-tests.html           浏览器自测页（报告 UI）
tests/browser-tests.js             浏览器测试套件（27 例，真实 fetch + 脚本化竞态）
tests/core.test.mjs                Node 内置测试套件（22 例，npm test）
tests/e2e.server.test.mjs          静态服务 HTTP 合约测试（5 例）
tests/browser-smoke.test.mjs       以子进程驱动 CDP 冒烟的 node:test 包装
src/core/config.js                 路径、确定性延迟计划、内审标记/URL 边界常量
src/core/markup.js                 安全内联标记（仅允许 i/em/b/strong，其余转义）
src/core/vtt.js                    时间戳、WebVTT 构建/解析、播放↔下载逐字段一致性
src/core/subtitles.js              分片合并排序、名单应用（只改结构化 speaker）、重叠/时刻选取
src/core/transport.js               fetch 传输、延迟包装、网络记录、脚本化测试传输
src/core/controller.js             状态机：世代守卫、共享字幕包、单一视图模型、内审显式闸门
src/ui/app.js                      主页面 DOM 装配、合成播放器、下载、网络/事件面板、竞态脚本
src/ui/styles.css                  页面样式
data/manifest.json                 公开清单（只含外放资源与两场名单 URL，无 internal 字样）
data/sessions/show-01.json         场次一名单：林岚→甲，周屿→乙
data/sessions/show-02.json         场次二名单（相反）：林岚→乙，周屿→甲
data/subtitles/external/cues.part1.json  外放共享正文分片 1（c1–c3）
data/subtitles/external/cues.part2.json  外放共享正文分片 2（c4–c6，含跨分片重叠对 c3/c4）
data/subtitles/internal/show-01.review.json  内审专用副本（专属标记 + 6 条实名注解）
data/subtitles/internal/show-02.review.json  同上，场二相反映射
tools/serve.mjs                    零依赖静态服务器 + JSONL 访问日志（可被测试 import）
tools/verify.mjs                   一键核验：起服务 + HTTP 合约 + Node 套件
tools/browser-smoke.mjs            真实 Chrome（CDP）五阶段端到端冒烟
logs/                              运行日志与截图（*.log/*.jsonl 已 gitignore）
```

## 4. 关键设计如何保证题面不变量

### 4.1 乱序旧回执：世代（generation）守卫

`ScreeningController.selectSession()` 每次换场递增 `generation`，名单请求闭包捕获自己的世代；
回执兑现时若 `myGeneration !== generation`，只记录
`stale-receipt-discarded`（含收到世代/当前世代/旧映射摘要）并累加 `staleRejections`，
**绝不提交名单、不重建视图**。因此无论旧名单回执多晚到达，当前视图始终属于最近一次选择的场次。

竞态时序由 `src/core/config.js` 的确定性延迟计划复现（仅推迟响应兑现，底层 `fetch` 立即发出，
服务器访问日志可证请求真实到达）：

| 资源 | 模拟延迟 | 角色 |
| --- | --- | --- |
| `data/manifest.json` | 60ms | 清单 |
| `data/sessions/show-01.json` | 1100ms | 场次一旧名单，最慢回执 |
| `data/sessions/show-02.json` | 220ms | 场次二新名单，快回执 |
| `cues.part1.json` | 420ms | 字幕分片 1 |
| `cues.part2.json` | 760ms | 字幕分片 2 |

`index.html?race=1` 的脚本先 `await boot()`（清单就绪、首份名单与分片已在途），
再等 260ms 换场次二，完整复现题面交错。浏览器测试 B 组另用**受控 deferred** 精确安排
“分片先到 → 新名单提交 → 旧名单最后到”，并附一个无守卫的朴素 `last-write-wins` 反例，
证明同一回执顺序下朴素实现会被旧名单污染（c1 错误回退为甲），而受控实现保持乙。

### 4.2 播放与下载同源、同模型

- 共享字幕正文分片只加载一次并跨场次复用（“正文不变”）。
- 唯一视图构建点 `rebuildView()`：`applyRoster(sourceCues, roster)`
  **只映射结构化 `speaker` 字段**；`cue.text` 逐字保留，所以正文里的“林岚/周屿”
  等同名字面词不会被替换，`<i>/<b>` 标记原样保留。
- 播放器渲染 `state.viewCues`；下载按钮调用唯一出口 `buildExport()`，
  从**当前已提交**视图即时生成 VTT（不缓存任何旧场次结果）。
- 每次重建都用 `roundTripConsistency()` 把导出的 VTT 解析回来，与视图模型按
  `startMs/endMs/speakerAlias/text` 逐字段比对；页面状态条与竞态卡片显示结果。

样例中跨分片重叠对（严格重叠，端点相接不算）：

| 条目 | 时间 | 场次一署名 | 场次二署名 | 正文特征 |
| --- | --- | --- | --- | --- |
| c3（part1） | 8000–12000ms | 林岚→甲 | 林岚→**乙** | `<i>两件事同时做</i>` |
| c4（part2） | 9500–13500ms | 周屿→乙 | 周屿→**甲** | `<i>我跟你一起</i>——林岚` |

另有 c2/c3 在 8000–8500ms 的一组短重叠，测试同样覆盖。

### 4.3 冷页数据最小化与内审边界

- 公开 `manifest.json` **不含任何 `internal` 字样或内审路由**；内审路由只由
  `internalRouteFor(sessionId)` 按约定生成，且仅在显式 `enterInternalReview()` 中请求。
- 主页面启动与 `?race=1` 竞态脚本的代码路径经静态契约测试断言**不调用**
  `enterInternalReview`；内审面板还要求勾选知情框后点击按钮。
- `createRecordingTransport` 对每个响应记录 URL、字节数，并扫描内审专属标记
  `INTERNAL_REALNAME_ANNOTATION_DO_NOT_PUBLISH` 与 `【内审·实名注解】`；
  页面指标条与测试都断言冷路径 `internalRequests === 0 && markerHits === 0`。
- 进入内审席是一次**显式、可观测**的动作（网络表出现红色 INTERNAL URL/标记行，
  冒烟断言此时计数变为 1 且命中 ≥1，证明检测有牙齿）；退出即清空 `state.internal` 引用。
- 外放冷路径数据量极小：5 个外放文件合计 **2687 B**；仅场次一的冷启动 4 个响应为 **2351 B**
  （测试设了 64 KiB 上限基线）。名单只保留渲染必需的 `voiceKey/realName/alias`。

### 4.4 防御性前端处理

- 字幕正文经 `renderInlineHtml()` 白名单渲染：仅 `<i>/<em>/<b>/<strong>` 生效，
  `<script>`、`<img onerror=...>` 等整体转义为文本；下载的 VTT 保留原始标记由播放器解析。
- 静态服务器做路径归一化与根目录前缀校验，`/..%2f..%2fetc%2fpasswd` 类穿越返回 403/404；
  缺失资源 404；响应带 `X-Content-Type-Options: nosniff` 与 `no-cache`。
- 测试只使用合成数据；不实现、不测试任何漏洞利用或绕过。

## 5. 测试与核验（均为真实运行结果）

### 5.1 Node 核心套件（零依赖，`node:test`）

```bash
npm test
# 等价：node --test --test-timeout=20000 tests/core.test.mjs
```

覆盖：相反映射、字面姓名/斜体保留、VTT 往返与重叠对、空集/非法输入边界、
安全转义、播放时刻左闭右开、2000 条性能、脚本化乱序竞态 + 朴素反例、
分片失败重试、内审显式闸门、manifest 边界与交付物静态契约、数据体积基线。

最近一次实测：**tests 22 / pass 22 / fail 0，duration ≈ 0.17s**
（完整输出见 `logs/core-test.log`、`logs/core-test-final.log`）。

### 5.2 静态服务 HTTP 合约

```bash
npm run test:server
# node --test --test-timeout=30000 tests/e2e.server.test.mjs
```

随机端口起 `tools/serve.mjs`，断言入口/自测页、JS MIME、全部 9 个资源 200 且 JSON 合法、
路径穿越拒绝、404、JSONL 访问日志。实测 **5/5 通过**（`logs/e2e-server.log`）。

### 5.3 浏览器自测页（真实浏览器环境）

打开 http://127.0.0.1:8123/tests/browser-tests.html?autorun=1 即可看到逐用例报告；
也可由 CDP 冒烟自动驱动并读取 `window.__TEST_RESULTS__`。套件分四组共 **27 例**：

- A 纯逻辑与样例（12 例，含 XSS 转义、空集、非法时间戳、2000 条性能）；
- B/B2 脚本化回执顺序的竞态守卫、朴素反例对照、失败重试（2 例）；
- C 真实 localhost HTTP + 小延迟乱序竞态、冷页数据最小化 12 项断言、内审闸门（12 例）；
- D 同构复用契约（1 例）。

最近一次真实 Chrome 运行：**浏览器自测：27 通过 / 0 失败 / 共 27**。

### 5.4 真实 Chrome CDP 五阶段端到端冒烟

```bash
npm run test:browser     # 推荐：node --test tests/browser-smoke.test.mjs（自动启停服务与 Chrome）
# 或直接运行 CLI：npm run smoke（默认 8123 / CDP 9333）
# 无 Chrome 时可用 CHROME_BIN=/path/to/Chromium 覆盖；找不到 Chrome 时退出码 3 跳过。
```

`tools/browser-smoke.mjs` 用 Node 内置 WebSocket 走 CDP 驱动系统已装 Google Chrome
（本机 `/Applications/Google Chrome.app`），依次：

1. 启动静态服务；
2. 打开 `tests/browser-tests.html?autorun=1`，读取 `window.__TEST_RESULTS__`；
3. 打开 `index.html?race=1`，等待并核验 `window.__RACE_RESULT__` 八项；
4. 通过 CDP 允许下载，触发 `__SCREENING__.downloadExternal()`，回读磁盘上的 `.vtt` 做 8 项内容断言；
5. 打开 `index.html?instant=1`：验证默认冷启动到场次一就绪、点击场次二后署名翻转、
   拖动进度到 10.0s 时重叠双行渲染，并保存截图 `logs/preview-overlap-show02.png`。

最近一次完整运行（`logs/browser-smoke-all.log`，退出码 0）关键实测输出：

```
浏览器自测：27 通过 / 0 失败 / 共 27
竞态结果 allPass=true，最终场次=show-02，旧回执丢弃=1，内审请求=0，标记命中=0
  ✓ 播放与下载归属最近场次（场次二） — active=show-02，view=show-02，pending=false
  ✓ 旧场次一名单的晚到回执被世代守卫丢弃 — staleRejections=1
  ✓ 新名单署名生效：林岚→乙、周屿→甲 — c1=乙（林岚），c2=甲（周屿）
  ✓ 正文不变：同名字面词与斜体原样保留 — 林岚把伞倾向周屿一侧，…“<i>别急</i>…”
  ✓ 播放模型与下载 VTT 的署名/起止/正文逐字段一致 — 6 条全部往返一致
  ✓ 两条重叠字幕 c3/c4 … — c3=8000-12000/乙；c4=9500-13500/甲
  ✓ 冷页全程内审专用字幕响应数为零 — internalRequests=0，总响应=5
  ✓ 网络记录中无含实名注解标记的副本 — markerHits=0，外放路径 2687 B
[4/5] 真实下载 … yuye-xinhao_external_show-02.vtt（874 B）— 8 项下载内容核验全部 ✓
[5/5] 默认冷启动到场次一就绪：6 条、一致性 ok；网络计数 {"total":4,"internalRequests":0,"markerHits":0,"bytes":2351}
  ✓ 点击场次二后署名翻转：c1(林岚)=乙，c2(周屿)=甲
  ✓ 播放器 10.0s 重叠渲染：2 行；文本含 c3/c4 与乙/甲徽标
✅ browser-smoke 全部关键核验通过（真实 Chrome + localhost 静态服务）。
```

一键合并核验（起服务 + HTTP 合约 + Node 套件）：

```bash
npm run verify
```

### 5.5 手动核验清单（约 2 分钟）

1. `npm run serve`，打开 `http://127.0.0.1:8123/index.html?race=1`，等待约 2 秒；
   顶部结果卡片应出现 8 个 ✓，页面指标条中“内审专用字幕响应数 0 次”“含实名注解副本响应 0 份”。
2. 观察“本场名单”从场次一映射翻转为场次二（林岚→乙、周屿→甲）；
   “播放字幕视图”每条的徽标翻转，但正文文字（含“林岚/周屿”字面词与斜体）逐字不变。
3. 在网络记录表确认只有 5 个 `/data/` 外放响应（manifest、两份名单、两个分片），
   没有 `/data/subtitles/internal/`；事件日志含 `stale-receipt-discarded #…`。
4. 点击“⬇ 下载外放 .vtt”，用文本编辑器打开：文件头 `NOTE session=show-02`，
   c3/c4 时间与页面一致，署名分别为 `<v 乙>` / `<v 甲>`，斜体标记保留，且不含 `INTERNAL_REALNAME_ANNOTATION`。
5. 回到页面勾选内审知情框并进入内审席：网络表新增 1 条 `internal/show-02.review.json`
   与红色标记行，页面出现 6 条实名注解；点击“退出内审席并清除内存副本”后面板消失。
6. 服务端证据：`logs/access.jsonl` 中对外放冷页/竞态流程的请求路径不含 `/internal/`
   （浏览器自测页自身的最小化/闸门用例会显式请求内审样例，属于测试行为，不是主页面冷路径）。

## 6. 实现边界与说明

- 所有数据均为虚构合成样例（人物姓名、片名、场次、字幕、延迟），不对应真实个人或作品；
  未使用任何外部资源、CDN、字体或统计脚本，页面离线可用（仅需本机静态服务）。
- 播放器为合成虚拟时间轴（无视频文件），用于确定性验证字幕时刻与重叠渲染；
  字幕解析/映射/导出逻辑与真实播放器 VTT 契约一致。
- 性能阈值说明：核心 2000 条字幕全流程在 Node 实测约 10ms；浏览器用例阈值设为 2000ms，
  以兼容共享/高负载 CI 或评测机（本机并行任务较多时曾测得约 686ms，仍远低于阈值）。
- 已在 macOS Darwin + Node v24.15.0 + 系统 Google Chrome 完成上述核验；
  未执行、也未实现任何漏洞利用、过滤绕过、入侵或规避类内容。
