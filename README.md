# 3×2 六色版辊 · 相位平铺与整行 RGBA 核验台

纯前端静态实现，对应飞书原始题面：

> 页面重复铺一块3×2的六色版辊，原点可平移到负坐标。需从画布取得整行的最终RGBA，保持跨接缝的相位，读者改变原点后仍能复核每一像素。输出区宽可达111像素，每次换原点后向输出画布提交的绘制操作最多一次，生成原始六色素材不计。

随附公开样例（页面打开即默认复现）：

- 输入：3×2 图案两行红度依次为 `[10,40,70]` 与 `[100,130,160]`，原点平移 `(-2,1)`。
- 期望：输出首行前三像素红度 `[160,100,130]`，继续沿该相位重复。

## 相位规则

输出像素 `(x, y)` 采样 3×2 素材的格坐标（`mod` 为**欧几里得取模**，余数恒非负，因此负原点也连续）：

```
col = ((x - ox) mod 3)
row = ((y - oy) mod 2)
RGBA(x,y) = 素材[row*3 + col]
```

样例 `(ox,oy)=(-2,1)`、输出首行 `y=0`：

- `row = (0-1) mod 2 = 1` → 素材第二行 `[100,130,160]`
- `x=0`: `col=(0+2) mod 3 = 2` → `160`
- `x=1`: `col=(1+2) mod 3 = 0` → `100`（跨过一条接缝回到第 0 列）
- `x=2`: `col=(2+2) mod 3 = 1` → `130`

与期望 `[160,100,130]` 完全一致。题面只给定红度，因此六个合成素材格的 RGBA 模型为 `(红度, 0, 0, 255)`；页面中可编辑六个红度（0–255）做额外合成验证。

## 目录结构

```
workspace/
├── index.html            # 浏览器入口（题面原样呈现 + 控制台 + 画布舞台 + 复核区）
├── styles.css            # 样式（响应式、像素化放大、接缝/网格叠加层）
├── tile-core.js          # 无依赖相位核心（浏览器全局 TileCore / Node require 通用）
├── app.js                # 页面逻辑：单次 putImageData 提交、getImageData 读回、探针与 UI
├── package.json          # 仅脚本定义，无任何依赖
├── README.md             # 本文件
└── tests/
    ├── core.test.js        # Node 内置测试运行器：样例/负坐标/边界/不变量/性能（15 条）
    ├── http.test.cjs       # 对本地静态服务器的真实 HTTP 核验（200/MIME/404/穿越拦截）
    ├── verify.html         # 浏览器真实画布断言页（iframe 驱动 index.html，21 条）
    ├── verify.js           # verify.html 的断言套件（含独立绘制计数）
    ├── serve.mjs           # 零依赖本地静态服务器（仅 127.0.0.1）
    ├── browser-check.mjs   # 可选 Node Playwright 端到端（无 Node 版 Playwright 时自动跳过）
    ├── browser.test.mjs    # 把 browser-check.mjs 纳入 node:test（缺环境则 skip）
    ├── browser_check.py    # Python Playwright 真实 Chromium 核验（复用本机已装环境）
    ├── browser-py.test.cjs # 经 node:test 调用 browser_check.py 的包装
    ├── browser-check-result-py.json  # 最近一次 Python 浏览器核验的结构化结果
    └── artifacts/          # 最近一次真实浏览器截图（整页、放大舞台、测试页）
```

## 一、启动本地 HTTP 静态服务并打开入口

任选一种（均只监听本机、不联网）：

```bash
# 方式 A：Node 内置 http 静态服务器（Node >= 18，无需安装依赖）
npm run serve            # 等价于 node tests/serve.mjs，默认端口 8000
# 自定义端口：PORT=8123 node tests/serve.mjs
```

```bash
# 方式 B：Python 3（macOS 自带）
python3 -m http.server 8000 --bind 127.0.0.1
```

然后用浏览器打开：

- **应用入口：** <http://127.0.0.1:8000/index.html>（或 <http://localhost:8000/>）
- **浏览器自动测试页：** <http://127.0.0.1:8000/tests/verify.html>

> 直接双击 `index.html`（file://）主功能也可运行（脚本均为经典本地脚本，无模块/网络请求）；但 `tests/verify.html` 用同源 iframe 驱动入口，建议通过上述 HTTP 服务访问。

## 二、运行测试与核验

### 1. Node 测试（零依赖）

```bash
npm test                 # node --test：发现并运行 tests/ 下全部 *.test.*
npm run test:core        # 仅纯逻辑测试（15 条）
npm run test:http        # 仅本地 HTTP 静态服务测试（7 条）
npm run test:browser:py  # 经 node:test 调用 Python Playwright 真实浏览器核验
```

其中 `core.test.js` 覆盖（全部为合成输入）：

