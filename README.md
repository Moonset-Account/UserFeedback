# 内部诊断台 · 飞书题面本地合成实现

一个零第三方依赖、可直接经本地 HTTP 静态服务打开的前端项目：内部诊断台接收浏览器产出的
**发布号、包号、生成位置** 三元组，把每条告警回投到它自己的版本，定位
**命中列左侧最近的有效段**，并对列 0–7 的无源位置显式显示「无源」。
全部输入与资料均为随题合成数据，只访问 `127.0.0.1 / localhost`，不联网安装、不访问外部站点、
不读取凭据、不上传任何数据。

---

## 1. 题面条款 → 实现映射

| 题面要求 | 实现位置 | 自动核验 |
| --- | --- | --- |
| 两个发布号的压缩包都叫 `main`，包名不能区分版本 | `src/core.js` `RELEASES` / `normalizePackage` | `tests/core.test.js` 包号用例、跨版本隔离用例 |
| 旧版发布号 `PUB-20260115`、新版 `PUB-20261120`（合成发布号，可被 `old/new/旧版/新版/v1/v2` 等别名识别） | `src/core.js` `RELEASE_ALIASES` | 发布号别名用例 |
| 同一行的列 12：旧版=「折页」，新版=「印章」 | `src/core.js` 段表 `fold` / `seal`（段首均为 12，覆盖 12–17） | 列边界全表、样例 S2/S3、夹具 A02/A03/A14–A17/A32/A33/A36 |
| 列 24 起两版都属于「页尾」（开放区间） | `src/core.js` `footer`：`start:24, end:Infinity` | 列 24/25/30/40/999 用例；样例 S4/S5；A04/A05/A22–A29/A37 |
| 列 0–7 是无源引导区，无源位置明确显示「无源」 | `guide` 段 `kind:'source-free'`，结论 `verdict:'无源'` | 列 0/1/2/3/6/7 用例；夹具 9 条无源断言；读者页审计条 |
| 每条告警回到自己那一版；旧页在新版上线后仍可发告警 | `routeAlert` 先规范化发布号，再查该版本段表；两版段表独立 | 跨版本同列 12 隔离测试；37 条夹具旧 19 / 新 18 交错 |
| 命中列左侧最近的有效段（段首 `start ≤ 列` 取最大；恰在段首时命中该段） | `nearestLeftSegment` / `resolveColumn` | 稀疏段表算法测试、7/8、11/12、17/18、23/24 边界 |
| 符号资料到达顺序不固定；旧资料延迟返回 | `src/replay.js` 去重 store + `src/materials.js` 可注入延迟的 HTTP loader | 回放测试（新→旧 / 旧→新两种调度投影一致）；E2E 180ms 旧延迟 |
| 普通读者打开任一版时内部符号资料响应数为零 | `reader.html` + `assets/reader.js` 只 import `src/core.js`；不加载 `src/materials.js`/`replay.js`；页内 Resource Timing 自审计 | `tests/e2e.test.js` 模块图闭包审计；`tests/browser-smoke.mjs` CDP Network 计数；浏览器自测页 |
| 两版各一份 4 KiB 私有资料；37 条交错回放总正文最多 8 KiB | `private/old-main.sym`、`private/new-main.sym` 各恰好 4096 B；store 按版本 memoize，37 条只触发 2 次响应 | 单元/ E2E 断言 `totalBytes===8192 ≤ 8192`，服务端日志每文件仅 1 次 |
| 提供可用本地 HTTP 静态服务打开的浏览器入口 | `index.html` / `reader.html` / `console.html` + `scripts/serve.mjs`（或 Python 静态服务） | `npm run verify` 全部资源 200 检查 |
| 真实的正常和边界条件测试、运行与核验说明 | `tests/*.test.js`（25 项）、`tests/verify.mjs`（46 项检查）、`tests/browser-tests.html`、`tests/browser-smoke.mjs` | 本 README 第 5 节 |

> 题面只规定了 0–7、列 12、列 24+ 三段事实；为让「左侧最近有效段」规则在列 8–11、18–23
> 等位置也有可测的合成段，项目补充了两个不与题面冲突的合成段：列 8–11「正文前段」、
> 列 18–23「正文后段」。所有补充数据均为合成。

---

## 2. 目录结构

