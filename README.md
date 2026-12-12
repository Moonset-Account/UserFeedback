# 印版站 · 两代不可拆散发布物（前端功能与性能样本）

同一页面由**两代不可拆散的发布物**供应。每个修订号固定由两个块组成：版式块 4096 字节 +
校验块 4096 字节；校验块内嵌版式块的 SHA-256。入口页只声明修订号与发布清单摘要，
**不预取任何可选块**；打开校签时才按**本页入口的修订号**取同代两块并校验。

全部数据为合成数据，服务只绑定 `127.0.0.1`，不联网、不访问外部目标、不读取凭据。

---

## 1. 运行（浏览器入口）

要求：Node.js ≥ 20（开发用 24.15 验证）；macOS 自带 Chrome 用于自动化测试。

```bash
# 1) 生成两代发布物与两个入口页（幂等）
node tools/build-blocks.mjs

# 2) 启动本地静态服务（默认 127.0.0.1:8080）
node server.mjs
#    或指定端口：PORT=8123 node server.mjs
```

浏览器打开：

| 入口 | 地址 | 说明 |
| --- | --- | --- |
| 索引页 | <http://127.0.0.1:8080/> | 两代入口与发布物清单 |
| 旧页 | <http://127.0.0.1:8080/entry/R1/> | 第 1 代（旧稿） |
| 新页 | <http://127.0.0.1:8080/entry/R2/> | 第 2 代（新稿） |

现场复现方式：两个页签分别打开 R1 与 R2，先开旧页保持不关，再开新页；
两页各点三次“打开校签 / 收起校签”。每页首屏修订号、校签修订号、实际取块文件名
应始终一致，且每页累计只取 2 个块（8192 字节）。

页面内提供了只读诊断快照，便于人工核对：

```js
window.__press.snapshot()
// { entryRev, entryGeneration, open, opens, blockRequests, blockBytes, verifiedRev,
//   paneRev, paneGeneration, lastError, featureLimit, status }
```

## 2. 发布物布局

```
public/
├── core.mjs                     共享校验核心（浏览器页面与 Node 测试同一份实现）
├── entry/R1/index.html          旧页入口，修订号 R1 已烘焙进页面
├── entry/R2/index.html          新页入口，修订号 R2 已烘焙进页面
└── releases/
    ├── manifest.json            发布清单：两代代次、块长度、两块 SHA-256
    ├── R1.layout.bin            4096 字节
    ├── R1.verify.bin            4096 字节（内嵌 R1 版式块 SHA-256）
    ├── R2.layout.bin            4096 字节
    └── R2.verify.bin            4096 字节（内嵌 R2 版式块 SHA-256）
```

块的字节结构：UTF-8 JSON + 空格填充到恰好 4096 字节。版式块含 `kind/rev/generation/
layoutId/cells/issued`；校验块含 `kind/rev/generation/layoutId/layoutBytes/layoutSha256/
issued`。

## 3. 关键行为与失败模式

| 行为 | 实现 | 可观察结果 |
| --- | --- | --- |
| 入口可读时不取可选块 | 入口 HTML 只内联入口 JSON；取块只在点击后发生 | 首屏块请求 0 次 |
| 每页只用本页入口同代块 | 取块 URL 由 `ENTRY.rev` 拼出，不读全局/其他页签状态 | 旧页永远只有 `R1.*.bin` 请求 |
| 两代不可拆散 | 校验块内嵌版式块 SHA-256，且双向核对 `rev/generation/layoutId` | 跨代拼装被拒，校签不打开 |
| 功能正文上限 8192 字节 | 每页首次打开只取两块各 4096 字节，内存缓存 | 三次开关累计仍 8192 字节 |
| 加载中收起不弹回 | 每次开关递增 token，迟到的异步结果被丢弃 | 连点两次最终为收起态 |
| 拒绝时不展示旧内容 | 校验失败清空校签区并显示结构化错误码 | `#pane-cells` 为空，错误码可读 |

校验错误码：`LAYOUT_SIZE`、`VERIFY_SIZE`、`LAYOUT_JSON`、`VERIFY_JSON`、
`ENTRY_REV_MISMATCH`、`PAIR_REV_MISMATCH`、`PAIR_LAYOUT_ID_MISMATCH`、
`PAIR_GENERATION_MISMATCH`、`PAIR_LAYOUT_BYTES_MISMATCH`、`LAYOUT_HASH_MISMATCH`、
`CATALOG_GENERATION_MISMATCH`、`CATALOG_LAYOUT_HASH_MISMATCH`、
`CATALOG_VERIFY_HASH_MISMATCH`、`LAYOUT_SCHEMA`。

## 4. 测试（真实浏览器，非模拟）

```bash
# 全量：构建 + 单元 + 服务端契约 + 真实 headless Chrome 端到端 + 性能预算
npm test

# 只跑不需要浏览器的快速用例
npm run test:fast
```

