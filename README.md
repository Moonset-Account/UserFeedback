# 印版曝光并集 · 性能时间线两轮核验实验室

对应飞书题面（原文见 [`PROBLEM.md`](./PROBLEM.md)）：浏览器采集每张印版在观察窗内的曝光起止时刻；
一个曝光可被嵌套观察窗重复记录，求整场实际曝光毫秒数，**交集只计一次**；标签打开顺序与关闭顺序可以相反；
两轮记录以帧为界复用短标签名，第二轮开始时第一轮明细应已可回收；每轮汇总后，其他业务的同名后缀记录
`other/window` 必须保留，本轮 `exposure/window` 曝光条目残留数必须为 **0**。

随附样例：区间 `[0,7)`、`[3,8)`、`[8,10)`、`[12,12)` + 一条 `other/window` 记录
→ 并集 `[0,10)`，**整场 10 ms**；汇总后其他业务记录仍在，本轮逐段曝光记录清零。

## 这是什么

一个**零第三方依赖、纯原生 HTML/CSS/ESM JavaScript** 的前端实现，包含：

| 文件 | 作用 |
| --- | --- |
| `index.html` | 浏览器入口：样例自动核验、区间轨道可视化、两轮 `requestAnimationFrame` 帧界演示、自定义区间实验台、真实 Performance 台账 |
| `tests.html` | 浏览器测试套件页：23 项真实断言，结果写入 `window.__TEST_RESULTS__` 与 `#test-results` JSON |
| `js/core/interval.js` | 纯函数核心：半开区间合并/并集、标签开/关事件 FIFO 配对（顺序无关）、文本解析、格式化 |
| `js/core/scenarios.js` | 全部合成输入：公开样例、两轮事件流、`other/window` 记录参数 |
| `js/timeline/recorder.js` | 帧界轮次：写 Performance mark/measure、汇总、**按确切名称精确清理**、残留与他业务留存核验 |
| `js/test/harness.js` | 零依赖断言/运行器（浏览器与 Node 共用） |
| `js/test/suites.js` | 23 项用例定义（A 样例 / B 边界 / C 乱序 / D 两轮复用与回收 / E 真实 Performance） |
| `js/test/fake-perf.js` | 语义忠实的 `Performance` 替身，用于确定性测试清理策略与 WeakRef 回收 |
| `tests/node.test.js` | `node:test` 包装，复用同一套用例 |
| `tests/run-suites.mjs` | 共享套件的 Node 运行器（`--expose-gc` 下执行真实 GC 回收断言） |
| `serve.sh` | 仅用 Python 标准库的静态服务启动脚本（`bash serve.sh [端口]`） |
| `scripts/run-tests.sh` | 依次运行 node:test 与共享套件 |
| `tests/shared-runner.test.js` | node:test 包装：子进程验证 `npm test` 与 `npm run suites` 两条命令路径（含 gc=on） |
| `tests/e2e-browser.test.js` | 可选 E2E：自起静态服务，调用 check-http 与 CDP 无头 Chrome 核验（无浏览器自动 skip；`npm run test:e2e`） |
| `scripts/check-http.mjs` | 静态资源与关键标记 HTTP 核验 |
| `scripts/headless-verify.mjs` | 用本机 Chrome 无头跑 tests.html 与 `index.html?autorounds=1` 并断言 DOM/JSON |
| `scripts/verify-browser.sh` | 一键：按需起服务 → HTTP 核验 → Chrome 无头核验 |

所有数据均为合成输入（毫秒轴），页面不发起任何网络请求、不读取凭据、不访问外部目标。

## 一、启动浏览器入口（推荐）

在仓库根目录执行任一方式：

```bash
# 方式 A：自带脚本（python3 标准库，绑定 127.0.0.1，端口默认 8123）
bash serve.sh            # 或 bash serve.sh 8000
# 若已自行 chmod +x serve.sh，也可直接 ./serve.sh

# 方式 B：直接用 Python
python3 -m http.server 8123 --bind 127.0.0.1

# 方式 C：若本机有 Node，也可用任意静态服务器，例如
npx --yes serve .    # 本仓库未安装任何依赖；如环境允许临时拉取才可使用
```

然后用浏览器打开：

- 主入口：<http://127.0.0.1:8123/index.html>
- 测试页：<http://127.0.0.1:8123/tests.html>

> 必须通过 HTTP 静态服务打开（ES Module 不支持 `file://` 直接加载）；不需要构建步骤。

打开 `index.html` 后页面会**自动运行公开样例核验**，应看到：

- 大号结果 **10 ms**，合并段 `[0,10)`；`[12,12)` 标为零长度丢弃；
- 四个计数：汇总前本轮度量 **4**、汇总后残留 **0**、短标签标记残留 **0**、`other/window` **1**；
- “清理前时间线快照”表中四条 `exposure/window` 度量时长为 **7 / 5 / 2 / 0 ms**（Chromium 下使用
  `performance.measure(name,{start,end})` 的合成时间戳；旧浏览器自动回退到标记对真实时钟，汇总值仍由纯函数核心保证）；
