# 两种栏宽 × 两版裁图：旧响应乱序到达的前端核验台

本题的本地可运行实现。长文在**窄栏（80 CSS px 裁图）**与**宽栏（120 CSS px 的另一套裁图，画幅比例不同）**之间切换；首屏已内嵌两版完整尺寸清单；当旧栏宽的图像响应最后到达时，**旧响应不得替换新裁版**，当前栏宽对应的图、固有尺寸与正文位置必须正确；每次栏宽正常重排结束后、本轮图片齐全前，**正文首字的额外位移 ≤ 1 CSS px**，对 24–37 张交错横竖裁图的文章同样成立。

全部输入均为合成内容，所有请求只走 `localhost`；不联网安装、不访问外部目标、不读取凭据、不上传。仅做前端功能与性能验证。

---

## 1. 最快入口（本地静态服务 + 浏览器）

需要 Python 3（macOS 自带 `python3`）。在本目录执行：

```bash
python3 -m http.server 8123 --bind 127.0.0.1 --directory web
```

浏览器打开：

```
http://127.0.0.1:8123/index.html
```

也可以用仓库自带的增强静态服务器（额外带 `no-store` 头与显式 MIME）：

```bash
python3 tools/serve.py 8123        # 等价于 --root web，默认 127.0.0.1:8123
```

> 不要用 `file://` 直接打开：页面使用 ES 模块与 `fetch` 加载本地裁图，必须经 HTTP 静态服务访问。

页面顶部可：

- 切换 **窄栏 · 80px** / **宽栏 · 120px** 分段按钮；
- 选择篇数 **24 / 30 / 37**（对应题面区间边界与典型值，也支持 `?count=1..40`）；
- 运行场景脚本：**正常加载**、**旧响应晚到（窄→宽）**、**旧响应晚到（宽→窄）**、**快速连续切换**；
- 勾选 **复现旧响应覆盖缺陷** 观看未修复行为的负对照。

页面下方的**实时核验面板**展示首字最大额外位移、当前变体/固有尺寸/渲染盒逐图表格、旧响应拦截数与事件日志；同一数据面挂在 `window.__REPORT__`，自动化测试直接断言它，并用独立注入的采样器交叉计算位移。

### 常用 URL 参数（可直接粘贴复现）

| URL | 场景 |
| --- | --- |
| `index.html?count=30&scenario=normal&mode=narrow` | 默认正常窄栏加载 |
| `index.html?count=24&scenario=stale-last&mode=narrow` | 边界 24 图，旧窄版慢响应最后到，自动切宽 |
| `index.html?count=37&scenario=stale-last&mode=narrow` | 边界 37 图，窄→宽竞态 |
| `index.html?count=30&scenario=stale-last&mode=wide` | 反向：旧宽版最后到，自动切窄 |
| `index.html?count=37&scenario=rapid` | 750ms 内四次切换（4 个世代）压力 |
| `index.html?count=30&scenario=stale-last&impl=buggy` | 缺陷负对照：应看到首字位移 >1px、图被旧版换回 |

---

## 2. 自动化真实浏览器测试（推荐运行）

零第三方依赖：测试运行器只用 Node ≥ 20 内置能力（`fetch` / `WebSocket`）与本机 Chrome，通过 CDP 驱动真实的无头 Chrome，并自行启动上面那条 `python3 -m http.server` 静态服务。

```bash
npm test            # 等价于 node tests/run-tests.mjs
```

或：

```bash
node tests/run-tests.mjs
```

要求：

- Node.js ≥ 22（开发环境为 Node 24；运行器使用内置全局 `WebSocket`/`fetch`）；
- 本机有 Google Chrome / Chromium。自动探测 macOS 标准路径与 PATH 中的 `google-chrome`/`chromium`；
  也可用环境变量指定：`CHROME_BIN=/path/to/chrome node tests/run-tests.mjs`；
- `python3` 在 PATH 中（用于启动静态服务）。

测试结束后写出：

- `tests/results/report.json`：每个用例的通过/失败、耗时、断言详情、浏览器版本、页面异常、截图清单；
- `tests/results/screenshots/*.png`：关键场景证据（正常窄栏、手动双向切换、24/30/37 竞态、37 图中部与整页、反向竞态、快速切换、缺陷负对照）。

退出码：全部通过 `0`；有用例失败 `1`；找不到 Chrome 输出环境提示并以 `2` 退出。

### 测试矩阵（T0–T9，均为真实浏览器断言，非 mock 结论）

