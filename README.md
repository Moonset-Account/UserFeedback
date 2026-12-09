# 刻度制作台 · 混排方向整数像素布局（飞书题面实现）

在真实浏览器中混排 `ltr`（左起）与 `rtl`（右起）两种阅读方向的标尺制作台：
5/7 列整数像素分配、侧栏行固定扣除 5px、`127px ÷ 7` 的余数 1px 固定落在阅读起点、
37 行一次换宽批次的布局次数控制，以及逐列边线方向的真实 DOM 核验。

题面原文原样保存在 [`PROBLEM.md`](./PROBLEM.md)，本仓库不改写题面。

- 纯合成数据（确定性生成的 37 行样本与 3 个校准标本），无任何外部数据/凭据。
- 只通过 `127.0.0.1` 本地静态服务访问；不联网安装依赖（零第三方依赖）。
- 只做前端功能与性能验证，不包含任何漏洞利用、过滤绕过或入侵相关内容。

---

## 1. 快速打开（本地 HTTP 静态服务）

需要 Python 3（macOS 自带 `python3` 即可）。在本目录执行：

```bash
python3 -m http.server 8123 --bind 127.0.0.1
# 或：bash scripts/serve.sh
```

然后用本机浏览器打开：

| 入口 | 地址 | 说明 |
| --- | --- | --- |
| **制作台（主入口）** | http://127.0.0.1:8123/index.html | 校准标本 + 37 行样本 + 宽度切换 + 38 次反例对照 |
| **浏览器自测页** | http://127.0.0.1:8123/tests.html | 24 项零依赖断言，含真实 DOM 几何与批次性能契约 |

> 页面使用 ES Module，直接双击 `file://` 打开会被浏览器 CORS 拦截，请务必走上面的 HTTP 地址。
> 端口被占用时可换：`PORT=8200 bash scripts/serve.sh`，或 `python3 -m http.server 8200 --bind 127.0.0.1`。

### 手动核验看点

1. 顶部校准区三张卡片：
   - `127px ÷ 7 · 左起`：列宽数字 `19 18 18 18 18 18 18`，蓝色余数列（19px）在**物理最左**，蓝色边线即阅读起点侧；
   - `127px ÷ 7 · 右起`：同样 `[19,18×6]` 的阅读序分配，但 19px 蓝列在**物理最右**；
   - `127px ÷ 5 · 左起（对照）`：`[26,26,25,25,25]`。
2. 点击右上角分段控件「宽幅 1180px」：37 行**一次批次切换**；绿色状态条显示
   `批次内强制布局读取 0 次 · 几何核验 通过`。观察 R02/R06 等 RTL 行的宽列在右侧、
   R05/R01 等 LTR 行的宽列在左侧，互为镜像。
3. 带「侧栏多占 5px」徽章的行（R03、R08、R13、R18、R23、R28、R33）标尺实际宽 = 档位宽 − 5，
   行尾有一条 5px 斜纹侧栏轨道，标尺列宽之和严格等于标尺实际宽。
4. 点击「运行 37 行朴素对照」：页面仪表显示朴素反例 **38 次**布局强制读取
   （`offsetWidth ×37 + offsetHeight ×1`），优化批处理 **0 次**。

---

## 2. 自动化测试与性能核验

环境要求：Node.js ≥ 18（开发机实测 v24.15.0，使用内置 `node:test` 与全局 `WebSocket`/`fetch`）；
浏览器核验需要本机安装 Google Chrome / Chromium / Edge（脚本会自动探测，也可用 `CHROME_BIN` 指定）。
**不需要 `npm install`，没有任何第三方依赖。**

```bash
# A. 纯布局模型单元测试（node:test；含 5000 组随机属性用例）
node --test test/ruler-layout.test.mjs
npm run test:unit

# B. 在真实本机 Chrome（Headless + CDP）中打开 tests.html，读取 24 项结果
node test/cdp-browser-tests.mjs
npm run test:browser

# C. CDP 原生布局审计：Performance.getMetrics().LayoutCount 差值 + 几何 + 截图
node test/cdp-layout-audit.mjs
npm run audit:layout

# 一键依次执行 A + B + C
npm test
```

B、C 脚本会自己在 `127.0.0.1:8123` 拉起静态服务、用独立临时 `user-data-dir` 启动 Chrome，
结束后自动清理；可用 `PORT=xxxx` 改静态端口。产物写入 `test-results/`：

- `browser-tests.json`：24 项浏览器测试的完整记录与页面异常；
- `layout-audit.json`：各阶段 `LayoutCount` / `RecalcStyleCount` 增量、页面仪表计数、几何结论；
- `index-wide-top.png` / `index-wide-rows.png`：切换到 1180px 后的真实 Chrome 截图。