- 判定条显示“核验通过：本轮残留 0，other/window 保留”。

点击 **“开始两轮帧界演示”**：两轮分别在 `requestAnimationFrame` 帧回调内完成记录与清理，
第二轮复用 `s0/e0…` 短标签名与 `exposure/window` 通道名；日志与两张轮次卡展示每轮计数，
最终绿色结论“两轮核验全部通过”。

也可以在 DevTools Console 自检：

```js
ExposureLab.runSampleVerification();                 // 重跑样例，返回完整摘要
ExposureLab.runTwoRounds();                         // 异步跑两轮帧界演示
ExposureLab.timeline();                              // 当前 performance 台账
performance.getEntriesByName('other/window');        // 始终 1 条
performance.getEntriesByName('exposure/window');      // 每轮清理后为 []
window.__SAMPLE_RESULT__;                           // 样例机器可读结果
window.__TWO_ROUNDS_RESULT__;                       // 两轮机器可读结果（点击演示后）
```

## 二、运行测试

需要 Node.js ≥ 18（开发环境验证版本：Node v24.15.0；浏览器验证使用本机 Google Chrome 无头模式）。

```bash
# 全部 Node 测试（node:test 原生 runner + 共享套件 runner，后者带 --expose-gc）
bash scripts/run-tests.sh

# 或分开运行
npm test                 # node --expose-gc --test tests/node.test.js
npm run suites           # node --expose-gc tests/run-suites.mjs
```

浏览器内测试：打开 <http://127.0.0.1:8123/tests.html>，页面自动运行 23 项断言并分组显示
`PASS/FAIL`；机器可读结果在 `window.__TEST_RESULTS__` 与页面底部
`<script id="test-results" type="application/json">` 中。

### 用例清单（真实断言，非占位）

- **A 题面样例**：A1 并集 `[0,10)`=10ms、空区间计数；A2 FakePerformance 上
  清理前 4 度量/8 标记、清理后双残留 0、`other/window`=1，且所有 `clear*` 调用都带确切名称、
  从不指向 `other/window`；A3 清理前快照时长 `[7,5,2,0]`。
- **B 并集边界**：包含、部分重叠、半开端点相接、零长度、空输入、逆序、完全重复、
  多段不相交、小数毫秒、`end<start`/非数字抛错、文本解析（中文逗号/注释/多种括号）。
- **C 标签顺序**：开序=关序的交叉配对、开序与关序相反的 LIFO 嵌套（两者并集相同）、
  第一轮事件流精确还原样例、第二轮反向嵌套得 13ms、无匹配关闭告警与非法 kind。
- **D 两轮复用与回收**：两轮复用同名短标签与通道后每轮残留 0、`other/window` 全程 1 条、
  最终时间线仅剩外业务度量；清理调用审计（无无参全清、每轮恰好一次按通道名清理）；
  `WeakRef` + `globalThis.gc()` 断言第一轮内部台账在 `executeRound` 返回后可被回收
  （未带 `--expose-gc` 时退化为“摘要不持有台账”的结构契约）。
- **E 真实 Performance**：在 Node/浏览器全局 `performance` 上跑一轮，断言总时长 7ms
  （`[0,4)+[2,6)`→`[0,6)` 与 `[8,9)`）、残留 0、外业务保留，并在用例结束自清理测试数据。

## 三、自动化核验（可选）

先启动服务（`bash serve.sh`），然后：

```bash
npm run check-http          # 校验 15 个入口/资源均 200 且含关键标记
npm run verify-browser      # 一键：按需起服务 + HTTP 检查 + Chrome CDP 无头核验
npm run test:e2e            # node:test 包装：自起服务并调用上述两项（无 Chrome 时 skip）
```

`scripts/headless-verify.mjs` 通过 Chrome DevTools Protocol（Node 22+ 内置 WebSocket；旧 Node
回退 `--dump-dom`）驱动本机无头 Chrome：

1. 打开 `tests.html`，等待 `window.__TEST_RESULTS__`，断言 **23/23** 通过——含以
   `--js-flags=--expose-gc` 运行的 WeakRef 回收用例；
2. 打开 `index.html`，先断言样例状态（总时长 `10`、快照时长 `[7,5,2,0]`、残留 `0/0`、
   `other/window=1`，且真实走 `synthetic-timestamps` 度量路径），再通过 CDP 真实点击
   “开始两轮帧界演示”并等待 `window.__TWO_ROUNDS_RESULT__`，断言第一轮 10ms、第二轮 13ms、
   两轮残留均为 0、`other/window` 全程 1 条、页面无未捕获异常。

可通过 `CHROME_BIN=/path/to/chrome node scripts/headless-verify.mjs http://127.0.0.1:8123`
指定浏览器；找不到 Chrome 时脚本以退出码 2 提示改用手动浏览器核验。设置 `SHOT_DIR=目录`
可额外保存两个页面的全页 PNG 供视觉复核（默认不写截图）。