- 公开样例 `(-2,1)` → 首三红度 `[160,100,130]` 与 W=12 的完整相位重复；
- `(0,0)`、`(-3,0)`、`(0,-2)` 等正常/整周期负平移；
- 任意负原点组合下坐标恒落在 3×2 范围内；
- 周期不变量：原点加 `(3,2)` 整周期后整帧字节相同（跨接缝相位）；
- 接缝边界位置计算（样例纵向接缝 `x ∈ [1,4,7,…]`）；
- **边界条件**：W=1、W=111（含第 110 像素的精确值）、W=112/0/负数/非数字的夹取与回退；H、原点、红度的上下限规范化；
- 200 组固定种子随机状态的逐像素字节扫描；
- 性能：111×24 帧构造 1000 次的耗时上限断言。

### 2. 浏览器真实画布测试

启动静态服务后打开 <http://127.0.0.1:8000/tests/verify.html>，页面会自动在 iframe 中加载真实 `index.html` 并执行 21 条断言，逐条显示 ✓/✗，顶部给出 `全部通过 (n/n)`。结果同时写入 `window.__VERIFY_RESULT__`。

该套件核验的是**真实浏览器画布**，包括：

- 直接对 `#output-canvas` 调用 `getImageData` 读回样例 RGBA（不经应用 API）；
- 6 组原点（含 `-111,-24`）× 111 宽整帧读回与相位模型逐字节一致；
- **绘制预算**：在测试侧独立包装输出上下文的全部绘制方法，断言每次 `TileRoller.setOrigin(...)` 期间输出画布恰好 1 次绘制、且为 `putImageData`；仅切换核验行（只读 `getImageData`）时 0 次绘制；
- 模拟读者在 `#origin-x` / `#origin-y-range` 上派发 `input` 事件后画布即时更新；
- 111 张逐像素复核卡片的 `data-rgba` 与画布读回逐一相等；检查器点击联动；
- 素材红度编辑、越界夹取、一键恢复样例；
- 性能：111×4 下 100 次“提交+读回”平均 < 5 ms；50 次完整换原点（含 DOM 复核表重建）< 2000 ms；
- 初始化错误横幅保持隐藏。

### 3. 真实浏览器端到端（复用本机已有 Playwright，不安装）

本环境的 `/usr/local/bin/playwright` 是 **Python 版**（缓存中有 chromium-1208/1254 与 headless shell，另有系统 Google Chrome），因此提供两条等价路径：

```bash
# 路径 A：Python Playwright（本机已验证可跑通，推荐）
npm run browser:py        # = python3 tests/browser_check.py，默认端口 8142
npm run test:browser:py   # 同样的核验，但纳入 node:test 统一入口（缺浏览器时记 skip）

# 路径 B：Node Playwright（仅当本机 node 可解析 playwright 时可用；否则自动 skip）
npm run browser           # node tests/browser-check.mjs，默认端口 8137
npm run test:browser      # 纳入 node:test
```

两类脚本都：

- 启动自带静态服务器（仅 127.0.0.1）；
- 在页面脚本注入前于 `CanvasRenderingContext2D.prototype` 层安装绘制探针，按 `canvas.id` 归因，独立验证“一次换原点 → `#output-canvas` 恰好 1 次 `putImageData`”；
- 直接在页面内读画布复核样例与真实输入事件路径（`ox=4` 与 `ox=-2` 相差两个周期，相位相同）；
- 打开 `tests/verify.html` 读取 `__VERIFY_RESULT__`；
- 收集 `console.error` / `pageerror`；
- 写出结构化结果（`tests/browser-check-result-py.json` / `tests/browser-check-result.json`）；Python 路径还会保存真实截图到 `tests/artifacts/`。

若本机没有可用 Playwright/浏览器，脚本以退出码 2 明确跳过并提示改用浏览器测试页——**不会联网安装任何东西**。

#### 本次交付环境的实测记录（2026-12-11，macOS + Node v24.15 + Python 3.11 + 缓存 Chromium）

- `node --test tests/core.test.js`：**15/15 通过**。
- `node --test tests/http.test.cjs`：**7/7 通过**（入口、资源 MIME、404、编码路径穿越拦截）。
- `node --test tests/browser-py.test.cjs`（真实 Chromium）：**通过**；其中 `tests/verify.html` 套件 **21/21 通过**（含 `input`+`change` 同原点去重、同值重复事件零绘制），`consoleErrors: []`；原型层探针记录一次换原点后输出画布仅有 `{method:"putImageData", canvasId:"output-canvas"}` 一次调用；默认样例读回 `first3Reds=[160,100,130]`；200 次“提交+读回”（12×4）总耗时约 7–8 ms。
- 全量 `node --test`：顶层 24 个测试中 23 通过、1 跳过（Node 版 Playwright 包装在本机无模块时 skip；真实浏览器核验由 Python 路径完成）。
- 截图证据：`tests/artifacts/index-sample-full.png`（整页）、`tests/artifacts/stage-sample-zoom16.png`（放大舞台，可见 `[160,100,130]` 相位与琥珀接缝线）、`tests/artifacts/verify-suite.png`（21/21 结果页）。

