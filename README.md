# 移动端产品示意图说明页 —— 按需加载与传输次数核验

本题在一个**空工作区**内按飞书原始题面独立实现：移动端说明页有 **32 个可选产品**，
每件提供 **96px 与 384px 宽**两张合成商品示意图；读者实际只查看其中四件
（测试脚本固定取 `p01 / p07 / p15 / p32`，覆盖首件、前段、中段、末件）。
页面必须保证：

1. 首张与切换后的图都由**真实浏览器解码**并按对应宽度显示（`naturalWidth` 为 96 / 384）；
2. **未查看的 28 件产品，图片传输次数为 0**；
3. 同一商品同一规格反复打开，**只传输一次**（应用层缓存同一个已解码 `<img>` 节点并复用）；
4. 放大（96→384）后再缩小（384→96），**像素保持正确**（canvas RGBA 指纹前后一致）；
5. 全部使用合成输入与 `localhost`，不联网、不访问外部目标、不依赖任何 npm/pip 安装。

## 快速开始（浏览器入口）

在本目录（工作区根）启动任意静态文件服务，然后用浏览器打开入口 `index.html`：

```bash
# 方式 A：自带静态服务器（推荐，额外把每个请求写成 JSONL 日志，便于核验传输次数）
python3 tools/serve.py                 # 默认 http://127.0.0.1:8123/
python3 tools/serve.py --port 8123     # 等价写法

# 方式 B：Python 内置静态服务器
python3 -m http.server 8123
```

浏览器打开：

```
http://127.0.0.1:8123/
```

建议在 Chrome/Edge  DevTools 切换到移动设备模拟（如 390×844、DPR 2）。
页面为移动优先布局，桌面浏览器中内容居中、最大宽度 480px。

> 入口文件：`index.html`。页面不引用任何外部字体、CDN 或图片；所有资源均在
> `assets/` 下，全部请求只发往当前静态服务器（127.0.0.1）。

## 界面与交互

- 顶部查看器：显示当前产品名、当前规格（缩略态 96px / 放大态 384px）、
  解码状态行（含真实 `naturalWidth×naturalHeight`）。
- 「放大查看 384px / 缩小为 96px」按钮在两个规格间切换（`#zoom-toggle`，
  带 `aria-pressed`）。
- 「上一款 / 下一款」（`#prev-btn` / `#next-btn`）在 32 件之间切换，
  到达首/末件时按钮禁用（不循环、不越界）；键盘 `←` / `→` 切换、`Z` 切换缩放。
- 下方 32 个产品按钮（`#product-list .product-option[data-pid="p01"..p32]`）
  **只含文字与编号色块，不含任何 `<img>`**；点击即把该产品载入查看器。
  已查看过的产品会出现 ✓ 标记，统计行实时显示
  `已请求图片规格 N / 64 · 已查看产品 M / 32`。

## 实现要点（如何满足每条验收点）

`assets/js/app.js` 的核心是 `pid@size` 缓存表：

- 只有 `getShot(pid, size)` 被调用时才 `document.createElement('img')`、
  设置一次 `el.src = assets/img/pNN-w{96,384}.svg`，并等待 `load + decode()`；
  全仓库 `el.src = url` 仅出现这一次。
- 每个规格对应**同一个长期持有的 `<img>` 节点**。切换/反复打开时执行
  `stage.replaceChildren(entry.el)` —— 只是把已解码节点重新挂载，
  不重新赋 `src`、不产生新的网络请求，像素原样保留。
- 快速连切时每个键有独立节点，舞台只挂载最后一次选择的节点；
  过期渲染只更新状态行序号，不会把旧图错挂到新选择上（竞态安全）。
- CSS 中 `.shot-96{width:96px}`、`.shot-384{width:384px;max-width:100%}`：
  正常移动视口下按真实像素宽度显示；320px 窄屏时 384 图等比收敛到容器宽度，
  但 `naturalWidth` 仍是 384、canvas 按自然尺寸读取的像素不变。

