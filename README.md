# 两席同名 PNG · Resource Timing / Timing-Allow-Origin 本地对照实现

本题在一个独立空工作区内实现题面：本机三个不同端口提供
**素材源（同一张 2 像素宽 PNG）**、**获准诊断的制作席**、**普通读者席**；
同一幅图在两席都能解码为 2 像素宽；制作席浏览器能从 Resource Timing 读到
**真实响应起点（`responseStart > 0`）与真实响应正文长度（`encodedBodySize` /
`decodedBodySize > 0`）**，普通席仍可看图，但这两项（及 `transferSize`）
按浏览器跨源计时规范必须为 **0**。两席访问次序可交换，素材换修订后约定不变；
每席每版只有一次素材请求，不按席复制图片、不发探针请求。

全部输入为脚本内生成的合成 PNG，全部流量只走 `127.0.0.1`；
**零第三方依赖、不联网安装、不访问外部目标、不读取凭据**。

---

## 1. 原理：为什么两项计时会变成 0

浏览器的 `PerformanceResourceTiming` 对跨源资源执行
*Timing-Allow-Origin 检查*：

| 字段 | 制作席（响应带 `Timing-Allow-Origin: *`） | 普通席（不带 TAO，跨源观察） |
|---|---|---|
| 图片解码 `naturalWidth` | `2` | `2`（解码不受 TAO 影响） |
| `responseStart` | 真实毫秒时间戳，`> 0` | `0`（被规范裁剪） |
| `encodedBodySize` | 真实 PNG 正文字节数，`> 0` | `0` |
| `decodedBodySize` | 真实字节数，`> 0` | `0` |
| `transferSize` | 真实传输字节，`> 0` | `0` |
| `startTime` / `duration` | 可见 | 仍可见（不在裁剪清单内） |

本实现把差异放在**席位边缘响应头**上：

- 制作席 `:9202/frame.png` 由席位代理素材源，并输出
  `Timing-Allow-Origin: *`（题面中的“获准诊断”）；
- 普通席 `:9203/frame.png` 走同一套代理，但**故意不输出**
  `Timing-Allow-Origin`；
- 静态核验入口 `web/index.html`（可由任意本地静态服务打开）从另一个源
  跨源加载两席图片，因此观察到的正是上表的公开样例结果。

页面**只用 `<img>` 自身的那次加载**产生的 Resource Timing 条目读数，
不再用 `fetch()` 二次拉取图片量长度——那会构成第二个请求、突破配额。

## 2. 端口与进程拓扑

| 角色 | 默认地址 | 职责 |
|---|---|---|
| 静态核验入口（浏览器入口） | `http://127.0.0.1:9200/index.html` | 纯静态 `web/`；交错两席、读计时、出 PASS/FAIL |
| 素材源 | `http://127.0.0.1:9201` | 唯一 PNG 字节源 `/media/frame.png`；修订切换与计数控制 |
| 制作席 | `http://127.0.0.1:9202` | 看图页 `/studio.html`；`/frame.png` 代理回源 + `TAO: *` |
| 普通读者席 | `http://127.0.0.1:9203` | 看图页 `/reader.html`；`/frame.png` 代理回源、无 TAO |

三个 HTTP 来源是三个独立 TCP 监听（端口不同即不同源）。两个席位都**服务端
回源**素材源（按修订的内存缓存 + 并发单飞），不在各席目录里复制整张图片；
代理回源时不转发任何浏览器请求头或凭据，只取合成 PNG 并做 IHDR 宽度校验。

端口可用环境变量覆盖：`PORT_PORTAL / PORT_SOURCE / PORT_STUDIO / PORT_READER`
（以及 `HOST`，默认 `127.0.0.1`）。

### 修订（revision）

- `r1`：2×2 RGB 合成 PNG（含 `tEXt revision=r1`）；
- `r2`：2×4 RGB 合成 PNG（含 `tEXt revision=r2`），字节数与 r1 不同，
  但宽度严格保持 2。

同名路径始终是 `/frame.png`（素材源侧为 `/media/frame.png`）；
切换修订只改服务端当前字节，配合 `Cache-Control: no-store` 保证换版后重新取图。

## 3. 目录结构

