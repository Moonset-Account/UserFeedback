# SourceMap「无原稿区间」错误卡核验台（随题合成样例）

本工程在独立空工作区内实现题面描述的问题与核验：一行自有前端发布代码同时包含
**甲单元 `jia.js`** 与 **乙单元 `yi.js`** 两个各 **128 字节**的原始单元业务语句，
以及多个**自动包装段**；来源在同一生成行上交错出现；SourceMap 中存在**明确标记为
无原稿的区间**。当浏览器堆栈落在包装段时，旧版公开错误卡会借用前一条业务语句
（甲或乙）的位置。本实现把这类帧正确显示为**「无原稿」**，其余帧精确落回甲、乙
各自的原始行，并对原稿正文读取做数据最小化与字节预算核验。

> 全部输入均为随题合成数据，只使用 `localhost`；零运行时依赖、不联网安装、
> 不访问外部目标、不读取凭据、不上传任何数据。

---

## 1. 题面语义 → 实现对应

| 题面要求 | 实现位置与核验 |
| --- | --- |
| 单行发布代码含业务语句 + 自动包装段，来源在同一生成行交错 | `src/core/fixture-plan.js` 的 15 个 atom 拼成 `data/bundle.js`（物理 1 行、547 字符）；列顺序为 `包装…→甲:3→包装→乙:3→包装→甲:4→包装→乙:4→包装守卫→包装运行器` |
| SourceMap 明确标成无原稿的区间 | `data/bundle.js.map` 使用 Source Map v3 规范的 **1 字段 segment**（只有生成列）表示 11 个无原稿区间；解析器见 `src/core/sourcemap.js`，另兼容 `__no_original__`、`wrapper://` 等显式哨兵来源 |
| 包装段堆栈不得借用前一条业务位置 | `src/core/resolver.js` 的 `resolveFrame`：取 `generatedColumn <= q` 的**最后一个 segment**（含 1 字段空映射段），该段为无原稿即返回 `no-original`；`buggyBorrowLookup` 保留旧“跳过空段、借最近业务段”逻辑仅作回归对照 |
| 其余错误准确落回甲、乙各自的行 | 4 个原稿映射分别为 `jia.js:3`、`yi.js:3`、`jia.js:4`、`yi.js:4`；边界列矩阵与真实引擎堆栈测试均通过 |
| 每个原稿单元 128 字节 | `data/jia.js`、`data/yi.js` 均为 UTF-8 恰好 128 字节（含填充行），`test/fixtures.test.mjs` 强制校验 |
| 只涉及包装段的工单不读任何原稿正文 | 工单 T1（`STANDARD_TICKETS.WRAPPER_ONLY`）：卡片全部「无原稿」，加载器被设计为“调用即抛错”，台账 `totalBytes=0`、来源集合为空 |
| 夹着包装段但只涉及甲的一批诊断，内部详情最多读 128 字节 | 批次 T2（帧：甲 L3 → 包装 → 甲 L4 → 包装）：仅懒加载 `jia.js` 一次，台账 `bySource={jia.js:128}`，`yi.js` 读取 0 字节；`budgetBytes:128` 约束通过 |
| 浏览器入口 + 真实正常/边界测试 + 运行核验说明 | `index.html` + `src/app/*`；`test/*.test.mjs`（Node 内置测试运行器，42 项）；`scripts/browser-smoke.mjs` 用本机 headless Chrome 做真实浏览器 E2E；本 README |

### 归因区间语义（修复核心）

同一生成行上的 segment 按列排序，第 `i` 个 segment 开启半开区间
`[seg[i].generatedColumn, seg[i+1].generatedColumn)`（末段延伸到行尾）。
查询列 `q` 归属于“列号 ≤ q 的最后一个 segment”。因此：

- `q` 落在 1 字段 segment 开启的区间 → **无原稿**（即使它前面紧挨着甲/乙的映射段）；
- `q` 恰好等于下一段起点 → 归**新段**（边界严格按 `[start, end)`）；
- 旧逻辑把无原稿段过滤掉后再取最近业务段，就会把包装列借成 `jia.js:3`、
  `jia.js:4` 或 `yi.js:3`、`yi.js:4`——测试中逐条复现了这些错误借用。

列号约定：SourceMap 生成列是 **0 基**；V8/Chromium 堆栈列号是 **1 基**，
`parseStackFrames` 统一减 1。真实抛点位于映射区间深处，测试同时验证原始列与
换算列归因一致（±1 不改变行归属）。

---

## 2. 目录结构

