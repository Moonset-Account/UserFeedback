# 飞书投影片对外分享 · 数据最小化本地复现（合成样例）

本仓库在**独立空工作区**中实现题面所描述的浏览器分享链路，全部输入为虚构合成数据，
只访问 `127.0.0.1 / localhost`，不联网安装依赖、不访问外部站点、不读取凭据、不上传任何内容。

题面公开样例与期望结果：

> 输入示例：当前页携 speaker 及重复 lang，地区入口跳到最终页，两跳分别留请求回执。
> 可观察结果：两跳查询均只含许可项，片段在浏览器保留，回执中私有字段及私有来源零次。

## 1. 题面要求 → 本实现的映射

| 题面要素 | 本仓库实现 | 可核验位置 |
| --- | --- | --- |
| 当前页入口含**可重复** `lang`、`slide` 与页码片段 `#page=N` | `web/viewer.html` + `web/assets/viewer.js`，合成历史地址含 `lang=en&lang=fr&slide=2&slide=&slide=6#page=6` | 控制台场景②、E2E 阶段 B/C |
| 讲席身份另存于当前地址（私有） | 合成参数 `speaker=席主·沈砚（内部席位） speaker_shenyan_internal_7Q2` | `shared/fixtures.mjs` |
| 内部来源地址（私有） | 合成 `from=https://internal-seat.invalid/...`（RFC 2606 保留域，代码从不请求它） | `shared/fixtures.mjs` |
| 公开链接经过**一次同源地域跳转** | 第一跳 `GET /region/enter` → `302 Location: /web/landing.html?<同一规范查询>`（同源） | `server/local-server.mjs` |
| 冷开法语页正常；退回历史位置再分享偶发默认英文 | 生效语言取**最后一个非空 `lang`**（旧实现 `URLSearchParams.get()` 取首值，会被陈旧 `lang=en` 误导） | `shared/share-core.mjs` 的 `resolveEffectiveLang`，单元测试 |
| 跳转前第一跳也可能读到讲席参数（泄漏） | 分享构造器在 `buildShareUrl` 阶段即做白名单投影；服务端入口再投影一次（纵深防御），并设 `Referrer-Policy: no-referrer` | `share-core.mjs`、`local-server.mjs` |
| 两个真实 HTTP 请求只含当下获准的 `lang/slide` | 白名单 `ALLOWED_KEYS=['lang','slide']`，精确、大小写敏感 | 单元 + 集成 + E2E 断言 |
| 重复值及空值的顺序要一致 | `parseOrderedPairs` 保留有序对（不去重/不排序/不合并），两跳使用同一规范串 | 测试中的签名比对 |
| 收件人落地页片段仍指向原页码 | 片段不进 HTTP；302 Location 不含片段，浏览器继承 `#page=6`；落地页按片段渲染第 6 页 | 真实 Chrome E2E |
| 发送/下载两服务端收到内部席位名或内部来源地址合计为零 | 回执只存投影查询与被剔除**键名**；访问日志只记 pathname；测试对回执内存与 `logs/**/*.jsonl` 做多形态标记扫描 | `npm run check:privacy`、集成/E2E 测试 |
| 两跳分别留请求回执 | `logs/e2e/<run>/receipts-region.jsonl`、`receipts-deck.jsonl` 与 `GET /__receipts` | 控制台②、`/__receipts` |

> 说明：本地用**一个 Node 进程、同一 Origin** 内的两条逻辑服务线模拟题面的两个服务端
> （`region-gateway` 负责发送/地域跳转，`deck-download` 负责下载投影片内容），
> 这是“同源地域跳转”约束下的忠实本地映射；回执按服务分文件、分 `service` 字段留存。

## 2. 目录结构