### 手动核验清单（约 2 分钟）

1. `bash serve.sh` 后打开 `index.html`：样例大数为 **10 ms**，四个计数为 `4 / 0 / 0 / 1`，判定绿色通过。
2. 打开 DevTools → Console：
   - `performance.getEntriesByName('exposure/window')` → `[]`；
   - `performance.getEntriesByName('other/window')` → 1 条，`duration` 为 24；
   - `performance.getEntriesByType('mark').filter(e=>/^[se]\d+$/.test(e.name))` → `[]`。
3. 回到主页点“开始两轮帧界演示”：日志出现 `[FRAME 1]`、`[帧界]`、`[FRAME 2]`，
   两轮轮次卡均为绿色“汇总并清理完成”，最终绿色结论；再执行第 2 步三条命令仍满足。
4. 打开 `tests.html`：顶部绿色“全部通过：23/23”，可展开查看每组明细；
   Console 执行 `window.__TEST_RESULTS.failed` → `0`。
5. 在交互实验台把文本改成任意区间（例如 `[0,5)\n[4,9)\n[20,20)`），点“计算并核验”：
   总时长应为 9ms（`[0,9)`），时间线残留仍为 0、外业务仍为 1。

## 本次交付前实际执行的核验记录（本机 Node v24.15.0 + Google Chrome）

以下命令均在本工作区实际运行并通过（输出为真实结果，非预期摘抄）：

| 执行命令 | 实际结果 |
| --- | --- |
| `node --test tests/node.test.js` | `tests 23 / pass 23 / fail 0` |
| `node --test tests/shared-runner.test.js` | 2 个用例通过：子进程等价执行 `node --expose-gc --test tests/node.test.js` 与 `node --expose-gc tests/run-suites.mjs`；后者输出 `结果：23/23 通过，0 失败`，D3 标注 `[gc=on]`，WeakRef 台账在强制 GC 后确认为 `undefined` |
| `node --test tests/e2e-browser.test.js` | 自动启动静态服务：`check-http` 15/15 个入口与资源返回 200 且关键标记齐全；CDP 驱动本机 Chrome 打开 `tests.html` → **23/23 通过**（含真实 Chrome + `--expose-gc` 下的 D3 回收用例）；打开 `index.html` 后样例状态为总时长 `10`、度量残留 `0`、标记残留 `0`、`other/window=1`；通过 CDP 真实点击“开始两轮帧界演示”并等待 `window.__TWO_ROUNDS_RESULT__`，得到 `allOk=true`：第一轮 10ms、第二轮 13ms，两轮残留均为 0、`other/window` 全程 1 条；页面无未捕获 JS 异常 |

`scripts/headless-verify.mjs` 走 Chrome DevTools Protocol（Node 22+ 内置 WebSocket）做真实导航、点击与状态读取；
旧 Node 无全局 WebSocket 时自动回退到 `--dump-dom` 静态抓取（两轮交互仍建议手动或用新版 Node）。

## 设计说明：如何满足题面的每一条

- **交集只计一次**：`mergeIntervals` 排序后按半开规则合并（`next.start <= last.end` 合并，
  端点相接连续），所有 UI 数字与测试断言都来自该纯函数；Performance 条目只是采集台账，不参与求和。
- **开/关顺序相反**：`intervalsFromEvents` 不做“开序=关序”的栈假设，而是按标签各自维护
  打开时刻 FIFO 队列，跨标签顺序任意；C1/C2 用同组数据的两种关闭顺序证明并集一致。
- **帧界复用短标签名 + 明细可回收**：两轮由 `requestAnimationFrame` 帧回调分隔；边界标记使用
  每轮重新生成的短名 `s0/e0…`，轮末按名 `clearMarks`；内部台账是 `executeRound` 的局部对象，
  返回的摘要只含可序列化原始值，D3 用 WeakRef + 强制 GC 验证回收。
- **同名后缀、精确清理**：本轮度量通道全名 `exposure/window`，他业务为 `other/window`，
  二者共享 `/window` 后缀但全名不同。清理只调用 `clearMeasures('exposure/window')` 与
  `clearMarks('s0'…)` 等确切名称；代码中不存在无参 `clearMarks()`/`clearMeasures()` 调用，
  D2 审计全部清理调用并断言从未以 `other/window` 为目标。

## 环境与边界

- 仅使用浏览器原生 API 与 Node 内置能力；无 `node_modules`、无第三方依赖、无构建产物。
- 仅访问 `127.0.0.1` 静态服务与本机 Chrome；不联网安装、不访问外部目标、不读取凭据、不上传数据。
- 本任务只做前端功能与性能/正确性验证；仓库不包含任何漏洞利用、过滤绕过或入侵内容。
- 已在 Node v24.15.0 下编写并可运行全部 Node 用例；浏览器端建议使用近三年的 Chrome/Edge/Firefox/Safari
  （`performance.measure` 时间戳选项有特性探测与标记对回退）。