```
.
├── package.json            # 仅脚本，无 dependencies
├── run.sh                  # 后台启停/日志：bash run.sh [start|stop|logs|status]
├── README.md               # 本文件
├── lib/
│   └── png.mjs             # 零依赖 PNG 编码器 + IHDR 解析（合成 2px 素材）
├── servers/
│   ├── launch.mjs          # 一键启动 9200/9201/9202/9203 四个监听
│   ├── http-util.mjs       # JSON/静态文件/穿越防护/HTTP 工厂
│   ├── state.mjs           # 当前修订 + 每席每版请求/回源计数 + 代理缓存
│   ├── source.mjs          # 素材源（PNG、/control/revision、/control/reset、状态）
│   ├── seat.mjs            # 制作席/普通席工厂（代理 + TAO 策略 + 看图页静态）
│   └── portal.mjs          # web/ 的纯静态服务
├── web/                    # 浏览器入口（纯静态，可被任意静态服务器托管）
│   ├── index.html          # 两席资源计时核验台（自动执行 + 可见报告 + JSON）
│   ├── app.js              # 交错单次取图 + Resource Timing 断言矩阵
│   ├── styles.css
│   ├── studio.html         # 制作席看图页（:9202 同源）
│   ├── reader.html         # 普通席看图页（:9203 同源）
│   ├── seat.js / seat.css
└── test/
    ├── cdp.mjs             # 零依赖 Chrome DevTools Protocol 客户端（Node 内置 WebSocket）
    └── verify.mjs          # 真实浏览器 + HTTP + 配额 + 修订 + 边界的完整核验
```

## 4. 快速开始（手动浏览）

要求：Node.js >= 20（开发机实测 Node v24.15.0）；浏览器核验需要本机
Google Chrome / Chromium / Edge（测试脚本自动探测，也可用 `CHROME_BIN` 指定）。

```bash
# 方式 A：后台启动全部服务（日志在 .run/launch.log，PID 在 .run/launch.pid）
bash run.sh            # 等价 bash run.sh start
bash run.sh status
bash run.sh logs       # 跟踪日志
bash run.sh stop

# 方式 B：前台启动（Ctrl+C 停止）
node servers/launch.mjs
```

然后用浏览器打开：

- **核验入口（推荐，对应公开样例）**：<http://127.0.0.1:9200/index.html>
  页面加载后自动执行一轮；可切换“制作席先 / 普通席先（交换次序）”后点
  “重新执行一次核验”。每张图以最近邻放大显示（96px 宽），
  但 `naturalWidth` 始终是 `2`。
- 制作席看图页：<http://127.0.0.1:9202/studio.html>
- 普通席看图页：<http://127.0.0.1:9203/reader.html>

### 用任意本地静态服务单独打开入口（题面要求的静态入口）

`web/` 是纯静态目录，也可以完全不经过本项目的 Node 静态服务：

```bash
cd web
python3 -I -m http.server 9300 --bind 127.0.0.1
# 打开 http://127.0.0.1:9300/index.html
# 若席位仍在默认端口 9202/9203，页面默认地址可直接用；
# 端口不同时用参数覆盖：
#   http://127.0.0.1:9300/index.html?order=reader-first\
#     &studio=http://127.0.0.1:9202/frame.png\
#     &reader=http://127.0.0.1:9203/frame.png
```

## 5. 切换修订与交换次序（手动复现题面）

```bash
# 切到 r2（同名 /frame.png，字节变为 2x4 新 PNG）
curl -s -X POST http://127.0.0.1:9201/control/revision \
  -H 'Content-Type: application/json' -d '{"rev":2}'

# 清零计数/缓存（不改变当前修订则带 keepRevision）
curl -s -X POST http://127.0.0.1:9201/control/reset \
  -H 'Content-Type: application/json' -d '{}'

# 查看每席每版浏览器请求数 / 回源数
curl -s http://127.0.0.1:9202/api/quota
curl -s http://127.0.0.1:9203/api/quota
curl -s http://127.0.0.1:9201/control/state
```

浏览器侧用 URL 参数复现两种访问次序：

- 制作席先（基线）：`http://127.0.0.1:9200/index.html?order=studio-first`
- 普通席先（题面交换）：`http://127.0.0.1:9200/index.html?order=reader-first`

`app.js` 对每个席位只使用卡片中同一个 `<img>` 并只赋一次 `src`；
报告里的“本次资源条目数”必须各为 `1`。页面同时把完整结果挂在
`window.__MATRIX_RESULT__`，等待 Promise 为 `window.__matrixPromise`。

## 6. 自动化测试（真实正常 + 边界条件）

```bash
npm test            # = node test/verify.mjs
# 或不经过 npm： node test/verify.mjs
```

`test/verify.mjs` 会：

1. 在**随机空闲端口**自管启动 `servers/launch.mjs`（结束自动清理），
   也可用 `node test/verify.mjs --external` 复用 `bash run.sh` 已在
   9200–9203 启动的默认实例；
2. 用 Node `fetch` 做 HTTP 断言：四源健康、PNG 签名与 IHDR 宽度=2、
   三源字节逐字节一致、`Content-Length` 相符、
   制作席 `Timing-Allow-Origin: *` / 普通席无该头、r1↔r2 换版字节变化、
   非法修订 `rev=9` 返回 400 且当前修订不变、未知路径 404、
   原始与编码路径穿越均被拦截；
