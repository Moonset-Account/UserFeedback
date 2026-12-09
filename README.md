# 底片巡看预览 —— 飞书原始题面实现与核验

依据 `PROBLEM.md` 中逐字保留的原始题面实现：一个纯前端、零依赖、可通过本地 HTTP
静态服务打开的“底片巡看”预览，并用真实的 Node 测试与浏览器内/无头浏览器核验覆盖
正常与边界条件。全部输入均为仓库内合成数据，只访问 `127.0.0.1`，不联网安装、
不访问外部目标、不读取凭据、不上传。

## 1. 快速开始（浏览器入口）

需要 Node.js ≥ 18（仅用于启动静态服务与测试；页面本身无构建、无第三方依赖）。

```bash
# 在本工作区根目录执行
node scripts/serve.mjs            # 或：bash scripts/serve.sh 8123
```

然后用浏览器打开：

- **应用入口（默认会自动播放题面 24 次巡看）**：
  <http://127.0.0.1:8123/index.html>
- **浏览器核验页（自动跑全部 DOM/Canvas 断言并显示逐条结果）**：
  <http://127.0.0.1:8123/index.html?selftest=1>
- **独立测试运行器（iframe 版，便于无头抓取）**：
  <http://127.0.0.1:8123/tests/browser-tests.html>

也可以用系统自带静态服务器（不需要本仓库脚本）：

```bash
python3 -m http.server 8123
# 打开 http://127.0.0.1:8123/index.html
```

> 不要直接用 `file://` 打开：本项目使用 ES 模块，`file://` 下浏览器会因
> 模块 CORS 限制拒绝加载，必须经 HTTP 静态服务访问。

页面操作：

- **▶ 运行题面 24 次**：播放 canonical 24 条四分之一像素平移，第 12 次后
  底片由 31×17 重建为 36×15（全程第 2 次、也是最后一次底片重建）。
- **▶ 切换 37 次**：运行 37 条扩展记录（中点在第 18 次后），验证泛化与边角。
- **导出倍率 1.25 / 1.5 / 2**：右侧表格实时给出 6 组
  `实际尺寸 × 倍率 → 物理画布宽高` 与校准角逐像素核验；**⬇ 导出当前 PNG**
  下载当前尺寸+倍率的物理画布（本地下载，无网络请求）。
- **舞台显示缩放 1×–8×**：31×17 / 36×15 是题面指定的极小 CSS 尺寸，默认 6×
  仅为可视放大；平移坐标始终是原始 CSS 四分之一像素值，不受显示缩放影响。
- **🔍 运行全部核验**：在页面内重新执行浏览器自测套件。

## 2. 题面要求 → 实现与证据

| 题面要求 | 实现方式 | 核验证据 |
| --- | --- | --- |
| 初始 31×17 CSS px | `PLATE_SIZES.initial`；缓存 canvas CSS 尺寸 31×17 | Node 测试 `physicalDimensions` 矩阵；浏览器自测“初次出现” |
| 只沿水平方向、含四分之一像素平移 | 记录只有累计 `xPx=xQ*0.25`；运动层 `translate3d(xPx,0,0)`；步长图案含 0.25/0.5/0.75 | `tests/core.test.mjs` 钉死 24 条 `xQ` 序列与小数种类；浏览器自测 transform 终点/写入计数 |
| 中途改 36×15 再继续 | 24 条在第 12 条后切换（`changeAfterFor(24)=12`）；37 条在第 18 条后 | Node 测试阶段尺寸断言；页面日志与记录表“当时尺寸”列 |
| 倍率 1.25/1.5/2，物理宽高=实际×倍率最近整数 | `physicalDimensions = Math.round(w*scale)`；6 组值全部钉死（含 46.5→47、25.5→26、22.5→23 的 .5 边界） | Node 矩阵测试 + 浏览器导出矩阵逐组断言 |
| 右下角校准色一直可读、边角完整 | 校准块在屏幕底片与导出物理画布中都按**整数矩形**布局；导出先铺满整张物理画布，校准块逐像素断言为 `#FF00FF`；舞台几何按全部记录 extents 计算，61 条（24+37）校准角位置全部包含在舞台内 | Node `calibrationPhysicalRect`/`rectInsideStage` 测试；浏览器自测“完整边角”“校准色像素”“导出矩阵” |
| 24 次平移曾导致重建重绘 24 次 | 缺陷对照写在测试预算用例：朴素实现 `naiveRebuilds=total` | `tests/core.test.mjs` “重建预算对照” |
| 初次出现 + 一次尺寸改变全程重建重绘 ≤2 | `PlateLibrary` 为每种尺寸只光栅化一次并缓存；平移只写 transform；切换 37 次/重播全部命中缓存 | 浏览器自测：24 场景后 `library.builds == [31×17, 36×15]`、`platePaintCalls===2`；再跑 37 次构建数仍为 2、绘制调用不增加；页面大计数与徽章联动 |
| 换成 37 次仍有正确物理尺寸和完整边角 | 同一套核心规则驱动任意 2–500 次；37 序列含 −0.5px 越原点边界与最大右缘 43.5px 等边界 | Node 37 序列/几何测试；浏览器自测 37 场景与全量边角 |