测试通过 CDP（Chrome DevTools Protocol）驱动本机 headless Chrome，所有页面由测试内启动的
`127.0.0.1` 临时服务提供；通过 `Network.*` 事件统计**真实请求数**与响应体**真实字节数**，
不是桩数据。

| 文件 | 覆盖 |
| --- | --- |
| `tests/blocks.test.mjs` | 块规格、配对校验、跨代/半代混装、单字节篡改、4095/4097/空块边界 |
| `tests/server.test.mjs` | 入口可读、块长度与摘要、HEAD/404/405、路径穿越 |
| `tests/build.test.mjs` | 构建幂等、入口互不引用对方修订号、已提交产物与全新构建逐字节一致 |
| `tests/browser.test.mjs` | 首屏零块请求、交错双页签三开三关、新先旧后一致性、只取同代块 |
| `tests/cross-generation.test.mjs` | 跨代替换、半代混装、截断块、404 缺失时的拒绝与不渲染 |
| `tests/race.test.mjs` | 加载中收起不被迟到结果弹开、快速连点后状态自洽 |
| `tests/perf.test.mjs` | 首屏预算、首次打开预算、重开走缓存、无多余请求与跨域请求 |
| `tests/deliverable.test.mjs` | 仓库内 `public/` 交付物在真实浏览器中可用 |
| `tests/verify.test.mjs` | 一键验收脚本本身 |

### 一键验收脚本

```bash
node tools/verify.mjs          # 或 node tools/verify.mjs --port 8123
```

该脚本用真实浏览器跑三组场景并逐项打印结果，末行给出“共 N 项检查，失败 M 项”，
进程退出码 0/1。实测输出（2026-12-12，本机 macOS + Chrome headless）：

```
本地服务：http://127.0.0.1:55526

【场景 1】入口可读：零可选请求
✔ 旧页入口可读且零块请求
✔ 新页入口可读且零块请求
✔ 两页各自烘焙本页修订号

【场景 2】旧页先开、新页后开，交错三开三关
✔ 旧页始终用 R1 同代块 — {"paneRev":"R1","gen":"1"}
✔ 新页始终用 R2 同代块 — {"paneRev":"R2","gen":"2"}
✔ 首屏修订号与校签修订号一致
✔ 每页三开三关后仍只取 2 个块请求 — 旧页 2 次 / 新页 2 次
✔ 每页功能正文上限 8192 字节 — 旧页 8192B / 新页 8192B
✔ 每个块线上传输 4096 字节 — R1.layout.bin=4096B R1.verify.bin=4096B

【场景 3】入口可读但发布物被跨代替换：拒绝打开校签
✔ 校签未打开
✔ 拒绝原因可读 — ENTRY_REV_MISMATCH：版式块修订号 R2 与本页入口 R1 不一致 | ...
✔ 未渲染任何功能正文

共 12 项检查，失败 0 项。
```

本机实测性能读数（headless，单测串行）：入口 DOMContentLoaded ≈ 0.5–0.6 s、
FCP ≈ 0.34–0.38 s、首屏块请求 0；首次打开校签 ≈ 0.25–0.35 s、块流量 8192 B；
三次重开 ≈ 1–12 ms（内存缓存，无新请求）。预算阈值为 4 s / 4 s / 500 ms，
留足机器抖动余量；阈值定义见 `tests/perf.test.mjs`。

## 5. 题目附带样例对照

> 输入：旧页持 R1、新页持 R2；两页分别打开、收起并重开校签。
> 期望：入口零可选请求，加载过功能的每页最多 8192 字节且修订一致。

对应证据：

- 零可选请求 → `【场景 1】` 与 `tests/browser.test.mjs` 首个用例（`page.blockRequests().length === 0`）；
- 每页最多 8192 字节 → `blockBytes === 8192`、`Network.getResponseBody` 实测每块 4096 字节；
- 修订一致 → 每页 `fs-rev`（首屏）、`pane-rev`（校签）与请求文件名三者相同；
- 重开不再取块 → 三开三关后 `blockRequests` 仍为 2。

## 6. 设计取舍与已知边界

- **修订号来自入口而非全局“最新版”**：这是本题“新页拿到下一代入口、旧页尚未关闭”
  仍不串代的根本原因。页面里没有任何 `localStorage`/`sessionStorage`/全局变量参与选块。
- **内存缓存按页**：每页首次校验通过后驻留内存，刷新页面会重新取两块（仍是 8192 字节上限）。
- **同步校验、无预取**：故意不做 `<link rel=preload>`/`fetchpriority`，以保证“入口可读时
  零可选请求”是硬约束。
- **服务端无状态**：静态服务不注入会话，也不做内容协商；跨代问题完全在页面侧被拦下。
- **范围**：仅前端功能与性能验证；未实现、也未测试任何漏洞利用、过滤绕过、入侵或规避行为。
  服务端只做了最基本的路径穿越防护（作为静态服务的正确性用例）。