3. 启动本机 Chrome（headless，经 CDP，无需 puppeteer/playwright），
   打开静态入口，按 **2 种次序 × 2 个修订 = 4 个矩阵场景**断言：
   两席 `naturalWidth===2`；制作席 `responseStart>0`、
   `encodedBodySize/decodedBodySize>0` 且
   `encodedBodySize === 该修订 PNG 真实字节数`；普通席
   `responseStart===0` 且三个正文字段全 0；每席资源条目数=1；
   页面无 JS 异常/控制台错误；
4. 每个场景后读取席位 `/api/quota`，断言
   **每席该修订浏览器请求恰好 1 次、席位回源素材源恰好 1 次**；
5. 额外拉起 `python3 -I -m http.server` 托管 `web/`，从该静态源跑一轮矩阵，
   证明入口不依赖本项目 Node 静态服务；
6. 分别打开 `:9202/studio.html` 与 `:9203/reader.html`，断言图片解码 2px、
   无 JS 错误，并截图。

产物：

- 机器可读报告：`test/reports/verify-report.json`（含每个检查项与各场景完整计时值）；
- 截图：`test/reports/shots/matrix-*.png`、`seat-studio.png`、`seat-reader.png`；
- 控制台同时打印 `PASS/FAIL` 汇总；有任何失败时进程退出码为 `1`。

> 说明：测试只连接 `127.0.0.1` 与本机 Chrome；不会安装依赖或访问外网。
> 若机器没有 Chrome，可设置 `CHROME_BIN=/path/to/chrome`，或按第 4/5 节
> 用浏览器手工核验页面上的 PASS 面板与 curl 头部。

## 7. 手动 curl 核验（不打开浏览器也能验证服务端约定）

```bash
# 制作席：必须能看到 Timing-Allow-Origin: *，正文是 2px 宽 PNG
curl -sS -D - -o /tmp/studio.png http://127.0.0.1:9202/frame.png \
  | grep -iE 'HTTP/|timing-allow-origin|content-type|content-length|x-asset-revision'
xxd -l 24 /tmp/studio.png        # 偏移 16-19 为宽度（00 00 00 02）

# 普通席：响应头中没有 Timing-Allow-Origin，正文同为 2px 宽 PNG
curl -sS -D - -o /tmp/reader.png http://127.0.0.1:9203/frame.png \
  | grep -iE 'HTTP/|timing-allow-origin|content-type|content-length'
cmp /tmp/studio.png /tmp/reader.png   # 同一修订下两席字节完全相同
```

浏览器侧最终应看到：

- 核验台总判定绿色 **PASS**；
- 制作席卡片：`responseStart` 为正数毫秒、`encodedBodySize` 等于 PNG 字节数；
- 普通席卡片：两项均显示 `0（跨源未授权，字段被裁剪）`；
- 两张放大图视觉上都是 2 像素图案（`naturalWidth = 2`）。

## 8. 配额与“不复制图片 / 不发探针”的对应关系

- 浏览器侧：核验台每个席位每轮只有一个 `<img>`、一次 `src` 赋值；
  不创建 `fetch`/`XHR`/第二个 `Image` 来量长度；
  测试用 Resource Timing 条目数与服务端 `seatBrowserHits` 双重证明每席每版 1 次。
- 服务端侧：席位不保存按席复制的素材文件，只把对素材源的回源字节放在
  按修订的内存缓存中（单飞合并并发），`seatUpstreamHits` 证明每席每版
  至多 1 次回源；切换修订产生新的缓存键与新的一轮配额。
- 次序交换（reader-first / studio-first）与修订切换在测试中各自使用
  独立场景并在场景间清零计数，因此每个“席 × 版 × 次序 trial”都严格满足 1 次配额。

## 9. 故障排查

- **端口占用**：`bash run.sh stop` 后重试，或用 `PORT_PORTAL=9300 ... node servers/launch.mjs`
  换端口；CDP 测试默认使用随机空闲端口，不受影响。
- **Chrome 启动失败**：设置 `CHROME_BIN` 为浏览器可执行文件路径；
  也可直接打开 `http://127.0.0.1:9200/index.html` 手工核验。
- **浏览器仍显示旧修订**：素材与席位响应均带 `Cache-Control: no-store`，
  自动化还会禁用缓存；手工核验时强制刷新（Cmd+Shift+R）即可。
- **想确认计时确实来自 TAO 而非同源**：核验台页面源（:9200 或 python 静态端口）
  与两个素材端口不同源；也可在 DevTools Console 执行
  `performance.getEntriesByName('http://127.0.0.1:9202/frame.png')[0]`
  与 `...9203/frame.png...` 对比字段。

## 10. 安全与数据最小化边界

- 仅绑定 loopback；所有输入为仓库内确定性合成 PNG 与测试控制参数；
- 代理不转发请求头/Cookie/凭据，不记录任何外部数据；
- 静态处理器做目录收敛与穿越拦截，测试包含原始/编码穿越用例；
- 不实现、不测试任何漏洞利用、过滤绕过或入侵行为；本项目只是
  Resource Timing 跨源计时约定的本地功能演示与验证。
