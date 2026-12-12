# 晨钟日报 · 阅读窗封面艺术指导（容器宽度断点 300px）

报刊首页用**同一套生产封面资源**嵌入可伸缩的阅读侧栏：

- 栏宽 **< 300 CSS px**（公开样例初宽 **240 / 280**）：显示**红色题签竖裁版**，固有取景 **20×32**，封面响应正文 **4096 B（4 KiB）**；
- 栏宽 **≥ 300 CSS px**（扩张 **340 / 380**）：显示**绿色题签横跨版**，固有取景 **80×20**，封面响应正文 **12288 B（12 KiB）**；
- 折回原宽后红签恢复可读；**整次访问封面响应正文合计 = 4096 + 12288 = 16384 B = 16 KiB**（折回命中缓存 / 304，不重复下载整图）；
- 冷开网络瀑布**只有红签一个封面请求**，不会先出现横版再出现竖版；
- 封面比例盒在首帧即预留，**封面解码前后下方标题 `#articleTitle` 的位置差 ≤ 1 CSS px**。

全部素材为本地合成 SVG（红/绿题签 + 题字色块 + 朱印），只访问 `127.0.0.1`，不联网、不安装依赖、不读取任何凭据。

---

## 一、打开浏览器入口（本地 HTTP 静态服务）

在本目录（工作区根目录）执行以下任一方式，然后用浏览器打开给出的地址。

### 方式 A：零依赖 Node 服务（推荐，带缓存与 304）

```bash
node serve.mjs            # 默认 http://127.0.0.1:8000/
# 或指定端口
node serve.mjs 8123
PORT=8123 node serve.mjs
npm start                # 等同 node serve.mjs
```

打开：

- 冷开样例（初宽 240）：<http://127.0.0.1:8000/?w=240>
- 冷开样例（初宽 280）：<http://127.0.0.1:8000/?w=280>
- 直接打开首页（默认 240）：<http://127.0.0.1:8000/>

### 方式 B：Python 标准库静态服务（任何静态服务器均可）

```bash
python3 -m http.server 8000 --bind 127.0.0.1
# 或带 immutable 缓存头的版本：
python3 serve.py 8000
npm run serve:basic      # 等价 python3 -m http.server
```

> 页面全部使用相对路径资源，因此 `python3 -m http.server`、`npx serve`（若本机已有）或任意静态服务器都能直接托管；`file://` 直接打开也能运行，但自动化核验请走 HTTP。

### 页面内的操作路径（与公开输入样例一致）

1. 打开 `/?w=240`（或 `/?w=280`）：阅读窗初宽 240（或 280），封面是**红签竖版**。
2. 点击控制坞中的 **340**（或 **380**）按钮：侧栏扩张越过 300，封面切换为**绿签横版**，比例分别为 340×85、380×95。
3. 点击 **“折回原宽”**：回到 240（或 280），**红签**重新显示。
4. 其他交互：拖动阅读窗右缘握柄连续伸缩；拖动控制坞滑块（200–420，步进 1，可键盘方向键）；握柄聚焦后用 `←/→`（`Shift` 加速 10px）。
5. 页面底部“封面响应正文合计”仪表用 Resource Timing 按 URL 去重实时显示累计字节（冷开 4096 B，扩张后 16384 B）。

也可以在浏览器控制台调用稳定钩子：

```js
window.readingWindow.setWidth(299); // 窄栏红签
window.readingWindow.setWidth(300); // 断点：宽栏绿签
window.readingWindow.getState();    // { width, containerWidth, variant, src, naturalWidth, ... }
```

---

## 二、自动化测试（真实浏览器 + 真实网络栈）

### 主套件：零第三方依赖 CDP 核验（`npm test`）

```bash
npm test
# 或
node tests/verify.mjs
```

它会：

1. 先做无需浏览器的静态核验（两个资源字节数/尺寸/主色、HTML 默认 src、断点逻辑、比例盒 CSS、交付文件齐全）；
2. 自动在随机端口启动 `serve.mjs`；
3. 查找本机 Chrome / Chromium（含 Playwright 缓存、`/Applications` 常见路径；可用 `CHROME_BIN=/path/to/Chrome node tests/verify.mjs` 指定）；
4. 用 Node 内置 WebSocket 直连 Chrome DevTools Protocol，启动**无头真实 Chromium**（1280×900、`deviceScaleFactor=1`），完成下面三组场景并采集网络正文、像素颜色、渲染比例、rAF 标题位移与 LayoutShift；
5. 输出逐项 `✓/✗` 报告，写入 `tests/artifacts/verification-report.json`，并保存关键截图 PNG。