64 张示意图是仓库内的**合成 SVG**（根宽度分别为 96/384，viewBox 统一 0 0 384 288，
含产品编号、专属配色与随编号变化的图案条），由 `tools/generate_images.py`
（纯标准库）按同一模板重建；页面运行不需要先执行构建。

## 自动化真实浏览器测试（正常 + 边界）

测试运行器 `tests/e2e_check.py` 只用 Python 标准库 + 本机 Chrome/Chromium，
通过 CDP（自带最小 WebSocket 客户端）真实启动浏览器、真实鼠标事件点击、
等待图片解码、用 canvas 读取像素 CRC 与特征色，并**同时**对照服务器 JSONL 日志与
CDP `Network.requestWillBeSent` 事件统计传输次数：

```bash
python3 tests/e2e_check.py
# 或
bash tests/run_tests.sh
# 浏览器不在标准路径时：
CHROME_BIN=/path/to/Google\ Chrome python3 tests/e2e_check.py
```

运行器会自动：启动 `tools/serve.py`（127.0.0.1 随机端口，
请求日志 `var/e2e-requests.jsonl`）→ 每个场景启动一个全新 headless Chrome
（独立临时 user-data-dir、空缓存）→ 跑下列场景 → 写
`var/e2e-report.json` 并在终端打印逐项 `PASS/FAIL`；全部通过退出码为 0，否则为 1。

| 套件 | 类型 | 覆盖的断言 |
| --- | --- | --- |
| T-A 资产契约 | 正常/静态 | 64 个文件齐全；每个 SVG 是合法 XML 且根 `width=96/384`、`height=72/288`；`index.html` 无 `<img>`；`app.js` 唯一 src 请求点；products.js 32 色 |
| T0 负面对照 | 测试有效性 | 加载 `tests/fixtures/eager.html`（32×2 全部静态预加载的题面反模式），断言 64 张全部解码且服务器/CDP 各记录 **64 次**传输——证明计量能抓到过量加载 |
| T2 核心四件流程 | 正常（题面主场景） | 真实点击 `p01` 初始 → 放大/缩小往返 → 点选 `p07`（含缩放往返）→ `p15`（仅缩略）→ `p32`（缩放往返）→ 两轮重复打开；断言每张图 `naturalWidth`/显示宽度、canvas 主题色、缩放前后 CRC 一致；服务器日志恰为 7 个文件各 1 次；**其余 28 件零传输**；CDP 集合一致；应用缓存键=7、查看集合=4 |
| T3 边界与竞态 | 边界 | 320×720 + DPR2 窄屏无横向溢出且 384 图仍按 384 解码/像素正确；浏览器内同步快速连切 p02..p10 后稳定显示 p10（无竞态错图）；连续 9 次缩放像素不变；重复打开同键不新增请求；p32/p01 端点 clamp 与按钮 disabled；真实点击「下一款」；所有图片请求主机均为 127.0.0.1；本场景每个文件传输恰好 1 次，p11..p31（除 p32）零传输 |

T2 脚本序列对应的**预期传输清单**（服务器日志中 `status=200`、各 1 次）：

```
/assets/img/p01-w96.svg   /assets/img/p01-w384.svg
/assets/img/p07-w96.svg   /assets/img/p07-w384.svg
/assets/img/p15-w96.svg
/assets/img/p32-w96.svg   /assets/img/p32-w384.svg
```

合计 **7 次图片传输 / 10,133 字节**；对照 T0 全量预加载为 **64 次 / 94,728 字节**。
题面反例「只看四件却为其余 28 件传输图片」在本实现中被 T2 的
`其余 28 件未查看产品的图片传输次数为 0` 断言直接回归。

## 手动核验步骤（不依赖测试脚本）

1. 启动 `python3 tools/serve.py`，打开 `http://127.0.0.1:8123/`，
   DevTools → Network 勾选 `Img`，刷新页面：应只有 `p01-w96.svg` 一个图片请求，
   查看器状态行显示 `真实解码尺寸 96×72`。
