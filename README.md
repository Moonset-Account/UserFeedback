# 表格撤销档案 · 紧凑持久化（16 KiB 预算）

实现飞书原始题面：一个「每轮只改表格中一个单元格」的编辑器，同一格可连续改写，
**撤销到任意一轮都得到当时的完整表格**；32 行 × 4 列做 32 次编辑后，按 UTF-8 序列化的
**撤销持久数据不得超过 16 KiB（16384 字节）**，45 行 × 4 列 / 45 次编辑同样满足；
**页面关闭后，仅凭撤销档案与当前表格即可复原全部轮次**。

本仓库是零依赖、纯静态前端实现：原生 ESM + 原生 DOM，无构建步骤、无 npm 依赖、
不联网、不访问任何外部目标；所有测试输入均为本地确定性合成数据。

---

## 1. 题面原文（原样收录）

> 编辑器每轮只改表格中的一个单元格，同一格可连续改写，撤销到任一轮都应得到当时完整表格。32次编辑后，撤销档案已经占到85206字节。32行四列的表格做32次编辑，按UTF-8序列化后，供撤销使用的全部持久数据不能超过16KiB。行数和编辑次数增加到45时也要满足；页面关闭后仅凭这些数据和当前表格复原。

题面中的 **85206 字节** 是「每轮保存整张表快照」的朴素撤销档案体积。本仓库在同一规模的
确定性合成负载上内置了该朴素基线的实测对照（页面右侧仪表与 Node 测试的 `[bench]` 日志）。

## 2. 核心思路：逆差分日志 + 当前表锚点

朴素实现每轮存一份完整快照：32 轮 × 128 格，重复保存了几乎整张表，因此涨到 85206 B。

本实现每轮只记录一条**逆差分**：

```
entries[j] = [cellIndex, oldValue]   // 第 j+1 轮把 cellIndex 从 oldValue 改成了新值
cellIndex = row * cols + col
```

持久化分两份逻辑数据（与题面「这些数据和当前表格」一一对应）：

| 数据 | 存储键 / 文件 | 内容 | 是否受 16 KiB 约束 |
| --- | --- | --- | --- |
| 撤销档案 | `localStorage["feishu-table-undo:archive:v1"]` | FTU1/FTUZ1 文本，仅含坐标与改写前旧值 | **是，≤ 16384 UTF-8 字节** |
| 当前表格 | `localStorage["feishu-table-undo:current:v1"]` | JSON `{rows, cols, cells}`，即最新一轮 S_N | 否（题面把它作为复原锚点单独给出） |

**任意轮次复原**：给定当前表 S_N 与档案，求第 k 轮完整表 S_k 时，从 S_N 复制一份，
按 j = N … k+1 反向执行 `T[entries[j-1].index] = entries[j-1].oldValue` 即可。
同一格连续改写时，链上每个旧值都被完整保存，因此逐轮回退与任意跳转都精确。

**编码**（`src/codec.js`）：

- `FTU1`：行式 UTF-8 文本。首行魔数 `FTU1`，次行 `rows\tcols`，其后每条记录
  `index\t<转义后的旧值>`。对 `\`、Tab、LF、CR、C0 控制符与 DEL 做转义
  （`\n \r \t \\ \u00xx`），中文/emoji 等非 ASCII 字符原样以 UTF-8 保存——
  因此按 `TextEncoder` 计字节与题面「按 UTF-8 序列化」口径一致。
- `FTUZ1`（自动启用）：当压缩后更小时，把 FTU1 文本做 UTF-8 → 自研极简 LZ77
  （块标志 + 字面量/匹配项，窗口 4096、匹配 3..258）→ Base64，得到纯 ASCII 文本。
  `parseArchive` 自动识别两种格式；`serializeArchive` 永远返回两者中 UTF-8 字节更小的一个。

**编辑语义**：值未变化是 no-op，不产生轮次；在历史中间轮次编辑会从该轮建立新分支并
截断后续轮次（标准撤销栈行为），截断后的前缀仍可完整复原。

## 3. 目录结构

```
index.html              浏览器入口（题面卡片 + 挂载点 + 自检面板）
styles.css              全部样式（响应式，无外部字体/CDN）
package.json            npm 脚本：npm test / npm run serve（无依赖）
src/
  codec.js              FTU1/FTUZ1 编解码、UTF-8 字节计量、LZ77+Base64
  core.js               TableHistory 模型：提交/撤销/重做/跳转/任意轮重建、朴素基线
  persistence.js        localStorage 存取、内存 stub、复原包导入导出
  benchmark.js          确定性合成场景（32×4/32、45×4/45 及边界压力负载）+ 独立 oracle
  ui.js                 极简 DOM helper
  editor.js             编辑器控制器：表格、时间线、体积仪表、持久化按钮、事件
  app.js                页面引导 + window.FTU 自动化 API
  selfcheck.js          浏览器内运行同一套测试 + DOM 冒烟，渲染结果到页面