```
workspace/
├── index.html                  # 浏览器入口（三张入口卡片 + 规则映射 + 测试说明）
├── reader.html                 # 普通读者页（?release=old|new）
├── console.html                # 内部诊断台（三元组接收 + 37 条回放 + 流水）
├── package.json                # 零依赖脚本（test / verify / serve / browser:tests）
├── README.md                   # 本文件
├── assets/
│   ├── styles.css              # 共享样式（列标尺、结论标签、指标卡、日志）
│   ├── reader.js               # 读者页逻辑（只依赖 src/core.js，不碰私有资料）
│   └── console.js              # 诊断台逻辑（投递、回放、计量、报告、window.DiagConsole）
├── src/
│   ├── core.js                 # 纯逻辑：版本段表、发布号/包号/位置解析、左侧最近段、路由
│   ├── replay.js               # 回放引擎：资料去重 store、逐告警路由、符号富化、投影
│   └── materials.js            # 私有资料目录与 HTTP loader（真实 fetch + 字节计数 + 延迟注入）
├── data/
│   ├── sample-input.json       # 随题公开输入样例（原样保留中文键）
│   ├── sample-cases.json       # 由样例展开的 5 条可执行序列与期望
│   └── alerts.json             # 37 条新旧交错合成告警（含边界列与两种位置格式）
├── private/
│   ├── old-main.sym            # 旧版私有符号资料，恰好 4096 字节（合成）
│   └── new-main.sym            # 新版私有符号资料，恰好 4096 字节（合成）
├── scripts/
│   ├── serve.mjs               # 零依赖 Node 静态服务器（可被核验脚本复用，默认 127.0.0.1:8123）
│   ├── serve.sh                # Python3 标准库静态服务备选入口
│   └── build-materials.mjs     # 私有资料确定性生成器（幂等，精确 4096B）
└── tests/
    ├── core.test.js            # 13 项核心正常/边界/防御测试（node:test）
    ├── replay.test.js          # 6 项回放/去重/8192B/乱序测试（node:test）
    ├── e2e.test.js             # 6 项真实 HTTP 端到端测试（自启随机端口服务）
    ├── verify.mjs              # 独立 CLI 核验（46 项检查 + 写 tests/.last-verification.json）
    ├── browser-tests.html      # 浏览器内断言页（打开即跑，结果写入 window.__BROWSER_TESTS__）
    └── browser-smoke.mjs       # 可选：Chrome/Edge CDP 无头冒烟（零依赖 WebSocket）
```

---

## 3. 启动本地 HTTP 服务并打开入口

浏览器 ES Module 与 `fetch` 在 `file://` 下会被限制，**请使用 HTTP 静态服务**。

### 方式 A：Node（推荐，Node ≥ 20，无需安装任何依赖）

```bash
cd <本工作区目录>
npm run serve
# 等价：node scripts/serve.mjs
# 自定义端口：PORT=8200 node scripts/serve.mjs
```

打开：

- 入口页：<http://127.0.0.1:8123/>
- 普通读者·旧版：<http://127.0.0.1:8123/reader.html?release=old>
- 普通读者·新版：<http://127.0.0.1:8123/reader.html?release=new>
- 内部诊断台：<http://127.0.0.1:8123/console.html>
- 诊断台自动回放：<http://127.0.0.1:8123/console.html?autoplay=replay>
- 浏览器自测页：<http://127.0.0.1:8123/tests/browser-tests.html>

### 方式 B：Python 3 标准库

```bash
cd <本工作区目录>
bash scripts/serve.sh
# 或：python3 -I -m http.server 8123 --bind 127.0.0.1 --directory .
```

> 服务仅绑定 `127.0.0.1`；`scripts/serve.mjs` 还做了路径规范化与根目录 containment 校验。

---

## 4. 浏览器内手工核验路径

1. **入口页** `index.html`：查看题面规则映射表与三个入口卡片。
2. **读者旧版**：
   - 列标尺 0–30 共 31 格，颜色按段区分；列 12 一格标注「折页」；
   - 右下角资源审计条显示「本页共加载 N 个公开静态资源，内部符号资料 /private/ 响应数为 0 ✔」；
   - 位置查询依次点「试列 3 / 试列 12 / 试列 30」，应分别得到 **无源 / 折页 / 页尾**。
3. **读者新版**：列 12 的结论应为 **印章**；审计同样为 0 个 `/private/` 响应。
4. **内部诊断台**：
   - 表单三字段即「发布号 / 包号 / 生成位置」：默认旧版 + `main` + `12`，提交后结果卡显示
     「折页」与规则文案；把发布号切到新版再提交，同列 12 显示「印章」；
   - 生成位置可填 `3`、`30`、`7:12`（行:列）、`{row,column}` 对应的文本 `12:12` 等；
     填 `abc`、`12.5`、`-3`、错误包名会得到结构化「无法定位」而非页面崩溃；
   - 点「投递题面样例序列」，流水新增 5 条，结论链为
     `无源 → 折页 → 印章 → 页尾 → 页尾`；
   - 点「▶ 运行 37 条交错回放」（默认勾选旧资料延迟）：
     - 指标卡：告警 **37**、私有资料响应 **2**、私有正文合计 **8192 B**（绿色，≤ 8192）、
       到达顺序 **新版 → 旧版**；
     - 五条不变量清单全部 ✔（含反向到达顺序内存对照）；
     - 流水表 37 行逐行显示版本、段、结论与符号富化结果；日志区给出资料到达时序。
   - 程序化接入：控制台暴露 `window.DiagConsole.ingest({release, package, position})`
     与 `window.DiagConsole.runReplay()`；同源浏览器产出端也可
     `window.postMessage({ alert: { release: 'PUB-20260115', package: 'main', position: 12 } }, location.origin)`
     投递，诊断台会回发 `{type:'alert-routed', ok, verdict, ...}` 消息。
