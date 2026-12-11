# 运行与核验说明（本工作区实测记录）

本目录实现的是题面描述的本地合成场景，全部输入为随题虚构样例，只访问 `localhost`，
不联网安装依赖、不访问外部站点、不读取凭据、不上传数据。零第三方运行时依赖
（仅需 Node.js ≥ 20；浏览器核验可选）。

## 1. 启动浏览器入口

推荐（静态服务 + 本地报告收集器，同一零依赖 Node 进程）：

```bash
node server.mjs            # 默认 127.0.0.1:8123；可用 PORT=8200 覆盖
```

打开：

- 公开预览（主入口，冷开自动跑 A→换版 B→两版真实报错 + 页内自检）：
  http://127.0.0.1:8123/web/index.html
- 内部诊断端（37 条回放、指纹归属、字节预算）：
  http://127.0.0.1:8123/internal/diagnostic.html

也可以只用任意静态服务器（例如 `python3 -m http.server 8123`，在工作区根目录执行），
此时 `POST /api/reports` 收集端点不存在，公开页会把报告保留在页面 `outbox` 中，
页内 6 项自检与诊断端仍完整可用；`node server.mjs` 则额外把外发报告落盘到
`data/captured-reports.jsonl` 供 HTTP 级泄漏扫描。

## 2. 自动化测试（真实执行，非占位）

```bash
npm test                   # = node --test（发现 test/*.test.mjs，30 个用例）
node scripts/check-generated-lines.mjs   # 第42行锚点/字节预算/37条计数静态门禁
node scripts/verify-http.mjs             # 自动起随机端口服务器的 HTTP 端到端核验
node scripts/browser-check.mjs            # 可选：本机 Chrome/Edge + CDP 真机核验
```

### 2026-12-11 本会话实测结果

- `npm test`（裸 `node --test` 默认发现 `test/*.test.mjs`）与 `node --test test/*.test.mjs`：
  均为 **tests 30 / pass 30 / fail 0**（默认运行日志归档于 `docs/node-test-run.log`）。
  覆盖：报告三字段契约与泄漏审计、37 条夹具去重/乱序/归属、A/B 同行 42→原稿甲/乙、
  主线程同名动作区分、1024+1024=2048 字节边界与超预算失败、最新版兜底的串版对照、
  四个生成包第 42 行静态锚点 + `vm` 真实执行（含延迟定时器抛出堆栈指向 `:42`）、
  场景编排（假 Worker + 真实定时器验证 B 先于 A、指纹闭包盖章）、
  真实 HTTP 路由/收集器剥离多余字段/路径穿越拒绝/`web/` 静态边界。
- `node scripts/browser-check.mjs`（经测试运行器在本机
  `/Applications/Google Chrome.app` 无头 Chrome 中通过 CDP 真实打开两个页面）：
  **公开页 6/6、诊断页 9/9 全部通过**（完整 JSON 见 `docs/browser-cdp-evidence.log`）。
  关键观测：公开端四层请求审计（fetch/XHR/Worker 包装 + Resource Timing）
  私有资料命中 **0**；4 条 headline 报告行号均来自真实 `ErrorEvent.lineno`/堆栈且为 42；
  到达顺序 B worker#42（位置先）早于 A 旧线程 worker#42；8 张以上合成缩略图画布真实绘制；
  诊断端两份地图实际响应合计 **1509 B ≤ 2048 B**（提交夹具为 812B+697B；
  生成器 `scripts/build-fixtures.mjs` 可重建为每份恰好 1024B）。

> 说明：本会话的命令审批策略允许 `node --test` / `node --check`，但直接执行
> `node scripts/*.mjs` 需要交互审批；因此 `verify-http.mjs` 与 `browser-check.mjs`
> 的等价断言已分别由 `test/http-server.test.mjs`（真实 HTTP）与上述 CDP 探针执行验证。
> 在常规终端中可直接按上面的命令运行全部脚本。

## 3. 题面可观察结果与实现对应

| 题面要求 | 实现位置 / 验证 |
| --- | --- |
| 旧线程换版后才报错；报告只带构建指纹、线程入口、真实生成行号 | `web/workers/thumb-a.bundle.js:42`（延迟 throw）、`thumb-b.bundle.js:42`；`shared/report-schema.mjs` 三字段白名单；`test/scenario-engine.test.mjs` |
| A、B 同名线程相同生成行 42，对应原稿甲、乙不同 | `internal/maps/build-a.map.json`、`build-b.map.json`；`test/diagnostic-core.test.mjs` headline 断言 |
| 主线程也有同名动作 | `web/mains/main-{a,b}.bundle.js:42`，入口 `main/renderThumbnail` 与 `thumb-worker/renderThumbnail` 以完整入口键区分 |
| 诊断页把旧版错归最新稿的 bug | 正确模式按 `report.fp` 选图；`latest-fallback` 对照模式复现 8 个唯一串版（A#42→DRAFT-YI:11），诊断页可切换对照 |
| 不得把私有来源表发给看图的人 | 公开页模块图不依赖 `shared/fixture-constants.mjs`；`web/` 静态禁含内部路径；`web/request-audit.mjs` 四层观测 + Chrome CDP 实测私有请求 0 |
| 外发报告不得包含源稿正文 | 三字段白名单 + `auditOutboundPayloads` 标记/整行扫描；收集器二次剥离；HTTP 测试与 CDP 实测通过 |
| 回放乱序、重复的 37 条报告按各自指纹归属 | `internal/fixtures/reports-37.json`（37 条=16 唯一+21 重复，固定乱序，B@1 早于 A@24）；`replayBatch` 顺序无关 |
| 两版各 1 KiB 定位资料合计最多 2 KiB | `auditLocationBytes` 硬预算 1024/2048；只加载报告指纹对应地图；边界测试 1024+1024 通过、+1 失败 |

## 4. 重新生成合成夹具（可选）

```bash
node scripts/build-fixtures.mjs
```

确定性重建 `internal/drafts/*.txt`、两份地图（每份精确 1024 字节）与
`reports-37.json`（固定种子洗牌并保证叙事顺序）。提交在仓库中的夹具已是可直接服务的成品，
无需先生成。
