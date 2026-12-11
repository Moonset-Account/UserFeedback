# 印版回执领取台 · Referer 来源凭据本地核验实现

本仓库是对随题样例的**本地、合成、可运行**实现，不依赖任何外部服务，也不需要 `npm install`。

- 题面样例输入：两个收件端点分别登记为**印版端**和**匿名端**；当前页路径为 `/desk/private?seat=8`。
- 期望可观察结果：
  1. **印版端**收到的 `Referer` 只含源站并带末尾斜杠，例如 `http://127.0.0.1:8787/`，**不含** `/desk/private` 与 `?seat=8`；
  2. **匿名端**完全收不到 `Referer` 头；
  3. 两个端点都只收到**一次**领取请求；交错请求时回执与收件方一一对应；
  4. 不使用重定向补发，每次领取只有一次请求。

实现方式：页面上的两类领取各自用 `fetch(..., { referrerPolicy })` 显式指定策略——印版端 `"origin"`，匿名端 `"no-referrer"`；本地 Node 服务器同时提供静态入口与两个登记端点，并把每个请求**实际观察到的 Referer 原值**记入台账，供页面面板与自动化测试核验。

---

## 1. 目录结构

```
.
├── package.json            # 脚本入口；零第三方依赖
├── README.md               # 本文件：运行与核验说明
├── server/
│   ├── server.mjs         # 零依赖 HTTP 服务：静态页面 + 领取 API + 台账/重置
│   ├── endpoints.mjs      # 两个登记收件端点及其 Referer 契约（唯一事实来源）
│   └── ledger.mjs         # 内存台账（只保存最小核验字段）
├── public/
│   ├── index.html         # 浏览器入口（/ 与 /desk/private 均返回此页）
│   ├── app.js             # 领取逻辑：按端点契约设置 referrerPolicy、交错领取、台账渲染
│   └── styles.css         # 页面样式
└── test/
    ├── server.test.mjs    # 14 项服务端/协议/边界/性能/CLI 测试（node:test）
    ├── browser-cdp.mjs    # 零依赖 CDP 驱动：启动本机 Chrome 做真实浏览器核验（49 项检查）
    └── browser-cdp.test.mjs # 浏览器套件的 node:test 包装
```

所有标识（稿号 `SYN-DRAFT-20261211-001`、回执号、claimId 等）均为**随题合成数据**。

## 2. 环境要求

- Node.js ≥ 20（开发与实测环境为 Node v24，使用内置 `node:test`、`fetch`、`WebSocket`）。
- 浏览器 E2E 需要本机存在 Google Chrome / Chromium / Edge（macOS 常见路径会被自动探测）；没有浏览器时浏览器测试会明确 `SKIP`，服务端测试不受影响。
- 全程只监听 `127.0.0.1`，只访问 localhost；**不联网安装任何包、不访问外部站点、不读取凭据**。

## 3. 启动浏览器入口

```bash
# 在本仓库根目录
node server/server.mjs
# 或
npm start
```

默认监听 `127.0.0.1:8787`，启动日志会打印样例入口。随后用浏览器打开（请使用与日志一致的 `127.0.0.1` 主机名，以保证“源站”断言可复现）：

```
http://127.0.0.1:8787/desk/private?seat=8
```

可通过环境变量改端口/地址：

```bash
PORT=9000 HOST=127.0.0.1 node server/server.mjs
# 入口变为 http://127.0.0.1:9000/desk/private?seat=8
```

页面上可以：

- 查看预览上下文（路径 `/desk/private`、查询 `?seat=8`、席号 8、合成稿号）；
- 点击 **「领取印版回执」**：向 `/api/receipts/plate/claim` 发一次 POST，请求策略 `origin`；
- 点击 **「匿名领取回执」**：向 `/api/receipts/anonymous/claim` 发一次 POST，请求策略 `no-referrer`；
- 用 **「开始交错领取」** 按 印版→匿名 交替并发 2/4/8/20 次；
- 点击 **「读取服务端台账」**，直接查看服务器记录的每个请求实际 Referer 与契约核对结果。