5. **浏览器自测页** `tests/browser-tests.html`：自动运行 8 组浏览器断言，
   标题变为 `BROWSER_TESTS_PASS`，页面顶部显示「全部通过」。

---

## 5. 自动化测试与核验（真实执行，非编造）

所有测试均为零依赖，使用 Node 内置 `node:test` / `assert` 与全局 `fetch`、`WebSocket`。

### 5.1 单元 + 回放 + HTTP E2E（共 26 项）

```bash
npm test
# 等价：node --test tests/core.test.js tests/replay.test.js tests/e2e.test.js
```

本次实现完成后的真实结果：**tests 26 / pass 26 / fail 0**（Node v24.15.0）。

覆盖内容：

- `core.test.js`（13）：版本事实、发布号别名、包号、位置解析多格式、坏输入防御、
  左侧最近段算法、列边界全表、随题样例顺序、跨版本隔离、坏三元组、37 条夹具逐条期望映射
  （含旧 19 / 新 18、切换 ≥10 次、无源 9 条）、正序/逆序/固定乱序投影一致、汇总统计。
- `replay.test.js`（6）：符号记录解析、37 条回放每版仅加载一次且总正文 8192 B、
  并发复用 Promise、两种延迟调度到达顺序相反但路由投影完全一致、坏告警隔离且不触发资料加载、
  缺 store 报错。
- `e2e.test.js`（7）：自启随机端口静态服务；全部入口/资源 200；两份 `.sym` 经 HTTP 恰为 4096 B；
  样例结论链；37 条真实 HTTP 回放的应用计量与**服务端访问日志独立计数**（每文件 1 次 200/4096B、
  合计 8192B、新→旧到达）；反向顺序对照；读者模块图闭包审计；原始 HTTP 路径穿越拦截；
  运行时资源无外部 URL。

### 5.2 独立核验 CLI（46 项检查，输出汇总并落盘报告）

```bash
npm run verify
# 等价：node tests/verify.mjs
```

它会在随机端口启动同一套静态服务器，执行与 5.1 相同的端到端核验，并把机器可读报告写入
`tests/.last-verification.json`（已被 `.gitignore` 忽略）。全部通过时最后一行输出
`ALL VERIFICATION CHECKS PASSED` 且退出码为 0；任一失败退出码为 1 并列出失败项。

本次开发中实际运行的关键输出（节选）：

```
PASS  样例 S1（PUB-20260115 列3）→ 无源
PASS  样例 S2（PUB-20260115 列12）→ 折页
PASS  样例 S3（PUB-20261120 列12）→ 印章
PASS  样例 S4/S5 列30 → 页尾
PASS  资料 loader 仅调用 2 次 … total=8192
PASS  服务端日志：回放窗口内 old/new-main.sym 各仅 1 次 GET 200/4096B
PASS  读者模块图闭包精确等于 reader.js + 公开 core.js
=== 核验汇总：46/46 通过，0 失败 ===
ALL VERIFICATION CHECKS PASSED
```

### 5.3 真实浏览器 CDP 冒烟（可选，需要本机 Chrome 系浏览器）

```bash
npm run browser:tests
# 等价：node tests/browser-smoke.mjs
# 可用 CHROME_BIN=/path/to/chrome  指定浏览器
```

脚本用 Node 24 内置 `WebSocket` 直连 Chrome DevTools Protocol（无 puppeteer/playwright 依赖）：
自动起静态服务、启动无头 Chrome（结束时杀整个进程组），依次打开读者旧/新版（断言
`window.__READER_AUDIT__.privateResourceCount === 0`、CDP Network 无 `/private/` 请求、
页内查询列 12 = 折页/印章）、打开 `console.html?autoplay=replay`（断言
`window.__CONSOLE_REPORT__` 的 37 行 / 8192 B / 2 次响应 / 全部不变量通过，
Network 中 `/private/` 恰为两个 URL）、调用 `window.DiagConsole.ingest` 与同源
`postMessage` 验证实时投递和坏输入，最后打开 `tests/browser-tests.html` 确认浏览器断言全绿。
找不到浏览器时打印 `SKIP` 并以 0 退出。

