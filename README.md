# 异步图片帧阅读器 · 竞态守卫与位图内存治理

本仓库在一个独立空工作区中实现题面要求的前端实验台：异步图片帧可能晚于用户的
后一次定位才解码完成，需要保证

1. 读者连续跨过 32 个帧号时，**最后画布颜色始终属于最后一次定位**；
2. 过程中仍被持有且尚未释放的**已完成位图最多两张**；
3. 切换到 45 帧并**颠倒完成顺序**（44→0）后，迟到的帧既不能改变最终画面，
   也不能滞留在解码内存中。

全部输入均为页面内 Canvas 合成的 PNG（同源 Blob），只访问 `127.0.0.1` /
`localhost`；零运行时依赖、不联网安装、不访问外部目标、不读取凭据。

---

## 1. 原始题面（逐字保留）

> 异步图片帧可晚于用户的后一次定位才解码完成。最后画面的颜色正确，32个已完成的位图却全部仍在内存中。读者连续跨过32个帧号，最后画布颜色须始终属于最后一次定位；过程中仍被持有且尚未释放的已完成位图最多两张。切换到45帧并颠倒完成顺序后，迟到的帧仍不能改变最终画面或滞留在解码内存中。

题面描述的缺陷基线在本项目中被显式复现：`src/lab/naive-reader.js`
（无代次守卫 + `Map` 全量缓存不 `close()`），对照面板与测试 C11/C12、B05
会证明它在 32 帧 FIFO 下“颜色正确但 32 张全滞留”，在 45 帧逆序下
“最终画面被帧 1 覆盖且 45 张全滞留”。

## 2. 快速开始（本地静态服务）

需要本机有 Python 3（仅用于静态服务与无头核验脚本）和任意现代浏览器
（Chrome / Edge / Firefox / Safari）。

```bash
# 方式一：项目脚本（默认端口 8123）
bash scripts/serve.sh

# 方式二：直接用 Python 静态服务
python3 -m http.server 8123 --bind 127.0.0.1
```

然后浏览器打开：

- **阅读器入口（主交付物）**：<http://127.0.0.1:8123/index.html>
- **浏览器自动化测试页**：<http://127.0.0.1:8123/tests/browser-tests.html>

> 必须经 HTTP 静态服务访问：页面使用原生 ES Modules，直接 `file://` 打开会被
> 浏览器的模块 CORS 策略拦截。

页面上可以：

- 用「首帧 / 上一帧 / 滑块 / 下一帧 / 末帧 / 自动翻阅」或键盘 `←/→/Home/End`
  正常浏览 32 / 45 / 12 帧集合；
- 点击 **场景 A · 连续跨过 32 帧**：突发连续定位 01→32，每帧以确定性种子
  延迟（55–230ms）后完成真实解码，观察右侧账本与最终核验报告；
- 点击 **场景 B · 45 帧 · 颠倒完成顺序**：突发定位 01→45 后，调度器按
  `45 → 44 → … → 01` 的顺序逐个完成真实解码；
- 点击 **运行基线对照**：在两个小画布上复现朴素实现的内存泄漏与逆序错帧。

## 3. 测试与核验

### 3.1 Node 确定性测试（零依赖，Node ≥ 16）

```bash
node tests/node-tests.mjs
# 或 npm run test:node
```

运行与浏览器测试页**完全相同**的核心套件 `tests/core-suite.js`（12 个用例），
使用 `ManualDecoder` + 位图替身，完成顺序由测试精确控制，不依赖时钟：

| 用例 | 覆盖的正常 / 边界 / 竞态条件 |
| --- | --- |
| C01 | 正常顺序步进、旧位图 `close()`、稳态持有 1、切换峰值恰为 2 |
| C02 | **题面场景 A**：32 帧同突发跨越，完成顺序 31→0 逆序迟到 |
| C03 | **题面场景 B**：45 帧完成顺序 44→0，迟到帧零绘制 |
| C04 | 每张旧位图 `close()` 恰好调用一次 |
| C05 | 边界：单帧集合；重复定位当前帧走快路径、不重复解码 |
| C06 | 边界：`-3 / 2.9 / 99 / NaN` 帧号钳制 |
| C07 | 预取提升、跨帧导航淘汰预取，全程持有 ≤ 2 |
| C08 | 快速 1→2→回 0 切换，在途旧解码全部过期关闭 |
| C09 | `dispose()` 释放当前/预取，dispose 后迟到的在途位图仍关闭 |
| C10 | 解码失败被捕获，后续定位仍可用（错误边界） |
| C11 | 基线判别：朴素实现 32-FIFO 颜色正确但滞留 32、close 0 |
| C12 | 基线判别：朴素实现 45-逆序画布被帧 0 占据且滞留 45 |

预期结尾：`核心测试：12/12 通过，0 失败`，进程退出码 0。