| 用例 | 正常/边界 | 断言要点 |
| --- | --- | --- |
| T0 | 正常 | 静态服务入口、manifest、全部 JS/CSS 与代表性槽位 SVG 均 200；JS MIME 含 javascript；SVG 固有宽高为 80×54 与 120×80；页面含两个栏宽控件与面板挂载点（其余 12 个槽位文件在 T2/T5/T6/T7 中被真实 fetch+解码覆盖） |
| T1 | 边界 24 | 清单契约：40 组尺寸；窄版宽恒 80、宽版宽恒 120；两版比例两两不同；前 24 与前 37 组均含横/竖；DOM 图位数=24；首图 `width/height` 属性与 CSS 盒为 80×54；首字为“长”；正文 ≥40 段 |
| T2 | 正常 24 | 窄栏加载完成：24 图 `appliedVariant=narrow`、`naturalWidth/Height` 与清单一致、`getBoundingClientRect` 盒与清单差 ≤0.6px；跟踪器与**独立 CDP 采样器**算出的首字位移均 ≤1px |
| T3 | 交互正常 | 点击宽栏：同步换清单盒→新轮完成；24 图全部为 120 宽宽版且尺寸正确；新周期 Δ≤1px（两条测量路径）；基线相对旧周期确实移动 >5px（证明重排真实发生、指标非空转）；分段按钮高亮 |
| T4 | 交互正常 | 再切回窄栏：反向同样全部正确、Δ≤1px |
| T5 | **边界 24 / 典型 30 / 边界 37** | 旧响应晚到窄→宽：最终栏宽与全部图片=宽版；固有尺寸/盒正确；**恰好拦截 N 个旧窄响应**；事件时间戳证明最后一个 `stale-reject` 晚于最后一个宽版 `apply`（场景确实乱序）；两个周期报告值与独立采样值均 ≤1px；37 图保存顶部/滚动中部/整页截图 |
| T6 | 反向竞态 30 | 宽→窄：拦截 30 个旧宽响应；最终全部 80 窄版；乱序顺序成立；Δ≤1px |
| T7 | **边界 37 + 压力** | `rapid` 四次切换、4 个世代：最终为宽栏；4 个周期逐一 ≤1px（报告+独立采样）；存在被拦截的过期响应；最终 DOM 与最终轮完全一致；零异常 |
| T8 | 负对照（验证测试有判别力） | `impl=buggy` 同一竞态：首字最大位移 **>1px**（实测约 40px 量级）、`verdict.pass=false`、30 张图最终被旧窄版覆盖、`staleAppliedBuggy=30`、周期检查标红。若此用例不失败，说明阈值/度量失效 |
| T9 | 健壮性 | 全程无 `Runtime.exceptionThrown`、无 `console.error`（favicon 已用内联 data URI，不产生请求） |

测试中的“延迟”是页面内确定性网络夹具（`web/js/net.js` 的 `delayFor`，种子固定）：真实 `fetch` 本机 SVG 后，按轮次档案放行响应，从而稳定复现“旧响应最后到”的顺序；没有任何外部网络行为。

---

## 3. 实现如何满足题面

### 3.1 首屏尺寸清单先行

- `web/assets/manifest.js` 是 `<head>` 中的同步经典脚本，定义 `window.__CROP_MANIFEST__`：每个图位的 `narrow {src,w,h}` 与 `wide {src,w,h}`。
- 窄版固定宽 **80**：横图 80×54（≈1.481:1）、竖图 80×108（≈0.741:1）。
- 宽版固定宽 **120**：横图 120×80（1.5:1）、竖图 120×150（0.8:1）——两版比例不同，且是不同构图的裁切文件。
- 构建 DOM 与每次切换时，`applyManifestSpec()` 在**同一个同步任务**里同时写 `img` 的 `width/height` 属性与 `style.width/height`，占位盒在任何资源状态下都等于清单，图片到达只改 `src`，不改尺寸。

### 3.2 世代令牌（旧响应不能换掉新裁版）

`web/js/crop-controller.js`：

- 每次 `startInitial` / `switchTo` 递增 `epoch`，新轮每个任务携带该世代；
- 管线为 `fetch(blob) → decode(Image)`，在**响应交付后、解码后、写入 DOM 前**三处校验 `epoch === currentEpoch`；
- 过期响应只产生 `stale-reject` 事件与计数，不创建/不使用 ObjectURL（解码后过期则 `revokeObjectURL`），绝不触碰 `img.src` 与尺寸；
- 对照路径 `impl=buggy` 故意去掉校验并用响应固有尺寸覆盖盒子，用于 T8 负对照与人工演示。

### 3.3 首字位移 ≤1px 的度量

`web/js/metrics.js`：

- 锚点是首段行内裁图之后的第一个字 `<span id="body-first-char">长</span>`，用 `Range.getBoundingClientRect()` 取字形矩形；第一张裁图是行内图，其宽度变化会真实移动首字（缺陷路径下约 40px），保证指标有传导路径；
- 切换时先应用新清单尺寸并强制布局，再记录该周期基线——栏宽本身的正常重排被定义为新基线，不计入额外位移；
- `requestAnimationFrame` 逐帧 + 每次 apply/reject 后同步采样，统计相对基线的 `max(|Δx|,|Δy|)`；
- 全局在途任务（含旧响应尾巴）全部 settle 后才结束跟踪，因此测量窗口比题面要求的“本轮齐全”更保守；
- CDP 套件另外注入独立采样器（16ms interval + rAF），按周期时间窗重算最大偏差，不依赖页面自报。

