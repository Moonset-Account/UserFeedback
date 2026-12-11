# 缩略图线程换版晚错 · 指纹隔离归属与公开端数据最小化

本题（飞书原始题面的本地合成实现）：同一公开网页的缩略图线程可能在**换版之后**才发出故障；
故障报告只带**本次构建指纹、线程入口、真实生成行号**。构建 A、B 两版的同名线程故意在
**相同生成行 42** 抛错，对应的内部稿号却是**原稿甲（DRAFT-JIA）/ 原稿乙（DRAFT-YI）**；
主线程还存在同名动作 `main/renderThumbnail`。需要同时满足：

1. 冷开普通预览，直到 A、B 两版都真实报错；公开端对私有来源资料的响应数为 **0**，
   外发报告**不含源稿正文**；
2. 内部诊断端回放**乱序、重复的 37 条报告**，按各自指纹归属，不串版；
3. 两个版本各 1 KiB 的定位资料，合计最多取 **2048 字节**。

所有数据均为随题合成样例，只在 `localhost` 运行；零第三方依赖、不联网安装、不访问外部目标、
不读取凭据、不上传内容。详细实测记录见 [`docs/VERIFICATION.md`](docs/VERIFICATION.md)。

## 快速开始

需要 Node.js ≥ 20（本工作区实测 Node v24.15.0）。无需 `npm install`：

```bash
node server.mjs
# 打开 http://127.0.0.1:8123/web/index.html      （公开预览，冷开自动跑完整场景与页内自检）
# 打开 http://127.0.0.1:8123/internal/diagnostic.html （内部诊断端，自动回放 37 条）
```

`PORT=8200 node server.mjs` 可改端口。`server.mjs` 同时是静态 HTTP 服务与本地报告收集器
（`POST /api/reports` → `data/captured-reports.jsonl`，收集器再次剥离三字段以外的内容）。

也可用任意静态服务器在**工作区根目录**启动（例如 `python3 -m http.server 8123`）；
该模式没有收集端点，公开页会把报告保留在页面 `outbox`，页内自检与诊断端不受影响。
推荐使用上面的 Node 服务（已在真实无头 Chrome 中端到端核验）。

## 一键核验

```bash
npm test                       # 30 个 Node 内置测试用例（逻辑/夹具/vm 执行/真实 HTTP）
node scripts/check-generated-lines.mjs   # 第42行锚点、地图字节预算、37条计数
node scripts/verify-http.mjs   # 自动起随机端口服务器的 HTTP 端到端核验与落盘泄漏扫描
node scripts/browser-check.mjs # 可选：发现本机 Chrome/Edge，CDP 驱动两个页面读自检结果
```

最近一次实测：`npm test` **30/30 通过**；本机无头 Chrome CDP 核验公开页 **6/6**、
诊断页 **9/9** 通过，公开端私有请求命中 **0**，两份地图实际合计 **1509 B ≤ 2048 B**。

## 场景时间线（公开页自动执行）

| 时刻 | 事件 |
| --- | --- |
| t≈0 | 冷开构建 A：创建真实 Web Worker `web/workers/thumb-a.bundle.js`，渲染 4 张合成缩略图；A 延迟故障作业计时 3200ms |
| t≈0.6s | 注入并调用 A 主线程同名动作包 `web/mains/main-a.bundle.js`，第 42 行抛错（堆栈解析行号） |
| t≈1.1s | 换版到 B：徽标切到 B，创建 `thumb-b.bundle.js` 与 `main-b.bundle.js`；**不终止 A 旧线程**（正是“旧线程换版后才报错”） |
| t≈1.6s | B 主线程同名动作在第 42 行报错 |
| t≈2.0s | B Worker 同名线程 `ErrorEvent.lineno=42` 先到达 |
| t≈3.2s | A 旧 Worker 延迟故障在**同一行 42** 到达，但报告指纹仍是 `fp-A-...`（闭包绑定所属构建，而非当前激活版本） |

页面底部“本页实时核验”面板自动给出 6 项断言；机器可读结果挂在
`window.__PUBLIC_SELFTEST__`。诊断页对应 `window.__DIAGNOSTIC_SELFTEST__`。

## 核心设计

- **报告最小契约**（`shared/report-schema.mjs`）：外发对象严格只有
  `{ fp, entry, line }`；白名单提取会剥离 `source/stack/draftBody` 等任何多余字段；
  另有针对合成私有标记与源稿整行的泄漏审计。