### 3.2 浏览器真实栈测试

启动静态服务后直接打开 <http://127.0.0.1:8123/tests/browser-tests.html>，
页面自动运行 17 个用例（C01–C12 同构套件 + B01–B05 真实集成），
逐条渲染 PASS/FAIL，标题变为 `TESTS_PASS (17/17)`，并暴露：

```js
window.__LAB_TEST_RESULTS__
// { status: 'pass'|'fail', total, pass, fail, results: [...] }
document.body.dataset.testStatus === 'pass'
```

B 组用例使用真实的 `canvas.toBlob('image/png')` → `createImageBitmap(blob)`
→ `drawImage` → `getImageData` 像素比对，并用包装 `createImageBitmap` /
`ImageBitmap.close` 的原生探针与 `BitmapRegistry` 账本交叉验证：

- **B02 场景 A（32 帧，定时延迟）**：最终当前帧 31；四角像素等于第 32 帧
  主色；`created=32 / closed=31 / staleClosed=31 / live=1 / peak≤2`；
  原生探针 `created=32 / closed=31 / live=1`；`commits=1`。
- **B03 场景 B（45 帧逆序）**：实际完成顺序断言为 `[44,43,…,0]`（防止测试
  空转）；最终当前帧 44、像素等于第 45 帧颜色；
  `created=45 / closed=44 / staleClosed=44 / live=1 / peak=2`；
  原生探针一致；`commits=1`、`drawCalls=1`。
- **B04 正常交互**：12 帧逐帧定位 + 队列排空，每步四角颜色正确，
  走预取提升；`created=12 / closed=11 / live=1 / peak=2`。
- **B05 基线对照（真实位图）**：朴素 32-FIFO `navigationWins=true` 但
  `liveHeld=32 / closed=0 / pass=false`；朴素 45-逆序
  `currentIndex=0、navigationWins=false、liveHeld=45`。
- **B01**：32 帧合成颜色两两不同、PNG blob 非空、可真实解码为 240×160
  `ImageBitmap`。

### 3.3 一键无头核验（本机 Chrome，无需安装依赖）

```bash
bash scripts/verify.sh
# 或只跑浏览器组：
bash scripts/run-browser-tests.sh
```

`scripts/verify.sh` 依次执行：

1. `node tests/node-tests.mjs`（12 项确定性测试）；
2. 启动 `python3 -m http.server 8123`（仅绑定 127.0.0.1）；
3. 用 `scripts/headless_check.py`（纯 Python 标准库实现的最小 CDP 客户端）
   驱动本机 Chrome 无头模式，分别核验：
   - `tests/browser-tests.html` 的 `window.__LAB_TEST_RESULTS__`；
   - `index.html?selftest=a32` 的 `window.__APP_SELFTEST__`（入口端到端场景 A）；
   - `index.html?selftest=b45` 的 `window.__APP_SELFTEST__`（入口端到端场景 B）。

脚本自动在常见路径查找 Chrome / Chromium / Edge，也可用
`CHROME_BIN=/path/to/Chrome bash scripts/run-browser-tests.sh` 指定；
在受限容器中可加 `CHROME_NO_SANDBOX=1`。三个检查全部通过时退出码为 0，
任一失败打印 JSON 结果与 Chrome 日志尾部。

## 4. 实现要点（为什么能同时满足颜色正确与 ≤2 张持有）

### 4.1 单调导航代次（latest-navigation wins）

`FrameReader.goto(i)` 每次都递增 `navSeq` 并捕获本次调用的 `seq`。解码完成
回调只有在以下条件全部成立时才提交上画布：

```js
seq === this.navSeq && this.targetIndex === index && entry.index === index
```

否则立即 `registry.close(entry, 'stale-late-completion')` 释放位图，
并计入 `staleDiscarded`。因此无论完成顺序是自然延迟、逆序还是任意乱序，
画布只会被“最后一次定位且其解码结果确实匹配”的帧绘制一次。

### 4.2 两张位图的持有上限（current + 至多一张 prefetch）

`BitmapRegistry` 是所有已完成位图的唯一生命周期账本：解码器每产出一张
`ImageBitmap` 立即 `track()`（`liveCount++`、更新 `peakLive`），阅读器只持有：

- `current`：画布当前显示的帧（1 张）；
- `prefetch`：相邻下一帧（至多 1 张）。

关键时序保证峰值不超过 2：

- 发起与目标不同的新解码**之前**，先同步淘汰旧 prefetch；
- 新位图完成入账时，账本上最多是“旧 current + 新位图”= 2；
- 先 `drawImage` 新帧，再 `close()` 旧 current；
- 过期完成的位图在同一个微任务反应链中立即 `close()`，不进入任何缓存；
- `dispose()` 释放 current/prefetch 并递增代次，使在途解码回来后也走关闭分支。