### 测试覆盖（正常 + 边界 + 性能，全部为真实执行的断言）

**A. 纯模型（`test/ruler-layout.test.mjs`，8 个用例；浏览器套件 A 组另有 11 项）**

- 题面点名：`127/7` LTR → `[19,18×6]`；RTL 阅读序相同但 19px 列物理区间 `[108,127]`；
- `127/5` → `[26,26,25,25,25]`；整除 `126/7`；`7/7` 全 1；
- 边界：`3/7 → [1,1,1,0,0,0,0]`、`0/7` 全 0、`1/5`；
- 非法输入（列数 0/负数/小数、总宽负数/小数、未知方向）全部抛错；
- 5000 组确定性伪随机组合：整数性、求和守恒、宽度极差 ≤ 1、余数必在阅读起点前 N 列、
  物理区间无重叠无缝隙铺满；
- 37 行真实样本配置在 960/1180 两档、各自扣除 5px 侧栏后全部通过拼接核验。

**B. 真实 DOM（`js/tests.js` B 组，在 Chrome 中对真实渲染读取 `getBoundingClientRect`）**

- 37 行全部挂载，列数/方向/内联宽度与数据一致；960 初始档 37/37 几何通过；
- 一次切到 1180 后 37/37 通过：列宽等于整数分配、列盒物理左缘等于模型坐标、
  列宽之和 ≈ 标尺宽、每列边线宽恰为 1px 且贴在阅读起点侧
  （LTR 贴列左缘、RTL 贴列右缘）；
- 侧栏行 R03：`1180−5=1175 = 7×167+6 → [168×6,167]`；
- R02(RTL)/R01(LTR) 首列与边线的物理侧断言；
- 127/7 LTR/RTL 真实标本的 19px 余数列物理位置；`7/7`、`3/7`（含 0 宽列）边界标尺；
- 换宽后列内数字标签同步为新分配（R01 → `236×5`，R02 → `[169×4,168×3]`）。

**C. 批次性能契约（`js/tests.js` C 组 + CDP 审计）**

- 优化批处理写阶段对布局强制读取 API（`offsetWidth/Height`、`clientWidth`、
  `getBoundingClientRect`、`getComputedStyle` 等）的调用计数为 **0**，断言 ≤ 5；
- 朴素反例在同一 37 行夹具上精确产生 **38** 次布局强制读取
  （`offsetWidth ×37 + offsetHeight ×1`）；
- CDP 原生 `LayoutCount` 差值给出浏览器侧权威数字（见下表）。

---

## 3. 本次环境的实测结果（2026-12-09，本机 Google Chrome + Headless CDP）

以下数字均来自上述脚本在本机的真实运行，原始数据见 `test-results/*.json` 与截图：

| 核验阶段 | 页面批次布局读取 | CDP 原生 `LayoutCount` 增量 | 几何核验 |
| --- | ---: | ---: | --- |
| 优化批处理 960 → 1180（真实按钮同一流程） | **0** | **2**（预算 ≤ 5） | 37/37 通过 |
| 优化批处理 1180 → 960（回切） | **0** | **2**（预算 ≤ 5） | 37/37 通过 |
| 基准夹具上的优化批处理（纯批次） | **0** | **1** | 通过 |
| 朴素逐行反例（37 行，复现题面 38） | **38**（37×`offsetWidth` + 1×`offsetHeight`） | **38** | — |

- `node --test test/ruler-layout.test.mjs`：**8/8 通过**（含 5000 组属性用例）。
- `node test/cdp-browser-tests.mjs`（经 CDP 在真实 Chrome 加载 `tests.html`）：
  **合计 24 项 · 通过 24 · 失败 0**，页面无未捕获异常（仅可选 favicon 已用内联 data URI 消除）。
- `node test/cdp-layout-audit.mjs`：**全部断言 PASS，`test-results/layout-audit.json` 中 `passed: true`**。

数字说明（避免两种计数混淆）：

- 页面内 `LayoutReadMeter` 统计的是**批次内对布局强制 API 的调用次数**：优化路径在写阶段
  不读布局，故为 0；朴素路径有 38 次调用。
- CDP `Performance.getMetrics().LayoutCount` 是**浏览器真实完成的布局次数**。朴素反例中
  每行「写宽度 → 读 `offsetWidth`」强制一次布局，循环末再以 `body.offsetHeight`
  冲刷最后一次标签回写，实测正好 **38**，与题面「37 行样本经历了 38 次浏览器布局」一致。
