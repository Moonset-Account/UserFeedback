# 校版页标尺模块 · 双入口版本缓存与发行替换核验（合成环境）

本工作区按飞书原始题面实现一个可在本地浏览器打开的校版页，并提供**真实 Chrome + CDP**
的端到端核验与 Node 单元/边界测试。全部输入均为合成数据，只访问 `127.0.0.1`，
**零第三方依赖、无需联网安装**。

## 1. 题面要求与验收不变量

校版页的**主工具栏**与**快捷面板**有两个「标尺」入口，可能在同一时刻打开同一个标尺模块。

- 第一版（v1）资源能被浏览器正常下载（HTTP 200，`text/javascript`），但模块在**顶层求值阶段抛错**；
  两个入口都只能提示「标尺模块本版暂不可用」。
- 发行切换到第二版（v2）后，**原页面不刷新**的下一次打开，两个入口都必须取得第二版的
  **真实导出标识** `ruler-core@2.1.0+synth-uid49679`，且**不能沿用前一版的失败结果**。
- 一次冷会话包含二三十次重复打开与一次发行替换；**包含失败响应在内，浏览器实际请求
  标尺模块的总次数最多 2 次**（本实现的实测序列恰好为 2：v1 一次求值失败、v2 一次成功）。

实测冷会话序列（`test/e2e-browser.mjs` 自动执行）：

| 阶段 | 操作 | 模块请求 | 结果 |
| --- | --- | --- | --- |
| 1 | v1 下两入口同一同步时刻并发打开 | `v1/ruler.js` #1（HTTP 200，求值抛 `RULER_V1_EVAL_FAILURE`） | 两入口均「本版不可用」，在途合并 1 次 |
| 2 | v1 下交替入口重复打开 26 次 | 不新增（失败按版本缓存命中 26 次） | 26/26 复用同一求值错误 |
| 3 | 测试控制口把发行指针 `v1 → v2` | — | 清单即时指向 v2 |
| 4 | 换版后下一次，两入口再次并发打开 | `v2/ruler.js` #2（HTTP 200，真实导出） | 两入口均取得同一 v2 标识，渲染 21 个刻度 |
| 5 | v2 下重复 4 次 + 性能批次 30 次 | 不新增（成功缓存命中 34 次） | 标识始终一致；加载器缓存命中合计 60 次 |
| 6 | 关闭面板后从工具栏重开 | 不新增 | 直接呈现 v2 缓存模块 |

最终三方对账完全一致：**服务器请求日志 = 2，Chrome CDP 网络事件 = 2，页面加载器 `moduleLoads = 2`**。

最近一次本机核验环境：Node `v24.15.0`、Google Chrome `158.0.8127.90`（macOS），
E2E 52 项断言全部通过（约 10 秒）；加载器单元测试 8 项、服务器冒烟 1 项全部通过。

## 2. 快速开始

要求：Node.js ≥ 20（用到内置 `node:test`、全局 `fetch`/`WebSocket`）；
本机装有 Chrome/Chromium（自动探测 `/Applications/Google Chrome.app` 等常见路径，
也可用环境变量 `CHROME_BIN=/path/to/chrome` 指定）。

```bash
# 一键核验：加载器单元/边界测试 + 服务器冒烟 + 真实 Chrome E2E（推荐）
npm test

# 只跑加载器状态机单元测试与服务器冒烟
npm run test:unit

# 只跑真实 Chrome E2E（等价于 npm test 的第二阶段，退出码 0/1）
npm run test:e2e

# 以 node:test 包装形式运行 E2E
npm run test:e2e:runner
```

`npm test` 不需要 `npm install`（`package.json` 没有任何依赖）。E2E 会在随机端口
启动内置静态/控制服务器、启动一个使用临时用户目录的无头 Chrome、执行完整序列并自动清理。

## 3. 浏览器手动入口

```bash
npm start            # 默认 http://127.0.0.1:8123/index.html
# 端口被占用时会自动向后尝试 8124–8143；也可：PORT=8200 npm start
```

用浏览器打开 `http://127.0.0.1:8123/index.html`，即可看到校版页：

- 顶栏「主工具栏 → 标尺」按钮（`#toolbar-ruler-btn`）；
- 右侧「快捷面板 → 标尺」条目（`#quick-ruler-btn`）；
- 两个入口共用同一个标尺面板与同一个加载器；底部「合成验证控制台」实时显示
  发行版本、加载次数、缓存命中、在途合并与事件日志。

手动复现发行替换（服务器内置测试控制口，仅绑定 127.0.0.1）：