```
workspace/
├── index.html                 # 浏览器核验台入口（经 HTTP 打开）
├── src/
│   ├── styles.css             # 核验台样式
│   ├── core/
│   │   ├── vlq.js             # Base64 VLQ 编解码（零依赖）
│   │   ├── sourcemap.js       # Source Map v3 解析 + 无原稿段识别
│   │   ├── resolver.js        # 区间归因 + 堆栈帧解析 + 旧逻辑对照
│   │   ├── card.js            # 公开错误卡视图模型（无原稿分支不读源）
│   │   ├── source-store.js    # 懒加载 SourceStore + ReadLedger + 字节预算
│   │   ├── diagnostics.js     # 工单/批次流水线 + 标准 T1/T2 定义
│   │   └── fixture-plan.js    # 随题合成样例唯一事实源（浏览器/Node 共用）
│   └── app/
│       ├── main.js            # 页面渲染、列检查器、Worker 真实执行、工单台账
│       └── selftest.js        # 浏览器内断言自检（与 Node 测试同构）
├── data/                       # 随题合成夹具（已提交，可直接被静态服务）
│   ├── jia.js                 # 甲单元，恰好 128 字节
│   ├── yi.js                  # 乙单元，恰好 128 字节
│   ├── bundle.js              # 单行发布包（547 字符，15 个 atom）
│   ├── bundle.js.map          # 标准 v3 map（11 个 1 字段无原稿段）
│   └── manifest.json         # 列区间/无原稿范围/场景期望清单（工单 T1/T2 定义在 src/core/diagnostics.js）
├── scripts/
│   ├── serve.mjs              # 零依赖 127.0.0.1 静态服务器（含穿越防护）
│   ├── build-fixtures.mjs     # 从 fixture-plan 重新生成 data/
│   ├── browser-smoke.mjs      # headless Chrome 真实浏览器冒烟
│   └── verify.mjs            # 测试 + 浏览器冒烟总核验
└── test/                       # node:test 真实测试套件
    ├── vlq.test.mjs
    ├── sourcemap.test.mjs
    ├── fixtures.test.mjs
    ├── resolver.test.mjs
    ├── execution-stack.test.mjs    # Node vm 真实执行 bundle 捕获 V8 堆栈
    ├── minimization.test.mjs       # T1/T2 数据最小化与预算
    ├── card.test.mjs
    ├── server.test.mjs             # 真实 localhost HTTP
    ├── browser-selftest.test.mjs   # 页面自检模块的 Node 同构执行
    ├── browser-smoke.test.mjs       # headless Chrome E2E
    └── performance.test.mjs         # 5 万段规模性能
```

---

## 3. 运行浏览器入口

需要 Node.js ≥ 18（本机核验使用 Node v24.15.0）。**无需 `npm install`**
（工程零运行时依赖）。

方式 A —— 自带零依赖静态服务器（推荐）：

```bash
node scripts/serve.mjs            # 默认 http://127.0.0.1:8123/
# 可选：node scripts/serve.mjs --port 8200 --root .
```

方式 B —— Python 静态服务器（在工作区根目录）：

```bash
python3 -m http.server 8123
```

然后浏览器打开：

```
http://127.0.0.1:8123/
```

> 不要用 `file://` 直接双击 `index.html`：ES Module 与 `fetch` 在 `file://`
> 下会被浏览器拦截。服务器只监听 `127.0.0.1`，不对外暴露。

页面包含五个核验区：

1. **同一生成行交错区间可视化**：等比色条 + 按 atom 切分的真实单行代码，
   点击任意段即把该段起点送入检查器；
2. **生成列检查器**：输入/拖动列号，显示正确归因卡与旧逻辑借用对照；
   勾选“附加原稿行摘录”才会真实读取单元正文并显示台账；
3. **五个真实执行场景的错误卡**：页面内 Web Worker 真实执行 `data/bundle.js`，
   捕获 Chrome/V8 堆栈列并归因（`jia-l3`、`jia-l4`、`yi-l3`、`yi-l4`、`wrap-guard`）；
4. **工单 T1 / 批次 T2**：逐帧归因、旧逻辑对照、原稿读取台账与约束检查；
5. **浏览器内断言自检**：与 Node 套件同构的断言列表；全部通过后页面写入
   `SELFTEST_ALL_PASS` 成功标记（供冒烟脚本与人工核验）。

建议手动边界点：`373`（包装守卫 → 无原稿，旧逻辑借 `yi.js:4`）、
`160`（甲 L3 起点）、`159/160`、`192/193`、`211`（乙 L3）、`350/351`、
`403/404`。

---

## 4. 运行测试与核验

```bash
# 完整 Node 测试套件（默认发现 test/ 下全部 *.test.mjs）
node --test
# 或：npm test

# 总核验：显式跑全部测试文件，再跑真实浏览器冒烟
node scripts/verify.mjs                # 含浏览器冒烟
node scripts/verify.mjs --skip-browser # 无浏览器环境时只跑测试

# 仅浏览器冒烟（自动查找 Chrome/Edge/Chromium；也可用 CHROME_BIN 指定）
node scripts/browser-smoke.mjs
# 或：npm run smoke:browser

# 从唯一计划重新生成 data/ 合成夹具（产物已提交，测试会校验二者一致）
node scripts/build-fixtures.mjs
```

### 本机实测结果（2026-12-09，macOS / Node v24.15.0 / Google Chrome 158）

- `node --test`：**42 项测试全部通过，0 失败、0 跳过**，核心套件耗时约 0.14s；
  含浏览器冒烟的整轮约 8s（headless Chrome 真实打开页面，Worker 5/5 堆栈归因，
  页面写出 `SELFTEST_ALL_PASS`）。