账本同时统计 `created / closed / staleClosed / evictedClosed /
disposedClosed / liveCount / peakLive`，UI 与测试都直接读取这些真实观测值；
浏览器集成测试还额外包装原生 `createImageBitmap` 与 `ImageBitmap.close`
做独立交叉计数。

### 4.3 可编排的异步解码（合成输入）

- `src/frames/color.js`：HSL 等距色环生成每帧唯一主色与像素比对；
- `src/frames/synthetic-frames.js`：Canvas 绘制纯色 + 帧号 + 色值，
  `toBlob('image/png')` 生成同源 Blob，`createImageBitmap` 做真实解码；
- `src/decoders/scheduled-decoder.js`：
  - `timed` 策略用确定性种子（mulberry32）生成每帧延迟，复现自然的
    “晚到”时序，且结果可重复；
  - `manual-queue` 策略把解码任务排队，由 `drainQueue('fifo' | 'reverse' | number[])`
    按指定顺序逐个执行**真实**解码——队列中等待的任务不持有任何已完成位图，
    所以“颠倒完成顺序”不是模拟计数，而是真实的位图解码完成顺序。

### 4.4 目录结构

```
index.html                     浏览器入口（阅读器 + 实时账本 + 场景 + 基线对照 + 题面）
styles.css                     入口样式（响应式）
package.json                   type: module；test:node / serve / verify 脚本
src/
  core/
    test-harness.js            零依赖同构测试注册表与断言
    bitmap-registry.js         位图生命周期账本（track/close/峰值/事件）
    frame-reader.js            正确实现：代次守卫 + current/prefetch 上限 2
    manual-decoder.js          确定性测试解码器（任意完成顺序）
  frames/
    color.js                   合成颜色与像素容差比对
    synthetic-frames.js       Canvas 合成 PNG 帧 + ImageBitmap 探针
  decoders/
    scheduled-decoder.js       timed / manual-queue 真实解码调度
  lab/
    naive-reader.js           题面缺陷基线（无守卫 + 全量滞留），仅对照用
    scenarios.js               实验台装配、32/45 场景运行器、报告与像素采样
  ui/app.js                    DOM 绑定、控件、场景按钮、自检钩子
tests/
  fakes.js                     FakeBitmap（close 间谍）/ FakeCtx
  core-suite.js                C01–C12 共享核心套件（Node + 浏览器同跑）
  node-tests.mjs               Node 入口
  browser-tests.html           浏览器测试页
  browser-tests.js             浏览器测试运行器与结果渲染
  integration-suite.js         B01–B05 真实 ImageBitmap/Canvas 集成测试
scripts/
  serve.sh                     本地静态服务
  run-browser-tests.sh         起服务 + 三次无头 Chrome 核验
  headless_check.py           纯标准库 CDP 驱动（轮询机器可读结果）
  verify.sh                    Node 测试 + 浏览器核验一键入口
```

## 5. 人工核验清单

1. `bash scripts/serve.sh` 后打开 `index.html`，右侧账本初始
   `持有 0 → 1`，峰值不超过 2，状态点变绿“已呈现帧 01”；
2. 连续点击「下一帧」或拖动滑块快速跨过若干帧：画布颜色始终与当前帧色板一致，
   `迟到过期丢弃` 计数随旧解码完成增长，`持有` 始终 ≤ 2；
3. 点击「场景 A · 连续跨过 32 帧」：报告显示 **PASS**，五项目判据全 ✓，
   数字为 `32 / 31 / 1 / 2`（创建/释放/结束持有/峰值口径见报告），
   完成顺序芯片中绿色高亮落在帧 32；
4. 点击「场景 B · 45 帧 · 颠倒完成顺序」：完成顺序行显示
   `45 → 44 → … → 01` 并标注“已验证为颠倒顺序”，报告 **PASS**，
   `创建 45 / close 44 / 迟到丢弃 44 / 持有 1 / 峰值 2`；
5. 点击「运行基线对照」：两个小画布分别停在帧 32 的正确颜色（但红色标注
   持有 32 张）与帧 01 的错误颜色（应为帧 45，持有 45 张）；
6. 打开 `tests/browser-tests.html`，应看到 `17/17` 全部 PASS；
7. 运行 `bash scripts/verify.sh`，Node 与无头 Chrome 三组检查全部退出码 0。

## 6. 范围与安全说明

- 仅做前端功能与性能（内存持有量）验证；不包含、也不测试任何漏洞利用、
  过滤绕过、入侵或规避行为。
- 不联网安装依赖：测试框架与 CDP 驱动均为仓库内零依赖代码；
  浏览器只加载本机同源资源与 `data`/`blob` 合成帧。
- 所有“位图”均来自本地 Canvas 生成的合成图像，不含任何真实用户素材或凭据。
