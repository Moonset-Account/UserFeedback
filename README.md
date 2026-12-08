# 96px 波形视图 · 按列批量聚合渲染与验收

## 题面原文（飞书原始题面，未改写）

> 波形视图宽96像素，每列内有多个采样点，极窄的反向脉冲滚动后仍应可见。每列最上和最下的着色像素都要与原数据一致，同一列的全部采样不应让画布的绘制调用数增加。一个视图最多192次绘制；每列从32点增加到45点并移动脉冲后继续核对。每列32点时峰谷位置正确，单个视图却用了3072次绘制。

## 一句话结论

- 旧实现**逐采样** `fillRect`：96 列 × 32 点 = **3072 次绘制**（45 点时为 4320 次），峰谷像素位置本身正确，但调用数随每列点数线性膨胀。
- 修复实现按**像素列聚合 min/max**，每列只画 1~2 个整数矩形：同极性列 1 次、跨零列正/反两段共 2 次；单视图上限 `96 × 2 = 192` 次，且与每列 32/45/任意 N 个采样无关。
- 矩形覆盖行区间严格等于 `valueToRow(max) … valueToRow(min)`，`getImageData` 逐列核验 96 列最上/最下着色像素与原数据一致；宽度仅 1 个采样的反向脉冲在滚动换窗后仍以反向色出现在极值行。

## 目录结构

```
.
├── index.html                  # 浏览器入口：可交互波形视图 + 实时调用计数/像素核验 + 页内验收
├── src/
│   ├── waveform.js              # 纯逻辑 + Canvas 渲染器：映射、列聚合、批量渲染、旧基线、像素审计、调用间谍
│   ├── scenarios.js            # 确定性合成数据与题面场景（A=32点；B=45点+移动脉冲+滚动；9 组边界模型）
│   ├── acceptance.js            # 21 项验收检查（同一套断言跑 Node mock 与真实 Chrome）
│   └── app.js                   # index.html 交互控制器
├── tests/
│   ├── browser-tests.html       # 浏览器测试页（自动运行，结果写入 DOM 与 #test-json）
│   ├── browser-tests.js         # 浏览器测试页入口（真实 Canvas2D 后端 + 场景成像）
│   ├── core.test.mjs            # Node 零依赖测试入口（node tests/core.test.mjs）
│   └── helpers/mock-canvas.js  # Node 用的光栅化 Canvas2D mock（记录调用 + 真实像素缓冲）
├── scripts/
│   ├── serve.sh                # 启动 127.0.0.1 静态服务（python3，默认 8123）
│   ├── verify.sh                # 一键：Node 核心测试 + 无头 Chrome 浏览器验收
│   ├── run-browser-tests.mjs     # 自动起服务、驱动本机 Chrome --dump-dom、解析 JSON 报告
│   └── screenshot.mjs           # 可选：无头 Chrome 截图助手
├── package.json                # 仅脚本声明，无任何第三方依赖
└── README.md
```

## 运行（只使用 localhost 与本机环境，不联网、不 npm install）

需要：Node ≥ 16（核心测试与无头 runner 均为零依赖 ESM，runner 自带静态服务）；手动浏览入口可用 `bash scripts/serve.sh`（Python 3，或任意静态服务器）；浏览器验收与截图需要一个本机 Chrome/Chromium/Edge（仅手动打开页面与跑 Node 测试时不需要）。

### 1. 启动本地静态服务并打开浏览器入口

```bash
bash scripts/serve.sh            # 默认 http://127.0.0.1:8123/
# 或自定义端口： PORT=8200 bash scripts/serve.sh  ；  bash scripts/serve.sh 8200
```

然后打开：

- **交互入口**：<http://127.0.0.1:8123/index.html>
  - 切换每列 32 / 45 / 64 点；
  - “移动脉冲”在 4 个确定性位置间移动极窄反向脉冲（含列首 offset=0、列末 offset=31/44 边界）；
  - 滚动条 / ±1 列按钮 / 自动滚动改变 `windowStart`；
  - 两个 96×72 画布并列：修复版 vs 旧逐采样对照；
  - 实时显示绘制调用数（≤192 徽章）、96 列像素核验格、脉冲底行颜色核验；
  - 点“运行全部验收检查”可在页面内执行完整 21 项套件。
  - 支持 URL 参数复现状态，例如 `index.html?ppc=45&scroll=20&pulse=1&zoom=3`。