- **指纹作用域归属**（`shared/diagnostic-core.mjs`）：`replayBatch` 对每条报告只用
  `report.fp` 选择对应版本地图，再以完整键 `entry#line` 定位；未知指纹/未知行显式
  标记为 unresolved，**绝不回退到最新构建的全局同名索引**。同模块保留
  `latest-fallback` 错误对照模式，可在诊断页切换，复现“A 的 #42 被归给最新稿乙”的串版。
- **去重与乱序**：夹具 37 条 = 16 个唯一三元组 + 21 条重复投递；去重键为三元组规范键，
  归属结果与到达顺序无关（测试含反转输入断言）。
- **按需加载与字节预算**：先从唯一报告规划指纹集合，只加载 A、B 两份地图；
  字节数以 `arrayBuffer().byteLength` 实测；`auditLocationBytes` 强制每份 ≤1024、
  合计 ≤2048（边界测试覆盖恰好 2048 通过、+1 失败）。
- **公开端零私有请求**：`web/request-audit.mjs` 包装 `fetch`/`XMLHttpRequest`/`Worker`
  并在结束时扫描 `PerformanceResourceTiming`；公开页模块图不引入含内部路径的
  `shared/fixture-constants.mjs`；`test/http-server.test.mjs` 静态扫描 `web/` 禁含
  内部地图/稿号/完整标记；Chrome CDP 实测私有命中 0。
- **真实生成行号**：四个生成包（2 个 Worker + 2 个主线程包）的 `throw` 语句都精确位于
  各自文件第 42 行（`Grep`/`node --check`/`vm` 执行三重验证）；Worker 报告直接采用
  `ErrorEvent.lineno`，主线程从异常堆栈解析 `*.bundle.js:42`。

## 目录结构

```
server.mjs                     零依赖静态服务 + POST /api/reports 收集器（可 import createServer）
shared/
  report-schema.mjs            三字段契约、白名单、泄漏审计（浏览器/Node 同构）
  diagnostic-core.mjs          去重/回放/指纹归属/字节预算/错误对照/堆栈行解析
  fixture-constants.mjs        合成指纹、入口、行目录、预算、标记（内部端与生成器使用）
web/                           公开端（普通预览）
  index.html styles.css public-app.js
  scenario-engine.mjs          与 DOM 解耦的时间线编排（可注入假 Worker 测试）
  request-audit.mjs            四层请求审计
  workers/thumb-a|b.bundle.js  A/B 真实 Worker 生成包（第42行抛错，A 延迟晚到）
  mains/main-a|b.bundle.js     A/B 主线程同名动作生成包（第42行抛错）
internal/                      内部诊断端（不被公开端引用）
  diagnostic.html diagnostic.js diagnostic.css
  fixtures/reports-37.json     37 条乱序重复报告（显式编排，B@1 早于 A@24）
  maps/build-a|b.map.json      两份紧凑定位资料（坐标 only；提交件 812/697B，生成器可重建为各1024B）
  drafts/jia.txt yi.txt        合成原稿（含唯一 CANARY 标记，供泄漏检测；公开端不请求）
scripts/                       夹具生成、行号门禁、HTTP 核验、CDP 浏览器核验
test/                          30 个 node:test 用例
docs/VERIFICATION.md          需求对应表与本会话实测证据（含浏览器日志）
```

## 边界与防御性条件（测试覆盖）

- 行号为 0/负数/浮点/非数字字符串 → 拒绝或归一；缺字段、`null` 记录 → 进入 `invalid`。
- 未知指纹不跨版兜底；地图缺某 `entry#line` → `unmapped_location`；地图重复行 → 构造索引抛错。
- 重复投递按三元组去重并保留投递序号；同一位置的不同报告（新 id/同三元组重复投递语义）按夹具规则处理。
- 字节预算：恰好 1024+1024=2048 通过；单份 1025、三份合计超限均失败。
- 收集器限制 64KiB body、非法 JSON/缺字段返回 400/422；路径穿越返回 403/404。
- Worker 错误事件缺 `lineno` 时回退约定行并在元信息标记 `fallback`。
- 静态服务器对 `.mjs`/`.js`/`.json` 设置正确 MIME 与 `nosniff`。

## 合规边界

仅实现本地前端功能、性能与数据最小化验证；源码映射只使用随题合成样例，不探测任何外部站点；
不包含也不测试漏洞利用、过滤绕过、入侵或规避内容。