- 性能测试：50,000 个 segment 下 20,000 次 `resolveFrame` 耗时约 **7.4ms**。
- 浏览器冒烟脚本在找不到浏览器时返回 `skip`（不算失败），因此 CI 无浏览器时
  `node --test` 仍全绿；有 Chrome/Edge/Chromium 时执行真实 E2E。

### 测试覆盖的“正常 + 边界”条件

- **VLQ**：规范已知向量、多字符、随题全部增量 token、2000 组确定性伪随机往返、非法输入；
- **Map 解析**：提交 map 的 15 段/11 无原稿/4 映射、跨 segment 相对状态与生成行重置、
  哨兵来源、version/mappings/JSON 畸形；
- **夹具一致性**：两个单元精确 128B 且与计划常量逐字符一致、bundle 物理单行且等于
  计划拼接、磁盘 `mappings` 与计划编码**逐字符相同**、manifest 区间表一致、
  map 不内嵌 `sourcesContent`；
- **归因边界矩阵**：32+ 列覆盖每个区间起点/内部/末列/边界两侧/超出行尾；
- **借用回归**：包装列 `193` 旧逻辑借 `jia.js:3`、`245` 借 `yi.js:3`、
  `373/404` 借 `yi.js:4`；正确解析全部为 `no-original`；业务列新旧一致；
- **真实执行堆栈**：在 Node `vm` 中运行提交的 `bundle.js`，用真实 V8 堆栈顶帧
  验证落回 `jia.js:3/4`、`yi.js:3/4`，`wrap-guard` 顶帧为无原稿，且每条堆栈
  都含包装段帧；浏览器侧由 Web Worker + headless Chrome 再验一遍；
- **数据最小化**：T1 加载器抛错证明零读取；T2 台账 128B 且仅 `jia.js`；
  含乙的混合批次在 128B 预算下被 `SourceBudgetExceededError` 拒绝并留账 256B；
  未开内部详情时零读取；缓存命中不重复记账；
- **HTTP 服务**：经真实 localhost 请求验证 `/`、`/data/bundle.js.map`、
  `/data/jia.js`、`/__health` 的状态码与 MIME、404、`%2e%2e` 穿越被拒、POST 405；
- **防御性**：非法行/列参数抛 `RangeError`，畸形 map 抛错而非静默错归因。

---

## 5. 数据最小化的强制方式

1. `resolveFrame` / `buildPublicCard` 是纯函数/纯数据，无 IO；无原稿卡片的
   返回路径上**不存在** `SourceStore` 调用；
2. 只有 `attachInternalSnippet` 与 `collectInternalDetails` 会按
   `status==='original'` 帧引用的来源懒加载单元正文；无原稿帧不产生来源需求；
3. `ReadLedger` 记录每次真实读取的来源与字节数（缓存命中不重复记账），
   `evaluateLedgerConstraints` 校验总量上限、必读/禁读来源与精确来源集合；
4. `collectInternalDetails` 的 `budgetBytes` 在读取后校验，超限抛
   `SourceBudgetExceededError`，工单流水线捕获并在结果中给出 `budgetError`；
5. SourceMap 不携带 `sourcesContent`，避免 map 本身夹带原稿正文。

因此题面两条量化约束可被任何核验者复现：

- T1（仅包装段）：`ledger.summary() = { totalBytes: 0, sourcesRead: [] }`；
- T2（夹包装、实涉甲）：`{ totalBytes: 128, bySource: { 'jia.js': 128 },
  sourcesRead: ['jia.js'] }`，`yi.js` 为 0。

---

## 6. 安全与边界说明

- 仅使用合成输入与 `127.0.0.1` 本地服务；代码中无任何外部主机/CDN/统计请求，
  样式使用系统字体栈；
- 静态服务器绑定回环地址，对 URL 解码后做 `normalize` 与根目录前缀校验，
  拒绝路径穿越；响应带 `X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、
  `Cache-Control: no-store`；
- 不实现、不测试任何漏洞利用、过滤绕过、入侵或规避；本工程只做本地前端功能、
  性能与防御性数据最小化验证；
- 浏览器冒烟通过子进程启动静态服务器（避免 `spawnSync` 阻塞事件循环导致
  服务器无法响应），Chrome 使用临时 `--user-data-dir`，不读取任何凭据或用户数据。

## 7. 环境与复现备注

- Node.js ≥ 18（使用全局 `fetch`、`TextEncoder`、`node:test`）；实测 v24.15.0；
- 浏览器 E2E 需要本机安装 Google Chrome / Chromium / Microsoft Edge，
  或设置 `CHROME_BIN`；缺失时冒烟与 `browser-smoke` 测试按 skip 处理；
- 修改 `src/core/fixture-plan.js` 后运行 `node scripts/build-fixtures.mjs`
  重新生成 `data/`；`test/fixtures.test.mjs` 会校验提交的数据文件与计划一致。