```
.
├── package.json                  # 零依赖脚本（serve / test / test:e2e / verify）
├── scripts/
│   ├── verify.sh                 # 一键全量核验（单元+集成+E2E+隐私扫描）
│   └── check-privacy.mjs         # 回执/日志私有标记计数（退出码即结论）
├── shared/
│   ├── share-core.mjs            # 同构纯逻辑：有序解析/白名单投影/链接构造/语言裁决/标记扫描
│   └── fixtures.mjs              # 仅本题使用的合成样例（虚构席位名、.invalid 来源、6 页法英语料）
├── server/
│   └── local-server.mjs          # Node 内置 http：静态服务 + /region/enter 302 + /api/deck + /__receipts
├── web/                          # 浏览器入口（可由任意静态服务器打开）
│   ├── index.html                # 核验控制台（推荐浏览器入口）
│   ├── viewer.html               # 分享源当前页（投影片 + 分享面板 + 历史场景复现）
│   ├── landing.html              # 收件人最终页（两跳后的落地页 + 回执对照）
│   ├── selfcheck.html            # 浏览器内断言自检页
│   └── assets/（app.css / index.js / viewer.js / landing.js / selfcheck.js）
└── tests/
    ├── share-core.test.mjs       # 18 项纯逻辑正常/边界测试（node:test）
    ├── server-integration.test.mjs# 7 项真实 HTTP 集成/边界/性能/隐私测试
    ├── e2e-chrome.mjs            # 零依赖 CDP 驱动本机 Chrome 的端到端场景（可直接运行）
    └── e2e-chrome.test.mjs       # 同一 E2E 的 node:test 包装
```

运行后生成（已被 `.gitignore` 忽略）：

- `logs/test-integration/*.jsonl`：集成测试回执与访问日志；
- `logs/e2e/<pid>-<ts>/*.jsonl`：E2E 每次运行独立目录；
- `logs/receipts-*.jsonl`、`logs/access.jsonl`：`npm run serve` 常驻服务的回执；
- `.runtime/chrome-e2e-*`：E2E 专用 Chrome profile（每次独立、结束清理）。

## 3. 快速开始（推荐：内置本地 HTTP 服务）

要求 Node.js ≥ 22（单元/集成测试与服务器在 Node 18+ 即可；真实 Chrome E2E 的零依赖 CDP 驱动使用 Node 22+ 全局 `WebSocket`）。开发机实测 Node v24.15.0。**无需 `npm install`**（零第三方依赖）。

```bash
npm run serve
# 或 PORT=8231 npm run serve
```

打开浏览器入口：

- 核验控制台：<http://127.0.0.1:8123/>
- 冷开法语基线：<http://127.0.0.1:8123/web/viewer.html?lang=fr&slide=1#page=1>
- 历史退回问题快照（含重复 lang/空 slide/speaker/from）：
  <http://127.0.0.1:8123/web/viewer.html?lang=en&lang=fr&slide=2&slide=&slide=6&speaker=%E5%B8%AD%E4%B8%BB%C2%B7%E6%B2%88%E7%A0%9A%EF%BC%88%E5%86%85%E9%83%A8%E5%B8%AD%E4%BD%8D%EF%BC%89%20speaker_shenyan_internal_7Q2&from=https%3A%2F%2Finternal-seat.invalid%2Fchair%2Fshenyan%2Fdeck-42#page=6>
- 直接走完整两跳的公开链接：
  <http://127.0.0.1:8123/region/enter?lang=en&lang=fr&slide=2&slide=&slide=6#page=6>
- 两跳回执 JSON：<http://127.0.0.1:8123/__receipts>
- 隐私扫描端点：<http://127.0.0.1:8123/__privacy-scan>

在控制台中可以：

1. 点“① 冷开法语页”确认基线；
2. 点“② 退回历史位置（问题快照）”，在分享面板看到实时当前地址、参数投影芯片、被剔除键名，
   以及生成的最小化公开链接；可点“重新读取当前地址并生成”“复制公开链接”“在新标签打开接收端流程”；
3. 点“直接走完整两跳（接收端）”，落地页会显示最终 URL、有序参数、法/英渲染、第 6 页、
   两跳回执对照表与私有标记扫描结果；
4. 打开 <http://127.0.0.1:8123/web/selfcheck.html> 运行浏览器内断言（结果写入 `window.__SELFCHECK_RESULT`）。

### 仅用静态服务器浏览页面（不含两跳回执服务）

```bash
python3 -m http.server 8124
# 入口：http://127.0.0.1:8124/web/index.html
```

纯静态模式下页面与自检可正常打开，但 `/region/enter`、`/api/deck`、`/__receipts` 由内置 Node
服务提供；完整两跳与回执核验请使用 `npm run serve` 或下面的自动化测试。