```bash
# 初始为 v1：在页面上点「同时打开两入口」或分别点两个标尺入口
#   → 两入口提示本版暂不可用，DevTools Network 中只有 1 个 v1/ruler.js（200）
# 模拟一次发行替换：
curl -X POST http://127.0.0.1:8123/__test/release \
  -H 'content-type: application/json' -d '{"version":"v2"}'
# 回到原页面，再次点「同时打开两入口」
#   → 两入口都显示导出标识 ruler-core@2.1.0+synth-uid49679，
#     Network 中新增且仅有 1 个 v2/ruler.js；模块请求总数 = 2
# 查看权威请求计数：
curl http://127.0.0.1:8123/__test/state
```

底部控制台的「重复打开 26 次」按钮会走与真实点击完全相同的 `openRuler` 流程，
可直观看到重复打开不再产生模块请求。

### 纯静态服务（无控制口）的替代方式

也可以用任意静态服务器打开 `public/` 目录，例如：

```bash
python3 -m http.server 8124 --directory public
# 打开 http://127.0.0.1:8124/index.html
# v1 阶段后，用 v2 清单夹具覆盖当前清单来模拟发行替换（清单以 no-store 读取）：
cp public/release/ruler-release.v2.json public/release/ruler-release.json
# 回到原页面再次打开标尺 → 取得 v2 真实导出
```

> 说明：Node 服务器对 `.js` 显式下发 `text/javascript; charset=utf-8`，并对清单/模块
> 统一 `Cache-Control: no-store`；加载器自身的会话缓存与在途去重才是请求次数上限的保证。

## 4. 目录结构

```
workspace/
├── package.json                 # 零依赖脚本：test / start / test:unit / test:e2e
├── README.md                    # 本文件（运行与核验说明）
├── .gitignore
├── public/                      # 浏览器入口与全部前端资源（静态根）
│   ├── index.html               # 校版页：主工具栏 + 快捷面板 + 共用标尺面板 + 验证控制台
│   ├── styles.css
│   ├── favicon.svg
│   ├── app/
│   │   ├── page.js              # 页面装配：两入口唯一共用 openRuler、UI 渲染、window.__rulerE2E 钩子
│   │   ├── ruler-loader.js      # 核心：版本化键缓存 + 在途合并 + 按版本缓存终态（成功/失败）
│   │   └── release.js           # 每次打开 no-store 读取发行指针
│   ├── modules/ruler/
│   │   ├── v1/ruler.js          # 合成故障 v1：HTTP 200 可下载，顶层 throw RULER_V1_EVAL_FAILURE
│   │   └── v2/ruler.js          # 合成修复 v2：真实导出 RULER_EXPORT_ID / createRuler（21 刻度）
│   └── release/
│       ├── ruler-release.json    # 发行清单夹具（current=v1，含 v1/v2 描述）
│       └── ruler-release.v2.json# 纯静态模式下手工换版用的 v2 清单
├── server/
│   └── static-server.mjs         # 零依赖静态服务 + 动态发行指针 + /__test 控制口 + 模块请求计数
├── test/
│   ├── loader.test.mjs          # 加载器状态机 8 项单元/边界测试（假传输，含完整冷会话计数序列）
│   ├── server-smoke.test.mjs     # HTTP/MIME/清单/控制口/夹具语义/路径穿越 冒烟
│   ├── cdp-client.mjs            # 零依赖极简 Chrome CDP 客户端（Node 内置 WebSocket）
│   ├── e2e-browser.mjs          # 真实 Chrome 端到端：6 阶段 52 项断言 + 三方对账（可直接运行）
│   ├── e2e.test.mjs             # E2E 的 node:test 包装器
│   └── run-tests.mjs            # 聚合运行器（npm run verify）
└── docs/qa/                      # 真实浏览器截图（v1 失败态 / v2 就绪态，QA 留档）
```

## 5. 实现如何满足题面（关键设计）

1. **缓存键是版本化模块 URL，而不是裸模块名 `ruler`。**
   `ruler-loader.js` 以 `descriptor.url`（含 `/modules/ruler/v1|v2/ruler.js`）为键维护
   `Map<key, Entry>`，每个条目有 `loading / ready / failed` 三态。旧实现若按模块名缓存
    rejected 结果或「本版不可用」标记，换版后仍会命中 v1 失败；本实现中切到 v2 即得到
   新键、重新 `import()`，v1 的失败条目保留但永远不会被 v2 查询到。