- **浏览器测试页**：<http://127.0.0.1:8123/tests/browser-tests.html>（打开即自动运行，表格展示每项 PASS/FAIL 与实测数值，页面上还有 A/B/B2/旧实现四张原始尺寸成像）。

> 不要用 `file://` 直接打开：ES 模块在 `file://` 下会被浏览器 CORS 策略拦截；请始终通过上面的 HTTP 静态服务访问。

### 2. 运行 Node 核心测试（不需要浏览器）

```bash
node tests/core.test.mjs
```

该命令执行 `src/acceptance.js` 的全部检查，后端是带光栅缓冲的 mock Canvas2D：既统计调用，也真实执行 `fillRect` 像素覆盖并做 `getImageData` 式逐列比对。退出码 0 表示全部通过；报告写入 `.verify/node-core-report.json`。

### 3. 运行真实浏览器验收（无头 Chrome，自动管理静态服务）

```bash
node scripts/run-browser-tests.mjs
# 若 Chrome 不在标准路径： CHROME_BIN=/path/to/chrome node scripts/run-browser-tests.mjs
```

脚本内置零依赖 Node 静态服务（正确的 JS MIME，自动选择 127.0.0.1 空闲端口，带目录穿越防护），用本机 Chrome 的 `--headless --dump-dom --virtual-time-budget` 打开测试页，解析页面写入的 `#test-json` 结果，逐行打印并写入 `.verify/browser-report.json`，按成败设置退出码。

### 4. 一键核验

```bash
bash scripts/verify.sh
```

依次执行第 2、3 步。

### 5. 截图人工核对（可选）

```bash
node scripts/screenshot.mjs tests/browser-tests.html .verify/browser-tests.png 1100 1400
node scripts/screenshot.mjs "index.html?ppc=45&scroll=20&pulse=1&zoom=3" .verify/index-45.png 1280 1100
```

## 测试覆盖（真实断言，不是占位）

`src/acceptance.js` 中 21 项检查（A 组 6 项 = 题面 32 点第一步；B 组 6 项 = 45 点 + 移动脉冲 + 滚动第二步；E 组 9 项边界/上限/不变量），Node mock 与真实 Chrome 执行**同一份**代码：

| 编号 | 覆盖点 | 关键断言 / 实测口径 |
| --- | --- | --- |
| A1 | 32 点/列分桶 | 96 列、每列 32 点；峰列 maxIndex=peakIndex（第 10 列）；反向脉冲列 minIndex=reverseIndex（第 37 列） |
| A2 | 32 点调用上限 | spy 绘制计数 = 渲染器自计；`≤ 192`；且远小于 3072 |
| A3 | 像素极值一致 | 96 列 `getImageData` 扫描的实际 top/bottom 行 == `valueToRow(max/min)`，0 不一致 |
| A4 | 窄反向脉冲可见 | 第 37 列底行（v=−0.95 → row 69）像素 RGBA == `#f43f5e` |
| A5 | 峰位置与颜色 | 第 10 列顶行（v=+1 → row 0）像素 RGBA == `#38bdf8` |
| A6 | 旧实现回归复现 | 逐采样 spy 恰为 **3072**；其像素审计同样通过（复现“位置正确但 3072 次绘制”） |
| B1 | 45 点 + 移动 + 滚动 | 每列 45 点；滚动 20 列后峰在视口第 5 列且为列首（offset 0），反向脉冲在第 40 列且为列末（offset 44） |
| B2 | 45 点调用不膨胀 | 修复渲染 `≤ 192` 且 `< 4320` |
| B3 | 45 点全列像素核验 | 96/96 一致 |
| B4 | 1/45 单点脉冲 | 移动后的单点 −0.95 脉冲在第 40 列底行仍为反向色且有竖向跨度 |
| B5 | 滚动后再核对 | 再滚 7 列，脉冲到第 33 列，像素审计全过、颜色正确 |
| B6 | 旧实现 45 点 | 逐采样恰为 **4320** 次绘制 |
| E1 | 映射边界 | +1→0 行、−1→71 行、0→36 行、±0.5、−0.95→69；退化量程保护 |
| E2 | 全平信号 | 96 列各 1 次共 96 次；全部落在第 36 行 |
| E3 | 单列 1/45 窄脉冲 | 95 列 1 次 + 脉冲列 2 次 = 97；极值与反向色保留 |
| E4 | 脉冲对齐列首 | 下标 `40*32` 归属第 40 列，不污染第 39 列 |
| E5 | 量程端点 | 同列 +1/−1 覆盖 rows 0..71，顶正向、底反向 |
| E6 | 短数据 100 采样 | 4 个非空列（3×32+1×4）、92 空列无着色、调用 ≤192 |
| E7 | 空缓冲 | 0 绘制、不抛异常、96 列无着色 |
| E8 | 最坏 192 | 96 列全部跨零 → 恰好 192 次 |
| E9 | 点数不变量 | 列极值相同的 32 点与 45 点模型，调用数均为 192 且相等，像素均通过 |