- 优化路径把 37 行 × 5/7 列的全部写入放在同一个同步写阶段、期间零读取，浏览器在帧末
  合并为 **1 次**布局（纯批次审计 stage4 实测 1）；走完整按钮流程时，核验结果面板的回写
  落在下一帧，CDP 窗口内合计 **2** 次，仍远低于「最多 5 次」的预算。

---

## 4. 实现要点

### 4.1 唯一宽度真相与余数前置（`js/ruler-layout.js`）

```
base = floor(total / columns); rem = total - base*columns;   // 0 ≤ rem < columns
阅读顺序前 rem 列宽度 = base + 1，其余 = base
```

- 所有宽度都是非负整数 CSS px，从算法上杜绝半像素分配；
- 返回数组按**阅读顺序**排列；`physicalColumns()` 再给出物理坐标：
  - `ltr`：阅读下标 k 的列盒 `[prefix(k), prefix(k)+width(k)]`，起点边线在左缘；
  - `rtl`：阅读下标 0 贴物理右缘，列盒 `[total-prefix-before-width, total-prefix-before]`，
    起点边线在右缘。
- 因此 `127/7` 的余 1px 在 LTR 属于物理最左列（19px，区间 `[0,19]`），
  在 RTL 属于物理最右列（19px，区间 `[108,127]`）。

### 4.2 一次切换的批处理（`js/studio.js`）

- 切换目标只有一个整数宽度 `W`；每行标尺实际宽 `W - row.sidebar`（`sidebar ∈ {0,5}`），
  列宽由纯函数算出；全部行的 DOM 写入在一个同步循环内完成，**不做任何布局读取**
  （`applyWidthBatch` / `applyRulerWidth`）。
- 列元素使用 `flex: 0 0 auto` + 内联整数 `width`，不伸缩、不收缩、无 gap；
  `.ruler` 与 `.ruler-col` 不使用会改变盒宽的 border/padding（外框用不占布局的
  `box-shadow`），保证「列宽之和 === 标尺实际宽度」。
- 边线是真实的 1px 子元素 `.col-edge`，用逻辑属性 `inset-inline-start: 0` 定位：
  浏览器原生地在 LTR 贴列左、RTL 贴列右；测试再用 `getBoundingClientRect` 逐列复核。
- 渲染后才进入只读核验阶段（`js/geometry.js`），其读取不计入换宽批次预算；
  CDP 审计用原生计数器做权威判定。

### 4.3 37 行合成样本（`js/samples.js`）

确定性 LCG 生成、可复现：R01–R37；`i%3===0` 为 5 列（13 行）其余 7 列（24 行）；
奇偶交替 LTR/RTL（19 / 18）；`i%5===2` 的 7 行带 5px 侧栏。另有题面点名的
127/7 LTR、127/7 RTL、127/5 三个校准标本。

### 4.4 文件结构

```
index.html               制作台入口（HTTP 打开）
tests.html               浏览器测试入口
css/studio.css           制作台与标尺样式（整数几何纪律 + 逻辑方向）
css/tests.css            测试页样式
js/ruler-layout.js       整数分配 + 方向物理模型（浏览器/Node 共用，无 DOM）
js/samples.js            37 行合成样本与校准标本
js/layout-meter.js       批次内布局强制读取仪表（包装布局读取 API）
js/geometry.js           真实 DOM 几何/边线方向核验
js/studio.js             制作台渲染、优化批处理、38 次朴素反例基准
js/main.js               index.html 装配、控件与 window.__AUDIT__ 钩子
js/test-harness.js       零依赖断言/runner
js/tests.js              24 项浏览器测试
test/ruler-layout.test.mjs   Node 单元测试（node:test）
test/cdp-utils.mjs       静态服务 + Chrome 启动 + 最小 CDP 客户端
test/cdp-browser-tests.mjs  真实 Chrome 跑 tests.html 的 runner
test/cdp-layout-audit.mjs   原生 LayoutCount 审计 + 截图 + JSON 报告
scripts/serve.sh         本地静态服务便捷脚本
test-results/            本次真实运行的 JSON 报告与截图（证据产物）
PROBLEM.md               飞书原始题面原文
```

---

## 5. 复现实验结论（一句话）

同一批 37 行换宽：朴素逐行读写在真实 Chrome 中产生 **38 次原生布局**；
本实现的纯写批处理把批次压缩到 **1–2 次原生布局（≤ 5）**，
同时 37/37 行刻度严格铺满实际整数宽度，127÷7 的多余 1px 在左起/右起时都位于阅读起点，
每列 1px 边线都落在正确的一侧。