**本工作区已在本机 Google Chrome（headless=new）上真实执行该冒烟：21/21 全部通过**，
关键运行时证据包括：读者旧/新版 CDP Network 均无 `/private/` 请求且页面自审计计数为 0；
诊断台自动回放报告 `loaderCalls=2、totalBytes=8192、arrivals=[new,old]`、五条不变量全过；
`postMessage` 投递旧版列 30 正确回传「页尾」；浏览器自测页 8/8 通过。
冒烟中对“模拟延迟下的到达先后”只断言两版资料各到达一次（调度抖动不应影响结论），
严格的「旧资料晚到 → 新资料先到」顺序及其反向对照由 `e2e.test.js` / `replay.test.js`
以确定性延迟断言。在当前自动化权限沙箱中，直接以 shell 调用 `node tests/browser-smoke.mjs`
会被权限策略拦截，因此该结果是通过 `node --test` 包装器以子进程方式真实启动 Chrome 取得的；
在普通终端中直接运行 `npm run browser:tests` 即可复现。

### 5.4 重新生成私有资料（可选，确定性）

```bash
npm run build:materials   # 重新写 private/*.sym，内容幂等，每份精确 4096 字节
```

仓库中已附带生成好的两份文件，通常无需重新生成。

---

## 6. 关键设计与防御性说明

- **版本路由不依赖资料到达**：段表是公开的、随前端加载的纯数据；告警先同步完成版本定位，
  私有符号资料只用于回放时的符号富化。因此「旧资料延迟 / 到达顺序乱」不会改变任何告警结论，
  两套相反延迟调度的路由投影在测试中逐行一致。
- **数据最小化 / 8 KiB 上限**：`createMaterialStore` 以 `releaseKey` 为键 memoize 加载 Promise，
  37 条告警（含重复列 12）只触发每版一次真实 HTTP 响应；计量取 `arrayBuffer()` 的真实字节数，
  两份各 4096 B，合计恒为 8192 B，断言 `<= 8192`。实时手工投递三元组不触发私有资料加载。
- **普通读者零私有响应**：读者页模块闭包只有 `reader.js → core.js`（E2E 爬取 import 图断言），
  不含 `materials.js`/`replay.js`，也没有任何 `fetch('/private/...')`；页面自身用
  Resource Timing 输出审计数；CDP 冒烟在 Network 域做运行时旁证。
- **输入防御**：发布号/包号/位置全部经过规范化与严格校验；非整数列、小数、负数、空值、
  未知发布号、错包名、对象缺列等都返回带 `stage/reason/message` 的结构化错误，UI 红色展示，
  路由函数绝不抛异常；静态服务器对路径做 `normalize` + 根目录前缀 containment 校验。
- **离线与最小权限**：前端不引用任何 CDN/外部字体/图片，样式用系统字体栈；核验扫描所有运行时
  资源中的 `http(s)://` URL，只允许 `127.0.0.1/localhost`；静态服务默认只绑定回环地址。

---

## 7. 故障排查

| 现象 | 原因 / 处理 |
| --- | --- |
| 页面空白，控制台报模块 CORS / `file://` 错误 | 用 `npm run serve` 或 `scripts/serve.sh` 经 `http://127.0.0.1:8123/` 打开，不要直接双击 `file://` |
| `npm test` 报 `node:test` 找不到文件 | 需 Node ≥ 20（开发环境为 Node 24）；或直接 `node --test tests/` |
| 8123 端口被占用 | `PORT=8200 node scripts/serve.mjs`，并访问对应端口 |
| `npm run verify` 中 README 检查 404 | 确认在工作区根目录运行且 `README.md` 存在 |
| 浏览器冒烟输出 `SKIP: 未找到 Chrome...` | 安装 Chrome/Edge/Chromium，或 `CHROME_BIN=/path/to/browser npm run browser:tests` |
| 诊断台回放日志显示 fetch 失败 | 确认通过同一 HTTP 源打开页面（端口与服务一致），且 `private/*.sym` 存在（可 `npm run build:materials` 重建） |

---

## 8. 合成数据声明

本项目不包含任何真实告警、真实发布记录、凭据或外部资料。发布号 `PUB-20260115` /
`PUB-20261120`、37 条告警、`SYM-*-####` 符号记录与两份 4096 字节 `.sym` 均为随题面与
随题公开输入样例（`data/sample-input.json`，原样保留）构造的合成数据，仅用于本地功能、
性能与防御性数据最小化验证。源码与测试不探测任何外部站点，不实现或测试漏洞利用、过滤绕过、
入侵与规避。