## 4. 自动化测试与核验

```bash
npm test                 # 单元测试 + 真实 HTTP 集成测试（不起 Chrome）
npm run test:e2e         # 直接运行 CDP 真实 Chrome E2E（需要本机 Chrome/Chromium/Edge）
npm run test:e2e:test    # 以 node:test 包装运行同一 E2E
bash scripts/verify.sh    # 顺序执行全部四类核验并打印汇总
npm run check:privacy    # 扫描在线回执(若服务在 8123)与 logs/**/*.jsonl 的私有标记
```

E2E 会自动：启动临时端口服务 → 重置回执 → 启动**独立 profile** 的本机 headless Chrome →
冷开法语页断言 → 真实导航到历史快照 → 前进到控制台后用 `history.back()` 真实后退 →
点击“重新生成”断言分享链接 → 新标签打开公开链接经历真实 302 与第二跳 →
断言最终 URL 为 `/web/landing.html?lang=en&lang=fr&slide=2&slide=&slide=6#page=6`、
渲染法语第 6 页、DOM 无私有文本、回执两跳一致且标记零命中 → 打开自检页读取断言结果。
找不到浏览器时 E2E 打印 `SKIP` 并以 0 退出；此时单元与集成测试仍覆盖真实 HTTP 两跳链路。

### 测试覆盖的正常与边界条件

- 正常：冷开 `lang=fr&slide=1#page=1`；标准历史链路 `lang=en&lang=fr&slide=2&slide=&slide=6#page=6`。
- 重复值：`lang` 重复（陈旧 `en` 在前、当前 `fr` 在后）、`slide` 重复。
- 空值：显式 `slide=`、`lang=`、裸键 `lang`、全空序列、完全无查询。
- 顺序一致性：两跳 query 字符串逐字节相等；有序签名 `lang=en|lang=fr|slide=2|slide=|slide=6`。
- 白名单边界：`speaker/from/token/utm_*/email/callback` 等被剔除；键名大小写敏感；
  畸形百分号编码不崩溃且编码确定；编码目录穿越被拒（403/404）。
- 语言裁决：`en&fr→fr`、`fr&en→en`、空值跳过、未知语言回退法语。
- 防御纵深：脏请求（带私有参数）打第一跳时，302 Location 与回执仍只有许可项，
  回执仅记录被剔除键名；落盘 JSONL 与访问日志零私有标记。
- 性能冒烟：核心投影 20 000 次 < 1s；60 个并发 `/api/deck` 全 200 且查询正确；
  真实 Chrome 中对含长编码私有字段的历史地址构造 5 000 次完整分享链接 < 1s、单次 < 20ms。

## 5. 数据最小化与安全说明（本地验证范围）

- **白名单而非黑名单**：只有精确的 `lang`、`slide` 两个键可进入对外查询；其余一律不转发。
- **顺序保真**：解析基于原始出现顺序的有序对，重复与空值不丢失、不重排，保证两跳契约一致。
- **片段边界**：`#page=N` 是浏览器片段，不会出现在 HTTP 请求行；跨 302 时由浏览器继承
  （E2E 在真实 Chrome 中验证）。
- **Referer 收敛**：所有响应带 `Referrer-Policy: no-referrer`，HTML 另有
  `<meta name="referrer" content="no-referrer">`，避免含 `speaker/from` 的当前地址经 Referer 外泄。
- **回执最小化**：回执体只含投影后的 `query/pairs` 与被剔除参数的**键名**；
  服务端访问日志只记录 `pathname`，刻意不记录 `search`。
- **本地隔离**：服务仅绑定 `127.0.0.1`；CSP 限定 `'self'`；无任何外部 URL 加载；
  合成内部来源使用 `.invalid` 保留域且代码从不请求它。
- 本仓库只做前端功能、性能与防御性数据最小化验证；**不包含、也不测试**任何漏洞利用、
  过滤绕过、入侵或规避技术。

## 6. 实测结果（本工作区真实执行记录）

