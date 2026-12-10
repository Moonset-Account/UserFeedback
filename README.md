# 拼版夹 · 37 印位冷开与换版演示

一个纯前端、零依赖的本地演示：37 个印位交错引用三份内容地址，冷开时只下载三份封面；
发布清单换版后，即使旧地址仍能慢速返回，每个印位也只显示**当前清单修订**的内容，
印位顺序、显示名、修订、封面与正文互不串位，封面实际响应正文合计最多 6144 字节。

题目要求是让“网络面板里同一封面被下载十几次而肉眼难辨”的问题可被观察和约束，
所以页面上所有关键指标都是实测值，不是写死的文案。

## 目录

```
site/                     被本地 HTTP 服务直接托管的静态站点
  index.html              工作台页面
  styles.css              排版样式
  js/core.js              清单校验、地址解析、资源去重、会话状态机（浏览器与测试共用）
  js/app.js               页面接线：渲染、指标、按钮
  data/demo.json          冷开清单：37 印位 / 3 份内容地址交错引用
  data/swap.json          换版清单：第 18 位从旧地址切到另一已在用地址
  data/reorder.json       验证用：同一批印位倒序排列
  content/<addr>/         每份地址的内容（index.json + 2048 字节封面 + 2048 字节正文）
tools/
  make-content.mjs        生成上述确定性合成内容
  serve.mjs               本地静态服务（127.0.0.1；附带仅本机的 /__control/* 慢速开关与请求台账）
  cdp.mjs                 极简 Chrome DevTools Protocol 客户端（只用 Node 内置 WebSocket）
  verify.sh               一键核验
tests/
  core.test.mjs           逻辑层：去重、字节预算、换版、陈旧响应、边界条件
  http.test.mjs           HTTP 层：状态码、字节数、路径穿越拒绝、控制面
  browser.test.mjs        真实无头 Chrome：网络层封面只下 3 次、稳定预览匹配当前修订
  plain-static.test.mjs   纯静态服务（无控制端点）下页面同样完整工作
  ui-button.test.mjs      按钮路径：慢速旧址换版
  reorder.test.mjs        清单重排后 DOM 行序与显示名跟随印位
  perf.test.mjs           性能探针：耗时分位数、请求数与印位数无关
  screenshot.test.mjs     生成 artifacts/ 下的截图，便于人工核对排版
```

## 运行

```sh
# 1) 生成合成内容（已生成好，可重复执行，结果确定）
node tools/make-content.mjs

# 2) 启动本地服务，然后浏览器打开 http://127.0.0.1:8787/
node tools/serve.mjs --port 8787
```

页面上的按钮：

- **冷开 37 印位**：载入 `data/demo.json`。
- **冷开 → 中途换版**：直接切到 `data/swap.json`（旧地址不设延迟）。
- **慢速旧址换版**：先让旧地址在服务端延迟 1200 ms，并在冷开尚未收齐时换版——
  这样旧地址的请求真正处于在途状态，可以观察“陈旧响应被丢弃”。
- **重试失败印位** / **重置会话**。

页面顶部的指标卡显示实测的封面请求次数、去重命中、封面/正文响应字节合计（上限 6144 B）、
印位状态、陈旧响应丢弃次数。

> 服务默认只监听 `127.0.0.1`，不访问任何外部地址，也不读取任何凭据。

## 核验

```sh
sh tools/verify.sh
# 或分项：
node --test --test-timeout=20000 tests/content.test.mjs tests/core.test.mjs tests/http.test.mjs
node --test --test-timeout=90000 tests/browser.test.mjs tests/ui-button.test.mjs tests/reorder.test.mjs tests/plain-static.test.mjs tests/perf.test.mjs
# 截图（会写入 artifacts/）
node --test --test-timeout=90000 tests/screenshot.test.mjs
```

浏览器端到端测试会自动查找本机 `/Applications/Google Chrome.app`（以及 Chromium/Edge/Brave）；
找不到时整组测试会**跳过并打印原因**，不会假装通过。测试使用的 Chrome 以临时 profile 无头启动，
只访问测试自己启动的 `127.0.0.1` 服务。

`site/` 是纯静态目录，也可以直接用任意静态服务器托管（例如 `python3 -m http.server --bind 127.0.0.1 --directory site`）；
页面本身不依赖 `tools/serve.mjs` 的控制端点，`plain-static.test.mjs` 覆盖了这一路径。
控制端点只是为了让“旧地址慢速返回”这一场景可以真实复现与观测。

最近一次全量结果（本机 macOS + 无头 Chrome）：47 项测试全部通过；冷开 37 印位在网络层
只出现 3 次封面请求，响应正文合计 6144 B；换版后陈旧响应被丢弃，印位稳定在新修订。

## 关键设计

1. **资源按 URL 去重**：同一地址的索引/封面/正文在一个会话里只下载一次；37 个印位共享三份内容，
   内存里也只保留三份字节。合并到每个 URL 的同一个 Promise，连在途请求也合并。
2. **字节预算硬约束**：封面与正文各自最多 6144 B。按 `content-length` 预留、按实际读取结算；
   超预算的下载在读取正文前就被拒绝并计数，不会“先下满再报错”。
3. **印位 token 与陈旧响应**：每个印位每次取件都拿到新 token；响应回来时逐一核对
   token、地址、清单修订。换版后旧地址的迟到响应会被丢弃并计入“陈旧响应已丢弃”。
4. **三层修订一致性**：清单→地址索引→内容自述（正文首行 `修订 rN`、封面 `<title>rN · …`）
   任一不一致，该印位进入失败态，绝不显示错内容。
5. **不做无根据的过滤**：内容文件名只允许 `[A-Za-z0-9._-]`，拒绝 `..`；服务端同样做路径规范化。
   这些是数据校验，不是对真实站点的攻击或规避。

## 与题面样例的对应

| 题面 | 本演示 |
| --- | --- |
| 三份内容地址供 37 个印位交错引用 | `demo.json` 中 37 印位只引用 3 个地址 |
| 一处改版从旧地址切到另一已用地址 | `swap.json` 第 18 位从 `c5d6e7f8-0711`（r7）切到 `c1a2b3c4-0317`（r3） |
| 旧地址仍可慢速返回 | `tools/serve.mjs` 的 `/__control/delay` 与页面“慢速旧址换版” |
| 同名不同修订 / 同修订不同显示名 | `demo.json` 中三处刻意的重名印位 |
| 保持各印位自己的修订和显示名 | 渲染按清单顺序、逐印位绑定；`reorder.test.mjs` 验证重排后仍跟随 |
| 三份正文合计 6144 字节 | 每份正文恰 2048 字节，HTTP 与浏览器层都断言 |
| 封面实际响应正文合计最多 6144 字节 | 预算硬约束 + 网络层实测断言 |