### 4. 人工复核清单（对应题面每一条要求）

1. 打开入口，默认状态徽章为绿色“画布读回一致 · 48 像素”“换原点后输出绘制 1 次 / 上限 1”“全帧相位校验通过（12×4）”，`首行前三红度 [160, 100, 130]`。
2. 在“原点 X/Y”输入负数（如 `-2, 1` 或预设按钮“样例 (-2,1)”），观察琥珀色虚线接缝与画布相位：`x=1` 处从素材第 2 列跳回第 0 列。
3. 把宽度滑块/数字拉到 **111**：`#row-rgba-json` 与逐像素卡片各 111 项；Node/浏览器测试均覆盖该边界。
4. 改变原点后，逐像素卡片、整帧矩阵、像素检查器全部由最新 `getImageData` 读回值重建；点击任意像素可见“画布读回 RGBA vs 相位模型期望 RGBA · ✓ 完全一致”。
5. 切换“读回并核验的整行 y”下拉：表格切换到所选行；此操作只触发读回，不增加输出画布绘制（测试中有专门断言）。
6. 编辑六个红度或点“恢复公开样例”，素材画布与输出同步；“下载所选行 RGBA JSON”可导出当前读回数据供离线复核。

## 实现如何满足硬约束

- **整行最终 RGBA 来自画布**：`app.js` 的 `paintCanvas()` 在唯一一次提交后立即 `outputCtx.getImageData(0, y, W, 1)` 读回所选整行，并另读整帧用于矩阵/自检；页面 JSON、卡片、检查器均使用该读回值，而非直接使用计算值。
- **每次换原点最多一次输出画布绘制**：所有参数变更最终都走 `renderAll()` → `paintCanvas()`，其中对 `#output-canvas` 只有一次 `putImageData`（整帧 `ImageData`）。应用自身在输出上下文的 6 个绘制方法上安装计数探针；`window.TileRoller.getDrawBudget()` 与页面徽章实时展示批次计数；浏览器测试还会在测试侧再包一层独立计数。
- **原始六色素材不计**：3×2 素材在独立的 `#material-canvas` 上由一次 `putImageData` 生成（`paintMaterial()`），与输出画布上下文分离，不进入输出计数。
- **跨接缝相位**：统一使用欧几里得取模映射（`tile-core.js`），并以“原点加整周期帧不变”、接缝边界线、200 组随机扫描和 6 组原点 ×111 宽逐字节比对证明。
- **宽可达 111**：输入控件 `max=111`、核心 `WIDTH_MAX=111`，并有 W=111 的专门断言与性能测量。

## 浏览器入口与 API（供外部核验脚本使用）

页面暴露 `window.TileRoller`：

```js
await TileRoller.ready;
TileRoller.getState();                 // {ox,oy,width,height,row,reds,...}
TileRoller.setOrigin(-2, 1);           // 同步重绘，返回绘制预算
TileRoller.setWidth(111);              // 夹取到 1..111
TileRoller.setHeight(4);
TileRoller.setRow(0);                  // 仅切换读回行，不绘制
TileRoller.setMaterialRed(0, 200);     // 编辑素材第 0 格红度（0..255）
TileRoller.setZoom(16);                // 舞台 CSS 放大倍数；null/'fit' 恢复自适应
TileRoller.getRowRGBA(0);              // 直接 getImageData 读回整行 -> [[r,g,b,a],...]
TileRoller.getFrameRGBA();             // 整帧读回普通数组
TileRoller.getDrawBudget();            // {lastOriginChangeCalls,totalOutputPaintCalls,methodCounts}
TileRoller.getSelfCheck();             // {match,checkedPixels,mismatches}
TileRoller.benchmark(100);             // 提交+读回性能
TileRoller.resetSample();
```

机器可读结果元素：`#row-rgba-json`（当前整行 RGBA JSON 文本）、`#first-three-reds`、`#badge-draw`。

## 合规与环境说明

- 仅使用合成的六组红度输入与 `localhost / 127.0.0.1` 本地服务；页面无任何外部脚本、字体、图片或网络请求（图标为内联 data URI）。
- 不联网安装依赖：运行时零依赖；`npm test` 只用 Node 内置测试运行器；`npm run serve` 只用 Node 内置模块；Playwright 核验仅复用本机已安装环境，缺失时明确跳过。
- 本次任务只做前端功能与性能验证，不包含也不实现任何漏洞利用、过滤绕过、入侵或规避内容。