> 说明：`/desk/private` 是服务端内部映射到 `public/index.html` 的真实 URL 路径，浏览器地址栏与 `location.pathname` 都保持 `/desk/private`，查询串 `?seat=8` 原样保留。

## 4. 自动化测试

### 4.1 服务端协议与边界测试（必跑，无需浏览器）

```bash
npm run test:server
# 等价：node --test test/server.test.mjs
```

当前共 **14 个测试全部通过**，覆盖：

- `/healthz` 与 `/api/registry` 端点登记契约（名称、路径、`referrerPolicy`）；
- 样例路径 `/desk/private?seat=8` 返回入口页，静态资源可加载，`app.js` 中两类策略与 `redirect:'error'`、`credentials:'omit'` 接线存在；
- 路径穿越防护（明文 `/../../etc/passwd` 与编码 `/%2e%2e/...` 均被拒，不泄露文件）；
- 印版/匿名正常领取：201 直接签发回执、无 `Location` 重定向、台账记录与回执字段正确；
- 服务端对“完整泄露 URL”的忠实观察（`contractMet=false`），证明策略边界可被台账发现；
- 8 次交替并发：回执 `kind` 与请求顺序一一对应、回执号唯一、台账计数 4/4；
- 领取端点仅接受 POST（GET → 405 且不入账）；
- 边界与非法输入：坏 JSON → 400；>16KB body → 413；`seat` 为 `-1/0/10000/1.5/'abc'/'   '` → 400；非法 `claimId` → 400；
- 席号边界 `1`、`9999`、数字字符串 `"8"` 正确归一化为数字；
- 防御性数据最小化：请求中夹带 `password/token/cookie/authorization/嵌套字段` 不入库、不回显；台账记录键白名单校验；
- 未知 API/静态路径 404；`POST /api/debug/reset` 清空台账；
- 性能：50 次交错并发全部 201、唯一回执、耗时远低于 5s 预算（实测约 25ms 级）；
- **CLI 冒烟**：以子进程启动 `node server/server.mjs`（即 `npm start` 的真实入口），健康检查、样例页、匿名领取与启动日志均正常。

### 4.2 真实 Chrome 浏览器 E2E（推荐，核验题面核心）

```bash
npm run test:browser          # 直接运行 CDP 套件（独立脚本，退出码反映成败）
# 或纳入 node:test：
npm run test:browser:runner  # node --test test/browser-cdp.test.mjs
```

该测试会：

1. 自动探测本机 Chrome/Chromium（可用 `CHROME_BIN=/path/to/chrome` 覆盖）；
2. 在临时目录启动独立 headless Chrome（`--remote-debugging-port` 指向测试端口，Profile 位于 `.runtime/chrome-cdp-*`，结束自动清理）；
3. 用 CDP 打开**精确样例 URL** `http://127.0.0.1:<端口>/desk/private?seat=8`，等待应用就绪；
4. 通过真实 DOM `click()` 驱动按钮（不是直接调函数），并监听 `Network` 域的 `requestWillBeSent` 与 `requestWillBeSentExtraInfo`；
5. 分 7 个阶段完成 **49 项断言**，本工作区实测全部通过：
   - 页面地址上下文精确为 `/desk/private?seat=8`，席号显示 8；
   - 单次印版点击：CDP 线上请求恰好 1 个 POST、状态 201、无重定向；实际 Referer 严格等于 `http://127.0.0.1:<端口>/`，不含路径/查询；服务端台账同值；页面回执与 DOM 的 `claimId` 与台账关联；
   - 单次匿名点击：恰好 1 个请求、201、无重定向；CDP **实际上线请求头集合（ExtraInfo）中没有 `referer` 键**，服务端台账 `referer=null`，页面回执契约符合；
   - 同一按钮同步双击：首次点击后按钮立即禁用，只发出 1 个请求；
   - 真实「交错领取」按钮 2 轮：恰好 4 个请求，线上顺序为 印版→匿名→印版→匿名；每个印版 Referer 为源站斜杠、每个匿名无 Referer；台账 4 条种类与头全部符合；4 张回执经 `claimId` 与台账逐条正确对应；
   - `burst(10)`：20 次浏览器内并发交错全部成功（实测约 0.4s），CDP 恰好观察到 20 个领取请求（无重试/补发），20 个头策略全部符合，台账 10/10；
   - 页面「读取服务端台账」渲染 20 行、汇总计数与两类 Referer 展示正确；
   - 边界：导航到 `/desk/private?seat=abc`，页面提示非法席号且不崩溃；匿名领取仍恰好 1 个无 Referer 请求，非法席号归一为 `null` 未发送；
   - 全程没有任何指向 `/api/` 的文档级导航（领取从未走跳转）；浏览器无未捕获异常、无 `console.error`。