调用计数口径：包装 `CanvasRenderingContext2D` 实例的 `fillRect/strokeRect/fill/stroke/drawImage`（路径构建不计）；测试中 spy 计数与渲染器内部计数互相校验。

## 实现要点

1. **列聚合**（`computeColumns`）：列 c 的半开样本区间为 `[windowStart + c*N, windowStart + (c+1)*N)`；滚动即改 `windowStart`。每列只保留 `min/max` 及对应全局下标，遍历 O(总采样)，零画布调用。
2. **确定性映射**（`valueToRow`）：`y = round((1 - (v-lo)/(hi-lo)) * (H-1))` 并夹紧到 `[0, H-1]`；默认域 `[-1,1]`、高 72。渲染器与测试预言共用同一纯函数，像素侧再用 `getImageData` 独立核验。
3. **每列批量绘制**（`renderWaveform`）：整数坐标 `fillRect(x, yTop, 1, yBottom-yTop+1)`，覆盖的设备行恰好是 `yTop..yBottom`。跨零列按基线分正/反两段（最多 2 次）；不跨零只画 1 次。
4. **窄脉冲与滚动**：单点尖峰也会进入所在列的 `min`（或 `max`），因此无论脉冲多窄、落在列内哪个偏移、滚动后落到哪一列，都会被列竖条的极值端表达；测试 B4/B5/E3 专门锁定。
5. **对照基线**（`renderPerSample`）：刻意保留题面描述的旧反模式（每采样一次 1×1 `fillRect`），用于在测试与页面中复现 3072/4320 调用并证明峰谷位置本来就正确、问题在绘制粒度。

## 合成输入

全部数据由 `src/scenarios.js` 的固定种子 mulberry32 生成：慢正弦基线 + 小幅确定性噪声 + 周期正向脉冲串 + 唯一全局最高峰（+1.0）+ 指定位置的极窄反向脉冲（默认 1 采样、−0.95）。位置与预期列号都从生成元数据直接推导，测试不使用 `Math.random`、不依赖任何外部数据。

## 安全与环境边界

- 只访问 `127.0.0.1` 的本地静态服务与本机浏览器；不联网、不安装/下载依赖、不读取凭据、不上传任何内容。
- 本任务只做前端功能与性能验证；代码中不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避内容。
- 生成物（`.verify/`、临时 Chrome profile）已在 `.gitignore`。

## 故障排查

- 浏览器测试页表格若显示“验收脚本本身抛出异常”：打开浏览器控制台查看堆栈；无头运行时完整 DOM/STDERR 会保存在 `.verify/browser-dom.html`、`.verify/browser-stderr.txt`。
- 无头 runner 报“未找到本机 Chrome”：安装 Chrome/Chromium，或 `export CHROME_BIN=/path/to/browser` 后重跑。
- 8123 端口被占用：`PORT=8200 bash scripts/serve.sh`，或直接用 `node scripts/run-browser-tests.mjs`（它自选空闲端口）。
- 公司机器若限制 `python3 -m http.server`，可用任意只服务当前目录的静态服务器（如 `php -S 127.0.0.1:8123`），入口路径不变。