tests/
  harness.js            零依赖测试运行器/断言（Node 与浏览器共用）
  core.tests.mjs        真实测试用例（正常/边界/尺寸/复原/性能，共 20+ 项）
  run-tests.mjs         Node 入口：node tests/run-tests.mjs
scripts/
  serve.sh              一键启动本地静态服务（python3，绑定 127.0.0.1:8123）
  test.sh               一键运行 Node 测试
```

## 4. 运行与核验

### 4.1 启动本地 HTTP 静态服务（浏览器入口）

要求：本机有 Python 3（macOS 自带 `python3`）或 Node。**不要用 `file://` 直接打开**
（ES Module 在 file 协议下会被浏览器 CORS 拦截）。

```bash
# 方式 A：仓库脚本
bash scripts/serve.sh            # 默认 127.0.0.1:8123，可用参数换端口：bash scripts/serve.sh 8200

# 方式 B：直接用 Python
python3 -m http.server 8123 --bind 127.0.0.1

# 方式 C：npm
npm run serve
```

然后浏览器打开：

```
http://127.0.0.1:8123/index.html
```

页面打开后会：

1. 若 localStorage 中已有档案+当前表（即「关闭后重开」），自动复原到最新轮并提示；
2. 首次访问自动载入 **32×4 / 32 次编辑** 的确定性合成场景，右侧仪表立即显示
   「PASS · ≤ 16 KiB」、档案字节数、朴素基线实测字节与压缩倍数；
3. 页面底部「浏览器内真实测试」面板自动运行全部测试（含 DOM 冒烟），显示
   `N/N 通过`；`<html>` 上写入 `data-selftest-done/passed/failed/total`，
   控制台输出 `[FTU self-test] x/y passed`。

页面上可手动核验：

- 点击 `45 行 × 4 列 · 45 次编辑`，仪表切换到第二组验收场景，仍为绿色 PASS；
- 在表格中改任意单元格（失焦或 Enter 提交一轮；Esc 取消），左侧时间线新增一轮；
- 点击时间线任意 `#k` 或「↶ 撤销 / ↷ 重做 / 回到最新轮」，表格立即变为该轮完整内容；
- 点击 `保存并刷新页面（关闭复原演练）`：页面刷新后从 localStorage 复原，
  时间线与所有轮次仍可跳转；
- `导出撤销档案 (.ftu)` 得到的就是受预算约束的持久文本（可用文本编辑器查看 FTU1 记录）；
  `导出复原包 (.json)` 含档案+当前表，可用 `导入复原包` 还原。

### 4.2 运行 Node 测试（真实断言，非占位）

```bash
node tests/run-tests.mjs     # 或 bash scripts/test.sh，或 npm test
```

需要 Node ≥ 16（使用全局 `TextEncoder`；无需安装任何依赖）。成功时末尾输出：

```
Tests: <n> | Passed: <n> | Failed: 0
RESULT: PASS
```

测试过程中会打印真实基准行，例如：

```
[bench] 32x4/32 naive=<实测>B compact=<实测>B (FTU1, plain=<实测>B)
[bench] 45x4/45 naive=<实测>B compact=<实测>B (FTU1, plain=<实测>B)
[bench] harsh 45 same-cell long: naive=... archive=... plain=... encoding=FTUZ1
```

> 说明：具体字节数由确定性生成器在运行时实测产生，不以任何编造数字充当结果；
> 两条强制验收断言是 `archiveBytes <= 16384`（两组标准场景及一个 45 次同格超长改写的
> 压缩压力场景），以及「逐轮重建表与独立 oracle 完全 deepEqual」。

### 4.3 浏览器自动化 / 外部核验接口

页面暴露稳定全局对象（三个别名等价）：`window.FTU` / `window.FeishuTableUndo` /
`window.UndoTableEditor`，并在 `<html data-ftu-ready="1">` 就绪后可用：

```js
FTU.getState()
// { rows, cols, rounds, cursor, encoding, archiveText, archiveBytes,
//   plainArchiveBytes, budgetBytes: 16384, withinBudget,
//   currentTable: [...], latestTable: [...], entries: [[index, oldValue], ...], naiveBytes }

FTU.loadScenario('s32')   // 32×4/32；也支持 's45'
FTU.loadScenario('s45')   // 45×4/45
FTU.reset(32, 4)          // 空白表
FTU.editCell(row, col, value)
FTU.undo(); FTU.redo(); FTU.goTo(17)
FTU.runBenchmarks()       // 返回两组标准场景的实测体积行
FTU.runSelfTests()        // 返回浏览器测试 summary（也会自动运行）
```