环境：macOS（Darwin 27.0.0）、Node.js v24.15.0、Python 3.11.6、Google Chrome 158.0.8127.90（CDP 驱动）。
全部请求仅指向 `127.0.0.1`，输入均为 `shared/fixtures.mjs` 中的合成数据；未联网安装任何依赖。

| 核验层 | 命令 | 真实结果 |
| --- | --- | --- |
| 纯逻辑单元/边界 | `node --test tests/share-core.test.mjs` | **18/18 通过**（有序解析、白名单、重复/空值、编码边界、语言末值裁决、片段、标记计数等） |
| 真实 HTTP 集成 | `node --test tests/server-integration.test.mjs` | **7/7 通过**（302 链、两跳回执、脏请求纵深防御、空值顺序、无查询、目录穿越、60 并发性能、落盘日志扫描） |
| 一键单元+集成 | `npm test` | 合计 **25/25 通过，0 失败** |
| 真实 Chrome E2E | `node --test tests/e2e-chrome.test.mjs`（等价 `npm run test:e2e`） | E2E 内 **29/29 项断言通过**，浏览器自检页 **11/11 通过**，node:test 报告 1/1、退出码 0；收尾加固后整轮约 10s |
| 隐私最小化 | E2E/集成内置扫描 + `node scripts/check-privacy.mjs` | 对席位名原文/百分号编码/ASCII token、来源 URL 原文/编码/主机名/`internal_source` 共 7 种形态，回执 JSON 与 `logs/**/*.jsonl` 命中均为 **0**；`/__privacy-scan` 返回 `totalHits: 0` |

E2E 中真实观察到的关键链路（端口为当次临时端口，下例以 64123 为例）：

```
源地址（退回历史位置后实时读取）:
  /web/viewer.html?lang=en&lang=fr&slide=2&slide=&slide=6
    &speaker=席主·沈砚（内部席位） speaker_shenyan_internal_7Q2
    &from=https://internal-seat.invalid/chair/shenyan/deck-42#page=6
分享面板生成的公开链接:
  http://127.0.0.1:64123/region/enter?lang=en&lang=fr&slide=2&slide=&slide=6#page=6
第一跳回执 R1（region-gateway, 302）Location:
  /web/landing.html?lang=en&lang=fr&slide=2&slide=&slide=6
接收端最终地址（Chrome 实际 location.href，片段由浏览器跨 302 继承）:
  http://127.0.0.1:64123/web/landing.html?lang=en&lang=fr&slide=2&slide=&slide=6#page=6
第二跳回执 R2（deck-download, 200）: query 与 R1 逐字节相等；effectiveLang=fr；effectiveSlide=6
落地页渲染: <html lang="fr">，法语标题 “Partage de diapositives — vérification locale”，
  页码指示器 “第 6 / 6 页”（data-page=6）；页面 DOM 对全部私有标记 0 命中；
  浏览器全程无未捕获异常、无 CSP 违规、无 4xx/5xx。
```

性能实测（真实 Chrome，含 CDP 开销与同机其它浏览器进程）：5 000 次完整
`buildShareUrl`（输入为含长编码私有字段的历史地址）约 457–506ms（约 91–101µs/次），
单次构造 0.1ms 量级；Node 侧 20 000 次核心投影与 60 个并发 `/api/deck` 均在阈值内通过。

复现上述全部结果：

```bash
npm test                 # 25 项单元+集成
npm run test:e2e:test    # 真实 Chrome 29 项 E2E（无 Chrome 时优雅 SKIP）
bash scripts/verify.sh   # 顺序执行单元、集成、E2E、隐私扫描
```

## 7. 故障排查

- **8123 端口占用**：`PORT=8124 npm run serve`，并相应修改浏览器地址端口。
- **E2E 找不到 Chrome**：设置 `CHROME_BIN=/path/to/Chrome`（也支持 Chromium/Edge 常见路径）。
- **页面模块 MIME 错误**：请用 `npm run serve`（内置服务器对 `.mjs` 输出 `text/javascript`）；
  某些静态服务器对 `.mjs` 的 MIME 映射不同，不影响 Node 核验链路。
- **回执为空**：先在控制台点一次场景链接，或运行 `npm test` / `bash scripts/verify.sh`；
  控制台“清空回执”按钮调用 `POST /__reset`。