### 为什么平移不会触发重绘

`src/plate-render.js` 的 `PlateLibrary` 把两张底片（31×17、36×15）的位图
各自构建一次并常驻内存/DOM；`src/preview-app.js` 的 `onMove` 只执行
`motion.style.transform = translate3d(...)`。浏览器把该层交给合成器移动，
不重新光栅化 canvas。尺寸改变只是在两个已缓存表面间切换显示，并把运动层
尺寸改为新尺寸——这就是预算内的第 2 次重建。导出走独立的临时物理画布
（`renderExportCanvas`），其渲染计数单独统计，不计入预览底片重建预算。

## 3. 自动化测试

### 3.1 Node 核心测试（正常 + 边界，零依赖）

```bash
npm test            # 等价于 node --test（自动发现 tests/core.test.mjs）
# 或直接指定：node --test tests/core.test.mjs
```

文件：`tests/core.test.mjs`（`node:test` + `node:assert/strict`），覆盖：

- 最近整数取整与 `.5` 进位边界（38.75/21.25/46.5/25.5/22.5 等）；
- 6 组 尺寸×倍率 物理宽高精确值；非法倍率/尺寸输入；
- 屏幕 CSS 校准矩形与导出物理校准矩形（全整数、≥2px、不越界，6 组钉死坐标）；
- 24 条 canonical 序列完整钉死（累计 Q 值数组）、四分之一网格、
  `.25/.5/.75` 小数齐全、中点尺寸切换、回扫归零；
- 37 条扩展序列（中点 18、末端 −0.5px、最大右缘 43.5px、确定性）；
- 24/37/2/3/500 次下舞台几何对每条记录底片与校准角的包含关系；
- 24/37 舞台几何钉死（24→61×37 锚点 10,10；37→64×37 锚点 10.5,10）；
- `runPatrol` 编排钩子：每次平移一次 move，生命周期钩子恰好
  `start(31×17)` + `resize(36×15)`；
- 重建预算对照（朴素 24/37 次 vs 本架构 2 次）。

### 3.2 浏览器真实核验（DOM + Canvas 像素）

打开 `index.html?selftest=1` 会自动执行 `src/selftest.js`，在真实页面里断言（当前共 11 项）：

1. 同源物理尺寸矩阵（6 组取整值）；
2. 24/37 序列规则：长度、中点（12/18）、四分之一网格与 `.25/.5/.75` 小数种类；
3. 初始 31×17 表面已挂载、计数面板一致；
4. 24 次即时巡看：24 次 move、记录表 24 行；
5. **重建预算：会话内底片构建恰为 2（`31×17 -> 36×15`），绘制调用=2，徽章通过**；
6. 切换 37 次：37 次移动、终点 `translate3d(-0.5px,…)`、**构建数与绘制调用零增长**；
7. 24+37 共 61 条记录的校准角舞台包含关系，舞台尺寸随 37 几何更新；
8. 两个缓存底片校准中心像素采样为 `rgb(255,0,255)`（dpr 容差 Δ≤12，无头 dpr=1 时全等）；
9. 6 组导出画布尺寸精确，校准矩形内**每个像素**严格等于 `#FF00FF`；
10. 导出预览联动为 36×15@1.5 → 54×23 且校准中心颜色正确；
11. 页面无未捕获异常。

结果写入 `window.__SELFTEST_RESULT__`、`<html data-selftest-status="pass|fail">`、
页面报告区与 `#selftest-result-json`。

### 3.3 浏览器端到端核验（CDP 无头执行，零依赖）

```bash
npm run test:browser
# 或：node tests/run-headless.mjs
# 浏览器不在常见路径时：CHROME_BIN=/path/to/browser node tests/run-headless.mjs
# 核心逻辑 + 浏览器核验一条龙：npm run verify（或 bash scripts/verify.sh）
```

`tests/run-headless.mjs` 只用 Node 内置能力（`fetch` + 全局 `WebSocket` +
`child_process`）实现最小 CDP 客户端：

1. 自己启动 `scripts/serve.mjs`（8123–8143 自动选端口）；
2. 查找本机 Chrome/Chromium/Edge（常见 macOS/Linux 路径或 `CHROME_BIN`）；
3. 以 `--headless=new --remote-debugging-port` 启动浏览器并直接打开
   `/index.html?selftest=1`；
4. 经 CDP 轮询 `window.__SELFTEST_RESULT__`，收集 console 与异常，逐条打印
   `PASS/FAIL` 与证据；