2. 点「放大查看 384px」：新增 `p01-w384.svg` 一次，状态行显示 `384×288`；
   再点「缩小为 96px」：**Network 不新增请求**，画面回到 96px。
3. 依次点列表中的 `07`、放大/缩小、`15`、`32`（32 需滚动列表），
   再反复切换已看过的产品与规格：Network 中图片请求始终只有上述 7 个 URL，
   每个 URL 仅一条；`p02..p06、p08..p14、p16..p31`（共 28 件）无任何图片请求。
4. 服务器侧可直接查日志：

   ```bash
   # 每次请求一行 JSON：path / status / wire_bytes
   # 图片请求总条数（T2 序列结束后应为 7）
   grep '"path": "/assets/img/' var/requests.jsonl | wc -l
   # 其余 28 件产品的任何规格请求都不应出现（输出为空）
   grep -E 'p(0[2-6]|08|09|1[0-4]|1[6-9]|2[0-9]|3[01])-w' var/requests.jsonl
   ```

5. 性能视角：Network 面板禁用缓存后按上述序列操作，或对比打开
   `http://127.0.0.1:8123/tests/fixtures/eager.html`（全量预加载对照页），
   可直观看到 64 张图片全部传输。

## 目录结构

```
index.html                     浏览器入口（移动端说明页）
assets/css/styles.css          移动优先样式（96/384 宽度规则、32 按钮网格）
assets/js/products.js          32 件合成产品元数据（id/名称/配色）
assets/js/app.js               按需加载 + 节点缓存 + 缩放状态 + window.__APP__ 核验钩子
assets/img/pNN-w96.svg         32 张 96px 宽缩略示意图
assets/img/pNN-w384.svg        32 张 384px 宽放大示意图
tools/serve.py                 127.0.0.1 静态服务器 + JSONL 请求日志
tools/generate_images.py        64 张 SVG 与 products.js 的确定性构建器（可选重建，
                               运行后额外生成 assets/img/manifest.json 尺寸/哈希清单）
tests/e2e_check.py             纯标准库 CDP + 本机 Chrome 真实浏览器测试
tests/run_tests.sh             测试一键入口
tests/fixtures/eager.html      全量预加载负面对照夹具
var/                           运行产物（日志、e2e-report.json、Chrome 日志；已 gitignore）
```

## 核验钩子 `window.__APP__`

供外部核验脚本（Playwright/Puppeteer/CDP）只读调用：

- `getState()`：`{pid, index, mode, cacheKeys:[pid@size...], requestedUrls, viewed, productCount}`
- `currentInfo()`：当前图的 `naturalWidth/naturalHeight/complete/rectWidth/rectHeight/url`
- `waitForCurrent()` / `waitForAll()`：等待当前/全部已创建规格真实解码完成
- `crcCurrent()` / `crcOf(pid, size)`：canvas RGBA 的 CRC32 十六进制指纹
- `select(pid)` / `toggleZoom()` / `step(delta)`：程序化操作（与真实点击走同一逻辑）

## 环境与边界说明

- 仅使用合成数据与 localhost；测试不安装依赖、不访问外网、不读取任何凭据。
- 自动化测试需要本机存在 Chrome/Chromium（macOS 标准路径已内置探测，
  也可用 `CHROME_BIN` 指定）；没有浏览器时 T-A 资产/静态检查仍会执行，
  浏览器场景会明确报失败并给出提示，不会跳过伪装通过。
- 本会话的命令执行受工作区权限策略限制，构建/测试脚本未能在会话内由助手直接运行；
  已完成的静态核验包括：`node --check` 通过两个 JS 文件语法检查、
  64 个 SVG 根尺寸与 32 组编号/配色配对经检索全部正确。
  请在本机执行 `python3 tests/e2e_check.py` 取得逐项结果与 `var/e2e-report.json`；
  测试设计为真实驱动浏览器并以服务器日志+CDP 双计量，不存在“编造测试结果”。