退出码：`0` 全部通过；`1` 有用例失败；`2` 未找到浏览器或 Node 缺少全局 WebSocket（需 Node ≥ 22，本机为 Node 24）。

核验已运行在**已存在的服务**上：

```bash
BASE_URL=http://127.0.0.1:8000 node tests/verify.mjs
node tests/verify.mjs --base-url=http://127.0.0.1:8000
```

### Playwright 套件（环境已装 `@playwright/test` 时）

```bash
npm run test:pw          # 自动按 playwright.config.mjs 启动 node serve.mjs:8123
npx playwright test tests/cover.spec.mjs
```

`tests/cover.spec.mjs` 与 CDP 套件断言同一组验收点（网络响应体字节、canvas 像素主色、`naturalWidth/Height`、渲染比例、标题位移、299/300/301 边界、键盘滑块与鼠标拖拽）。

### 测试覆盖清单（正常 + 边界 + 性能）

| 编号 | 场景 | 关键断言 |
| --- | --- | --- |
| S0 | 静态资源/标记/样式 | 红签恰好 4096 B、`20×32`、主色 `#d2201f`；绿签恰好 12288 B、`80×20`、主色 `#12a150`；HTML 默认只引用红签、无绿签/preload；断点常量 300、RO 容器判定；CSS 比例盒 `20/32`、`80/20` |
| S1 | 正常流程 A：`?w=240` → 点 340 → 折回 | 冷开封面请求仅红签 1 条且 200 正文=4096 B；标题 rAF `spread ≤ 1px`、解码前后中位差 ≤1px、冷开 LayoutShift ≤0.01；340 下绿签 `natural 80×20`、渲染 340×85、绿色像素；折回 240 红签 240×384；去重正文合计=16384 B；红签 200 完整发送 ≤1 次；无页面异常/console error；三张截图 |
| S2 | 正常流程 B：`?w=280` → 点 380 → 折回 | 同 S1，尺寸 280×448 与 380×95；冷开 CLS 同样 ≤1px；预算 ≤16 KiB；三张截图 |
| S3 | 边界与交互 | API 设宽 299→窄、300→宽（断点语义 `>=300`）、301→宽；300 时绿签高 75；滑块聚焦后两次 `ArrowLeft` 落到 299 并切窄；真实鼠标拖拽握柄 +40→≈339 变宽、−80→≈259 变窄；预置按钮 240/340 与“折回原宽”回到 query 初宽 280；全程预算与无异常断言 |

证据产物：`tests/artifacts/` 下的 `flow240-*`、`flow280-*`、`boundary-*`、`drag-*` 截图与 `verification-report.json`（含每条检查耗时、网络明细、服务端发送字节、浏览器路径）。

---

## 三、实现如何满足题面（设计要点）

1. **按“容器宽度”而非视口宽度做艺术指导。**
   `<picture><source media="(min-width:300px)">` 的 media 匹配的是**视口**；在桌面宽视口里内嵌 240px 侧栏时会错误地先拉横版——正是题面描述的“瀑布先横后竖”。本实现让 HTML 的 `<img src>` 默认就是窄栏红签，`app.js` 用 `ResizeObserver` 读取 `#readingWindow.getBoundingClientRect().width`，仅在容器宽度跨过 300 时才把 `src` 换成绿签；反向跨回时换回红签。冷开解析期只发起红签请求，任何宽图都没有 preload/预取。

2. **解码零位移（≤1 CSS px）。**
   封面 `<img>` 带 `width="20" height="32"`（切换时同步为 80/20）与内联 `aspect-ratio`，外层 `.cover-frame` 按 `data-variant` 声明 `aspect-ratio: 20/32 | 80/20`，CSS `width:100%; height:auto`。首帧布局即保留正确比例盒，图片解码只填充已预留空间，`#articleTitle` 位置不变（测试用 document-start 注入的 rAF 采样逐帧比对，并读 LayoutShift）。

3. **字节预算 ≤16 KiB。**
   两张合成资源正文被精确制作为 4096 与 12288 字节（填充为标准 SVG XML 注释，不影响画面），合计正好 16384。`serve.mjs` / `serve.py` 对 `/assets/*` 发送 `Cache-Control: public, max-age=31536000, immutable` 与 `ETag/Last-Modified`；折回红签时同 URL 命中内存/磁盘缓存或得到 304（空正文），不会再有第二份 4 KiB 正文。测试同时从 CDP `Network.getResponseBody`（按 URL 去重）与服务端访问统计两个口径核算。