5. 保存 `tests/.artifacts/selftest-full.png`（11 项报告全页截图）；
6. 再导航到普通入口 `/index.html`，等待自动播放完 24 次，读取
   `window.FilmPreview.getDiagnostics()` 并保存 `tests/.artifacts/app-overview.png`
   （普通入口总览）。

退出码：`0` 11 项浏览器断言全部通过且无页面异常；`1` 有断言失败；
`2` 未找到浏览器或 CDP/启动失败（此时请按 3.2 手动打开自测页核验）。

此外 `tests/browser-e2e.test.mjs` 把上述运行器包装成一个 `node:test` 用例，
因此直接 `npm test`（裸 `node --test` 会自动发现 `tests/` 下全部
`*.test.mjs`）会同时跑 12 个核心用例与 1 个浏览器端到端用例（其内部即
11 项真实浏览器断言）；本机没有浏览器时该用例诚实 `skip`，不伪造结果。

> 人工测试入口 `tests/browser-tests.html` 是一个 iframe 运行器：它在同源
> iframe 中加载 `index.html?selftest=1` 并把结果镜像到父页面，适合在有界面的
> 浏览器里打开查看；自动化核验直接驱动自测页本身，不依赖该包装页。

## 4. 手动核验清单（约 3 分钟）

1. `node scripts/serve.mjs` 后打开 <http://127.0.0.1:8123/index.html>。
2. 观察自动播放的 24 次平移：底片始终只在水平方向以 0.25px 级移动；
   第 12 次后画面尺寸变为 36×15；右下角洋红色校准块始终可见。
3. 看右上“重建 / 重绘计数”：大数字始终为 **2**，徽章显示“预算通过（≤2，实际 2）”；
   “平移记录数”到 24，“transform 写入次数”=24。
4. 点击“▶ 切换 37 次”：平移计数到 37，大计数仍为 **2**；记录表最后一条 x=−0.50px，
   所有行校准角列均为“完整 ✓”。
5. 依次点 1.25× / 1.5× / 2×：导出表 6 行物理尺寸与校准矩形坐标和本文第 2 节一致，
   像素核验列全部“✓ N 像素全等”；导出预览随当前尺寸变化。
6. 点“⬇ 导出当前 PNG”得到本地 PNG；可用任意看图工具确认右下角洋红块完整。
7. 打开 <http://127.0.0.1:8123/index.html?selftest=1>，确认报告顶部
   “浏览器核验：11/11 通过（全部通过）”（条目数以 `src/selftest.js` 为准，以全绿为准）。

## 5. 文件地图

```
index.html                 浏览器入口（控制台 + 舞台 + 诊断 + 记录表 + 自测报告）
css/style.css              全部样式（无框架、无字体/图片外链）
src/plate-core.js          纯逻辑：尺寸/取整/校准布局/序列/舞台几何/巡看编排（Node 与浏览器共用）
src/plate-render.js        Canvas 绘制、PlateLibrary 缓存表面、导出物理画布、像素核验
src/selftest.js            浏览器真实断言套件（?selftest=1 或按钮触发）
src/preview-app.js        UI 控制器、控件绑定、window.FilmPreview API
tests/core.test.mjs        Node 正常 + 边界测试（node --test，12 个用例）
tests/browser-e2e.test.mjs  node:test 包装的无头浏览器端到端用例（无浏览器时 skip）
tests/browser-tests.html   人工浏览器测试运行器（iframe 镜像结果）
tests/browser-tests.js     运行器轮询/渲染脚本
tests/run-headless.mjs     零依赖 CDP 无头执行器：跑 11 项浏览器断言 + 截图/诊断
tests/.artifacts/         核验产物：selftest-full.png、app-overview.png（运行时生成）
scripts/serve.mjs          零依赖 127.0.0.1 静态服务器（也被无头运行器复用）
scripts/serve.sh           静态服务 shell 包装
scripts/verify.sh          一键跑 Node 核心测试 + CDP 浏览器核验
PROBLEM.md                 飞书原始题面逐字存档
README.md                  本文件
package.json               脚本入口（无 dependencies/devDependencies）
.gitignore                 忽略 node_modules 与临时 Chrome profile
```

## 6. 设计边界与合规说明

- 全部视觉内容（底片画面、齿孔、校准色）由 Canvas 确定性合成，无图片/字体/网络资源。
- 服务器只绑定 `127.0.0.1`，并做目录穿越防护；页面不发起任何外部请求，
  PNG 导出使用本地 `toBlob` + 下载。
- 测试只验证前端功能与性能计数/像素正确性；不包含任何漏洞利用、过滤绕过、
  入侵或规避内容。
- 计数口径：`buildCount` 统计**预览底片缓存表面的真实构建/矢量绘制次数**
  （页面会话内每种尺寸一次，24 与 37 场景合计恒为 2）；导出画布渲染次数
  单独计数（`paintStats.exportPaintCalls`），不计入题面预算；每次平移的
  `transform` 写入单独计数（24 或 37），可在面板与 `window.FilmPreview.getDiagnostics()` 中核对。