仪表节点自带可被脚本读取的状态属性：
`[data-meter-panel]` 上的 `data-archive-bytes`、`data-budget="16384"`、
`data-budget-ok="true|false"`、`data-encoding`、`data-rounds`、`data-cursor`、
`data-naive-bytes`；自检结果在 `<html data-selftest-passed=... data-selftest-failed=...>`。

直接核验持久化口径（在页面控制台或自动化中）：

```js
const raw = localStorage.getItem('feishu-table-undo:archive:v1');
new TextEncoder().encode(raw).length          // 即受 16 KiB 约束的 UTF-8 字节数
JSON.parse(localStorage.getItem('feishu-table-undo:current:v1')) // 当前表锚点
```

### 4.4 建议的人工核验清单

1. `bash scripts/serve.sh` 启动，浏览器打开入口，自检面板全部通过；
2. 首次加载的 32×4/32 场景仪表为绿色，档案字节远小于 16384，基线为数万字节量级；
3. 切到 45×4/45，仍绿色；用控制台 `FTU.runBenchmarks()` 查看两组实测；
4. 对 32 场景逐一点击时间线 `#0…#32`，核对表格与题面语义（任意轮完整表）；
5. 连续两次以上改写同一格（页面手动或 `FTU.editCell(0,0,'a'); FTU.editCell(0,0,'b')`），
   再逐轮撤销，值链正确；
6. 点「保存并刷新页面」，刷新后数据仍在、可撤销到任意轮；
7. `node tests/run-tests.mjs` 全绿。

## 5. 测试覆盖（正常 + 边界 + 性能 + 尺寸）

`tests/core.tests.mjs` 与浏览器自检共用同一份注册用例，覆盖：

- **正常**：单格编辑、撤销/重做/任意轮跳转；32×4/32 与 45×4/45 全 33/46 轮
  与独立模拟 oracle 逐格 deepEqual；180 个坐标全覆盖；
- **同格连续改写**：a→b→c→d 链上每一轮完整表精确；
- **尺寸硬约束**：两组标准场景 `archiveBytes ≤ 16384`，且朴素基线 > 16384、
  紧凑档案比基线小 20 倍以上；`runStandardChecks()` 汇总；
- **关闭复原**：用档案文本 + 当前表文本构造全新 `TableHistory`，逐轮比对 oracle；
  localStorage 形状的内存 stub 存取；JSON 复原包导出/导入；
- **边界数据**：空串、Tab/LF/CR/反斜杠/引号、C0 控制符与 DEL 转义往返、
  中文/emoji/组合字符的 UTF-8 字节计量与往返、超长模板字符串；
- **极端压力**：45 次编辑全部改写同一格、每值约 0.3–0.7 KB 高度模板化长文本
  （朴素差分约 21 KB，自动 FTUZ1 压缩后仍 ≤ 16 KiB，且逐轮可复原）；
  16×4 随机坐标 unicode 场景；500 次编辑压力正确性与耗时；
- **语义边界**：相同值 no-op 不增轮；历史中间编辑触发分支截断；非法轮次/坐标抛错；
  损坏档案被拒绝；编解码器幂等与「选最小表示」；
- **DOM 冒烟（仅浏览器）**：真实挂载渲染 `R*C` 个输入框、API 编辑回显、
  撤销回退、时间线按钮点击跳转后 128 个输入与重建表一致、仪表 `data-budget-ok`。

测试只用合成输入与 localhost；不包含任何漏洞利用、过滤绕过或入侵相关内容。

## 6. 隐私、安全与环境说明

- 仅使用浏览器本地 `localStorage` 与本地文件下载/导入；无任何网络请求、无 CDN、
  无统计、无凭据读取；服务仅绑定 `127.0.0.1`。
- 不安装任何依赖（`package.json` 无 dependencies/devDependencies）；
  Node 测试仅用内置能力，静态服务可用系统 Python 3。
- 若运行环境的命令权限层拦截了脚本执行，可直接用浏览器打开 HTTP 入口——
  页面会自动执行同一套测试并展示结果；Node 测试可在具备权限的终端执行
  `node tests/run-tests.mjs`。

## 7. 设计取舍备注

- 受预算约束的度量对象严格是**撤销档案序列化文本的 UTF-8 字节数**（页面
  `data-archive-bytes` 与 `FTU.getState().archiveBytes`）；当前表格锚点按题面
  「这些数据和当前表格」的措辞单独持久化、单独计量并在仪表上透明列出，
  避免把锚点混入撤销档案口径。
- 默认格式 FTU1 是可读的逆差分文本；FTUZ1 是纯本地压缩的自动兜底，
  两种格式都有往返测试，且持久化读取自动兼容。