> CDP 核验细节：在 `no-referrer` 下，Chrome 的 `Network.requestWillBeSent.request.headers` 可能仍带一个 `"Referer": ""` 占位；`Network.requestWillBeSentExtraInfo.headers` 才是真正序列化上线的头集合。测试以 ExtraInfo 为 CDP 裁决，并以**服务端收件端点实际收到的头**（台账）作为最终依据——后者正是题面的可观察结果。

### 4.3 一键运行全部测试

```bash
npm test
# 等价：node --test test/server.test.mjs test/browser-cdp.test.mjs
```

预期：服务端 14/14 通过；浏览器 1/1 测试文件通过（内含 49 项检查）。无浏览器环境时浏览器用例以 `skip` 结束，不会报错。

## 5. 手动核验（可选，用 curl 与 DevTools）

启动服务后，另开终端：

```bash
# 健康检查 / 登记信息
curl -s http://127.0.0.1:8787/healthz
curl -s http://127.0.0.1:8787/api/registry

# 印版端：显式带来源站+斜杠 Referer（模拟浏览器 origin 策略的结果）
curl -s -X POST http://127.0.0.1:8787/api/receipts/plate/claim \
  -H 'content-type: application/json' \
  -H 'Referer: http://127.0.0.1:8787/' \
  -d '{"claimId":"manual-plate-1","draftId":"SYN-DRAFT-20261211-001","seat":8}'

# 匿名端：不带 Referer（curl 默认就不发）
curl -s -X POST http://127.0.0.1:8787/api/receipts/anonymous/claim \
  -H 'content-type: application/json' \
  -d '{"claimId":"manual-anon-1","draftId":"SYN-DRAFT-20261211-001","seat":8}'

# 查看两个端点实际观察到的原始 Referer 与计数
curl -s http://127.0.0.1:8787/api/ledger
```

在浏览器中打开样例页后，按 F12 → Network，分别点击两个领取按钮，检查对应 `claim` 请求：

- 印版请求的 Request Headers 中 `Referer: http://127.0.0.1:8787/`；
- 匿名请求的 Request Headers 中**没有 Referer 行**；
- 每个按钮点击在 Network 中只出现一条 `claim` 请求，状态 `201`，无 3xx；
- 页面底部「服务端观察台账」与上述 curl 结果一致。

## 6. HTTP 契约速查

| 方法与路径 | 说明 | 关键行为 |
| --- | --- | --- |
| `GET /desk/private?seat=8` | 题面样例浏览器入口 | 返回 `public/index.html`，URL 路径/查询保持不变 |
| `GET /` | 同一入口 | 同上 |
| `GET /app.js`、`/styles.css` | 静态资源 | 正确 MIME，`nosniff` |
| `GET /healthz` | 健康检查 | `{ok:true}` |
| `GET /api/registry` | 两个登记端点及策略契约 | 印版 `origin`；匿名 `no-referrer` |
| `POST /api/receipts/plate/claim` | 印版回执领取 | 直接 `201` 回执；台账记录原始 Referer |
| `POST /api/receipts/anonymous/claim` | 匿名回执领取 | 直接 `201` 回执；台账 `referer=null` |
| `GET /api/ledger` | 本地核验台账 | 记录列表 + `{total, plate, anonymous}` 计数 |
| `POST /api/debug/reset` | 清空台账（测试隔离用） | 仅本地合成环境使用 |

领取请求体（最小字段，未知字段忽略且不落库）：