### 3.4 24–37 张交错横竖图

- `web/js/article-data.js` 提供 46 段原创合成正文；`app.js` 用确定性均匀分布把第 1..N-1 张块级图插入段落之间，保证图与图之间总有文字；
- 横竖序列由 8 步模式循环（横/竖交错、无三连同向），前 37 图含两种朝向；篇数 `?count=` 可在 1..40 间切换，测试固定覆盖 24/30/37。

---

## 4. 目录结构

```
workspace/
├── README.md                     # 本文件（运行与核验说明）
├── package.json                  # npm test / serve / gen-assets 脚本（零依赖）
├── tools/
│   ├── generate_assets.py        # 可选：生成 40 组逐图独特 SVG + 完整 manifest
│   └── serve.py                   # 可选：带 no-store/MIME 的本地静态服务器
├── web/                          # 浏览器入口（静态根目录）
│   ├── index.html
│   ├── css/styles.css
│   ├── assets/
│   │   ├── manifest.js           # 首屏尺寸清单（同步脚本，运行时契约）
│   │   ├── manifest.json         # 槽位清单的 JSON 描述
│   │   └── crops/{narrow,wide}/slot-0..7.svg   # 16 个合成裁图（8 槽 × 两版）
│   └── js/
│       ├── article-data.js      # 46 段合成正文与文案
│       ├── net.js                # localhost fetch + 确定性延迟/解码
│       ├── metrics.js            # 首字 Range 跟踪器 + CLS 观察
│       ├── crop-controller.js    # 世代校验加载器 + buggy 负对照路径
│       ├── diagnostics.js       # 实时核验面板
│       └── app.js                # DOM 构建、场景时间线、控件接线
└── tests/
    ├── cdp.mjs                   # 零依赖 CDP 客户端 / Chrome 与静态服务启动器
    ├── run-tests.mjs             # T0–T9 真实浏览器测试套件
    └── results/                   # 运行后生成 report.json 与 screenshots/
```

### 可选：重新生成逐图独特素材

随仓库附带的 16 个槽位 SVG 已足以运行全部功能与测试（多个图位复用同一组槽位文件，但每个图位有独立加载任务、延迟档案与 DOM 记录，竞态逻辑被完整覆盖）。若希望每张图都有独立画面，可运行：

```bash
python3 tools/generate_assets.py
```

它会生成 `web/assets/crops/{narrow,wide}/fig-00..39.svg`（共 80 个）并把 `web/assets/manifest.js` / `manifest.json` 替换为同一清单结构（来源指向 `fig-XX.svg`）；应用与测试只消费清单契约，无需改动。再次使用槽位素材时，用本仓库中的 `manifest.js` 版本恢复即可（或重新解压快照）。

---

## 5. 人工核验清单（3 分钟）

1. `python3 -m http.server 8123 --directory web`，打开 `http://127.0.0.1:8123/index.html`。
2. 默认窄栏：面板卡片“正文首字最大额外位移”为 **0.00 px**，状态最终为“本轮核验通过”；逐图表格 30 行全部 `applied=narrow`、固有尺寸 `80×54` 或 `80×108`、渲染盒一致。
3. 点 **旧响应晚到（窄→宽）**：观察事件日志中先出现宽版 `apply`，随后出现绿色 `stale-reject`（共 30 条）；顶部徽章始终绿色；最终表格全部为宽版 `120×80/150`。
4. 点 **旧响应晚到（宽→窄）** 重复反向场景。
5. 点 **快速连续切换**：4 个周期全部“合格”。
6. 勾选 **复现旧响应覆盖缺陷**，再点一次 **旧响应晚到（窄→宽）**：徽章变红（位移数十 px）、判定未通过、表格中实际写入停在“窄”——这正是被修复的现象；取消勾选重放即恢复。
7. 运行 `npm test`，确认 `tests/results/report.json` 中 `ok: true`、T0–T9 全绿，并查看截图。

---

## 6. 设计约束与安全边界

- 仅使用合成 SVG/文案与 localhost；测试服务器只绑定 `127.0.0.1`。
- 不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避技术；`impl=buggy` 仅是对本次修复的前端竞态缺陷的忠实复现，用于证明度量与断言有效。
- 测试不访问外网、不安装依赖、不读取任何凭据或用户数据；Chrome 使用临时 `--user-data-dir`，结束后删除。
- 若在受限环境中无法启动 Chrome，可直接用第 1 节的静态服务 + 第 5 节人工清单核验；面板与 `window.__REPORT__` 提供等价的可观察证据。