2. **在途去重。** 两个入口在同一同步任务内点击时，第一次调用同步创建 `loading` 条目并发起
   `import(url)`，第二次调用立即拿到同一个 `promise`（`inflightMerges` 计数），
   因此并发打开只产生 1 次模块请求，且两个调用方得到同一结果。
3. **失败按版本缓存、不盲目重试。** v1 求值 reject 后条目置为 `failed` 并保存错误；
   同版本后续打开（无论哪个入口、多少次）直接复用该失败结果，不再请求模块——这正是
   「二三十次重复打开」下请求数不增长的原因。
4. **换版通过发行指针即时生效。** `release.js` 每次打开都以 `cache:'no-store'` 读取清单
   （页面启动另有一次 best-effort 预取仅用于展示，不参与缓存决策）；服务器控制口切换
   `current` 后，原页面下一次打开解析到 v2 URL，自然加载第二版真实导出。
5. **「能下载却求值报错」被精确区分。** v1 文件由服务器以 200 + JS MIME 下发，文件顶层
   `throw` 带唯一合成标记；E2E 同时断言 CDP `responseReceived.status===200` 与页面捕获的
   求值错误标记，证明故障发生在求值阶段而非网络层。
6. **三方请求对账。** 服务器在请求到达时记录模块请求（含响应状态/耗时）；CDP 采集
   `Network.requestWillBeSent/responseReceived`；页面加载器暴露 `stats.moduleLoads`。
   E2E 断言三者在全程结束时都等于 2，且 URL 顺序为 `v1,v2`、v2 请求时间晚于发行切换。

## 6. 测试清单与边界条件

- **单元/边界（`test/loader.test.mjs`，8 项）**：成功缓存与重复打开零请求；并发在途合并
  且两调用方拿到同一导出；v1 求值失败被缓存、26 次重复均复用标记且只加载 1 次；
  换版 v1→v2 取得真实导出且不沿用失败（核心回归）；版本 URL 键隔离；
  完整冷会话统计（`moduleLoads=2、inflightMerges=2、cacheHits=30、openCalls=34`）；
  `reset` 行为；错误字符串化。
- **服务器冒烟（`test/server-smoke.test.mjs`）**：入口/页面脚本/加载器 200 与 JS MIME；
  清单 v1/v2 描述；v1 文件含失败标记且 `file://` 求值确实抛错；v2 导出标识与工厂/21 刻度；
  路径穿越不返回 200；控制口切换与状态计数。
- **真实浏览器 E2E（`test/e2e-browser.mjs`，52 项）**：覆盖上文 6 个阶段，断言包括
  两入口状态与标识一致、面板 DOM（`data-export-id`、21 个 `.ruler-tick`）、事件日志、
  请求次数与 URL/状态/时序、缓存统计、性能（端到端墙钟宽松边界 + 加载器 60 次缓存命中
  内部计时 `p95<20ms/max<100ms`）、关闭重开、**所有 HTTP 请求均指向 localhost**、
  无预期之外的页面异常/控制台错误。

测试使用的浏览器驱动 `test/cdp-client.mjs` 只依赖 Node 24 内置的 `WebSocket`/`fetch`，
通过 DevTools Protocol 启动临时 profile 的无头 Chrome，不使用 Playwright/Puppeteer，
也不联网下载任何浏览器或包。

## 7. 范围与安全说明

- 仅使用合成输入：文档名、导出标识（统一带 `synth-uid49679` 后缀）、故障标记
  `RULER_V1_EVAL_FAILURE`、合成刻度数据均为本地构造。
- 所有网络目标仅限 `127.0.0.1`；服务器只服务本工作区 `public/`，带路径穿越校验，
  `/__test/*` 控制口仅为本地核验脚手架。
- 本工作区只做前端功能与性能验证，不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避内容。
- 不读取任何凭据，不上传任何数据，不访问外部服务。

## 8. 故障排查

- **找不到 Chrome**：安装 Chrome/Chromium，或 `export CHROME_BIN=/path/to/browser/executable`。
- **8123 端口占用**：服务器自动顺延端口；或 `PORT=8200 npm start`，以启动日志打印的 URL 为准。
- **E2E 性能断言在高负载机器上偶发**：缓存性能断言针对加载器内部纯本地计时并留了余量；
  端到端墙钟仅作宽松 sanity。可关闭其他占 CPU 的进程后重跑 `npm test`。
- **想重新观察完整序列**：E2E 每次都用全新 Chrome 临时 profile 与全新服务器；手动核验时
  刷新页面即开启新的冷会话（加载器内存缓存随页面销毁）。