```json
{ "claimId": "uuid-或-本地相关编号", "draftId": "SYN-DRAFT-20261211-001", "seat": 8 }
```

响应中的 `receipt.source` 回显端点观察到的 `referer`、`refererPresent`、契约名与 `contractMet`，供页面与测试直接判定。

## 7. 设计要点与题面逐条对应

| 题面要求 | 实现与核验 |
| --- | --- |
| 预览地址带内部稿号与校对席编号，样例路径 `/desk/private?seat=8` | 页面解析 `seat`（及可选 `draft`）；服务端将 `/desk/private` 映射到入口页但不改写地址；E2E 精确校验 `location` |
| 印版端点必须收到只含源站的 Referer（源站+末尾斜杠） | 印版 fetch 指定 `referrerPolicy:'origin'`；浏览器实测线上头与台账均为 `origin + '/'`，无路径/查询 |
| 匿名端点必须完全收不到该头 | 匿名 fetch 指定 `referrerPolicy:'no-referrer'`；CDP ExtraInfo 无 referer 键，服务端 `req.headers.referer` 不存在 → 台账 `null` |
| 路径和查询均不能离开页面 | 上述头值断言明确不含 `/desk/private`、`seat=8`；并以“完整泄露 URL”用例证明台账能识别违约 |
| 两种回执交错请求都得到对应收件方回执 | 真实按钮 4 连交错 + `burst(10)` 20 连并发；按 `claimId` 与 `kind` 逐条关联，DOM/状态/台账三方一致 |
| 不接受重定向补发 | 领取使用 `fetch` 且 `redirect:'error'`；服务端领取路由永不返回 3xx；CDP 断言无 `sawRedirect`、无 `/api` 文档导航；协议测试断言无 `Location` |
| 每次领取只准一次请求 | 按钮点击后同步禁用 + 事件守卫；CDP 按阶段精确计数（1/1/1/4/20）；双击只产生 1 个请求；服务端每请求一条台账 |
| 正常与边界条件测试 | 14 项协议测试 + 49 项浏览器检查，含非法参数、超大 body、穿越、双击、高并发、非法 seat 等 |
| 性能与防御性数据最小化 | 50 次服务端并发 < 5s（实测约 25ms）；20 次浏览器并发约 0.4s；请求仅 3 个字段、`credentials:'omit'`、不存储 Cookie/UA/Authorization、台账键白名单、body 16KB 上限、静态路径穿越防护、安全响应头 |

## 8. 合规与边界声明

- 仅使用随题合成样例与本仓库虚构标识；不映射、不探测任何真实飞书/外部站点或凭据。
- 依赖仅为 Node.js 内置模块；测试浏览器为本机已安装的 Chrome，由测试脚本以独立临时 Profile 启动，不读取用户 Profile、不访问网络。
- 本实现只做本地前端功能、性能与数据最小化验证；不包含也不需要任何漏洞利用、过滤绕过、入侵或规避内容。
- `.runtime/`（测试临时 Profile、日志）与 `node_modules/` 均在 `.gitignore` 中。

## 9. 故障排查

- **端口 8787 被占用**：`PORT=<其他端口> npm start`，并使用日志打印的新地址。
- **浏览器测试 SKIP**：未在标准路径找到 Chrome；设置 `CHROME_BIN="/path/to/Chrome" npm run test:browser:runner`。
- **macOS 下看到 Rosetta / CVDisplayLink / mach port 警告**：本机 Chrome 为 x64 版本经 Rosetta 运行时的常见日志，不影响 CDP 与 Referer 行为核验；测试已加 `--no-sandbox --disable-gpu` 等稳定参数。
- **浏览器测试较慢**：与机器上其他 Chrome/E2E 进程争用资源有关；断言均带超时与轮询，失败时会打印 CDP 头集合与 Chrome 日志尾部。
- **想换主机名验证**：用 `localhost` 打开时，请让服务端以对应主机监听（`HOST=localhost`），并以浏览器实际 `location.origin + '/'` 作为期望 Referer；测试本身始终按实际 origin 动态断言。