4. **真实取景与比例。**
   红签是 20×32 竖幅构图（红底、竖排题字块、朱印），绿签是 80×20 横幅构图（左侧题字块、横向标题条、印）；二者均 `width:100%` 按容器宽展示并保持各自比例，扩张后看到的是“新栏宽对应的取景和比例”，不是同图裁切拉伸。测试用 canvas 读回像素均值与固有尺寸做客观颜色/比例核验，截图供人工复核“题签可读”。

5. **可测试、可对接。**
   暴露 `window.readingWindow`（`setWidth/getState/breakpoint/assets`）与 `cover:variantchange` 事件；控件含 `data-width="240|280|340|380"` 的按钮、`#widthRange`（200–420）、`#foldBack`、`#resizeHandle`，并支持 `?w=` 初宽，便于任何黑盒核验脚本驱动。

### 断点语义

采用 CSS 常见的 `min-width:300px` 语义：**容器宽度 `>= 300` 显示绿签横版，`< 300` 显示红签竖版**。因此边界为 299→红、300→绿、301→绿；公开样例的 240/280/340/380 均远离边界。断点常量在 `app.js` 的 `BREAKPOINT_PX` 与测试中一致。

---

## 四、目录结构

```
workspace/
├── index.html                         # 报刊首页 + 可伸缩阅读窗 + 控制坞（入口）
├── styles.css                         # 报刊样式、容器比例盒、响应式与握柄
├── app.js                             # 容器宽度艺术指导控制器（RO + 单 img 换源 + 预算表）
├── serve.mjs                          # 零依赖 Node 静态服务（缓存/ETag/304，可被测试导入）
├── serve.py                           # 可选 Python 静态服务（带 immutable 缓存头）
├── package.json                       # start / test / test:pw / gen:assets 脚本
├── playwright.config.mjs              # 可选 Playwright 配置
├── assets/
│   ├── cover-red-vertical-20x32.svg   # 红签竖裁，恰好 4096 B
│   └── cover-green-horizontal-80x20.svg # 绿签横跨，恰好 12288 B
├── tests/
│   ├── verify.mjs                     # 主核验：零依赖 CDP 真实浏览器套件（npm test）
│   ├── cover.spec.mjs                 # 可选 Playwright 套件（npm run test:pw）
│   └── artifacts/                     # 运行后生成截图与 verification-report.json
└── tools/
    ├── generate-assets.mjs            # 精确字节尺寸的合成资源生成器（npm run gen:assets）
    └── env-check.cjs                  # 本机浏览器/自动化栈探测（只读）
```

## 五、手动核验清单（约 2 分钟）

1. `node serve.mjs`，打开 `http://127.0.0.1:8000/?w=240`，打开 DevTools → Network，勾选 Preserve log，筛选 `cover-`。
2. 冷开：只有 `cover-red-vertical-20x32.svg` 一条封面请求，Size 约 4 kB（精确 4096 B）；Network 面板顺序中没有绿签。
3. 在 Console 执行 `document.getElementById('articleTitle').getBoundingClientRect().top` 记为 T1；切换 Network 节流/刷新后在图片 decode 前后各读一次（或看 Elements 中 img 的尺寸盒始终为 240×384），差值为 0。
4. 点 **340**：瀑布出现 `cover-green-horizontal-80x20.svg`（12288 B），页面显示绿色横签，img 盒 340×85；点 **380** 为 380×95。
5. 点 **折回原宽**：红签恢复（240×384）；红签请求若再次出现应为 `304` 或 `(memory cache)`，累计封面正文不超过 16 KiB（页面预算表显示 16384 B / 16.0 KiB）。
6. 拖滑块到 299/300 附近观察取景在 300 处切换；用 `npm test` 取得自动化报告与截图。

## 六、环境与边界说明

- 仅使用合成输入与 `localhost/127.0.0.1`；测试不访问任何外部目标，不发起网络安装。
- 无运行时第三方依赖：`npm test` 只使用 Node 内置模块与全局 WebSocket + 本机浏览器；`npm run test:pw` 仅在你已自行安装 Playwright 时可用。
- 若 `npm test` 报“未找到浏览器”：安装 Chrome/Chromium，或 `CHROME_BIN=/path/to/binary npm test`；也可直接用任意浏览器按第五节手动核验。
- 端口默认 8000；被占用时 `node serve.mjs <port>`，或让 `npm test` 自行使用随机端口。
- 资源尺寸按题面标称值精确制作（4096 / 12288）。若运行 `npm run gen:assets` 会以生成器重建等价文件（同样精确到字节）。
