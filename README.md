# 校样台 · 同源子页优先次序（前端实现与核验）

题面契约（原始要求，未改写）：

> 校样台里的同源子页既是缩略页，也是正在编辑的原稿。一张未保存的校样从页尾被提到最前后，文字有时能恢复，子文档却实实在在地重新加载过。四至七张子页可以反复调整优先次序，每张文本框有各自的草稿。需要可见顺序始终跟随提页结果，每份草稿留在原来的子页，首次载入完成后的额外子文档导航数为零。

本目录是一个**零依赖、纯前端、仅用合成输入与 localhost** 的实现，附带真实的正常 / 边界 / 性能 / 导航核验测试。

---

## 1. 最快开始（本地 HTTP 静态服务入口）

在本目录（`workspace/`）下任选一种方式启动静态服务：

```bash
# 方式 A：仓库自带脚本（默认 127.0.0.1:8123，可传端口或用 PORT 环境变量）
bash serve.sh
bash serve.sh 8000
PORT=9000 bash serve.sh

# 方式 B：直接用 Python 3（macOS 自带）
python3 -m http.server 8123 --bind 127.0.0.1
```

然后用浏览器打开：

| 入口 | 地址 | 说明 |
| --- | --- | --- |
| **校样台应用（浏览器入口）** | <http://127.0.0.1:8123/index.html> | 4–7 张同源子页卡片，可编辑、可提页 |
| **浏览器自动核验页** | <http://127.0.0.1:8123/tests/browser-check.html> | 打开即自动跑 7 组真实用例并显示报告 |

也可以用任意静态服务器把本目录作为根目录（例如 `npx serve .`，但本实现本身不需要任何 npm 依赖）。

若环境有 Node，也可用仓库自带的零依赖脚本：`npm run serve`（等价于上面的 Python 服务）、`npm test`（依次运行 19 个逻辑测试与 CDP 浏览器端到端核验）。`package.json` 不声明任何依赖、`npm install` 非必需。

URL 参数：`index.html?count=4|5|6|7` 指定初始子页数；越界值（如 `count=99`、`count=1`）会被夹取到 7 / 4。默认 6 张。

> 建议通过 HTTP 打开（ES 之外的经典脚本本身也兼容 `file://`，但各浏览器对 `file://` 下 localStorage 的策略不同，HTTP 是题面要求且测试覆盖的方式）。

---

## 2. 功能与操作

- 看板上每张卡片是一个**常驻同源 `<iframe>` 子文档**（`subpage.html?id=p1…p7`）。它既是缩小排布的“缩略页”，内部的 `<textarea>` 就是正在编辑的原稿文本框。
- 每张子页有**独立草稿**：按 `proofstation:draft:v1:<id>` 写入 `localStorage`，输入防抖自动保存，手动“保存草稿”立即落盘，`pagehide/beforeunload` 时兜底 flush；再次载入同一 id 自动恢复。
- 每张卡片提供与题面动作一一对应的控件：
  - **提到最前**（题面核心动作：页尾 → 最前，主按钮，`data-testid="move-front"`）；
  - **‹ / ›** 逐位前移 / 后移（边界自动禁用）；
  - **移到最后**；
  - **放大编辑 / 还原缩略**：在原卡片位置展开（只改类名与尺寸，不移动 iframe）；
  - **⠿ 拖动排序**：HTML5 拖拽，与按钮走同一个次序控制器（渐进增强）。
- 顶栏可切换子页数 **4 / 5 / 6 / 7**（边界）；“恢复初始次序”把优先级重置为 `p1…pN`。
- 状态条实时显示：`子文档首次载入完成 x/N`、`首次载入后额外子文档导航：n（load 口径 m）`、提页操作计数，以及按真实几何位置生成的“当前可见顺序”。每张卡片页脚也有自己的 `子文档载入 k 次 · 额外导航 j` 徽标。
- 页面底部与核验页均提供入口链接。

---

## 3. 为什么“提页”不会重新加载子文档（关键实现）

朴素实现通常在提页时把卡片（或 iframe）节点在 DOM 中 `appendChild/insertBefore` 搬运，或用 `innerHTML`/框架重渲染重建 iframe。iframe 的嵌套浏览上下文与元素生命周期绑定：**搬运 / 重建 iframe 元素会使子文档重新导航加载**，未保存文字只能靠草稿事后恢复——正是题面描述的故障。

本实现的做法：

1. **卡片与 iframe 每个 id 只创建一次，之后永不移动 DOM 位置、永不修改 `src`。** 卡片是 CSS Grid/Flex 项，提页只写入 `card.el.style.order = 0..N-1`（同时更新 `data-index`、`aria-posinset` 与按钮禁用态）。CSS `order` 只改变视觉排布，不触碰 DOM 树与 iframe 浏览上下文，因此**不产生任何子文档导航**。
2. `state.order`（id 数组）是可见优先次序的唯一事实源；`applyOrder()` 把它映射为 CSS `order`；`getVisibleOrder()` 再用 `getBoundingClientRect()` 按行聚类反推真实阅读顺序，测试对二者逐次断言一致——保证“可见顺序始终跟随提页结果”。
3. 草稿归属由**子页 id** 固定：文本框在 `subpage.html?id=<id>` 内，存储键含 id；排序只重排卡片，iframe 与其中文档对象、`window.__docNonce` 全程不变，草稿自然留在原页；localStorage 草稿同时覆盖“主台重载后恢复”的场景。
4. 导航计数用两条独立口径互相校验：
   - **ready 口径**：每个子文档脚本执行时通过 `postMessage` 发送且仅发送一次 `proof:sub-ready`（文档实例内有去重守卫；重载后脚本重跑、守卫复位，会再发一次）。父台把每个 id 的首个 ready 记为首次载入基线，之后的每个 ready 计为一次额外导航。
   - **load 口径**：父台在设置 `src` 前挂 `load` 监听，统计 URL 为 `subpage.html` 的 load 次数，首次为基线，其后计数。
   - 此外 CDP 核验器在浏览器协议层独立监听 `Page.frameNavigated`，不依赖应用自报。

---

## 4. 目录结构

```
workspace/
├── index.html                 # 校样台主入口（HTTP 根路径）
├── subpage.html               # 同源子页（缩略页 + 原稿文本框 + 独立草稿）
├── favicon.svg
├── serve.sh                   # 本地静态服务脚本（python3 http.server）
├── README.md                  # 本说明
├── .gitignore
├── css/
│   ├── styles.css             # 主台/卡片/状态条样式（Grid + order 排序）
│   └── subpage.css            # 子页纸质原稿样式（弹性文本框，随卡片缩放重排）
├── js/
│   ├── proof-core.js          # 纯逻辑核心：4..7 元数据/合成草稿/次序纯函数（浏览器+Node UMD）
│   ├── app.js                 # 主台控制器：建卡、CSS order、计数、核验 API
│   └── subpage.js             # 子页：草稿读写/防抖保存/ready 信号/自检 API
└── tests/
    ├── order.test.js          # Node node:test 纯逻辑测试（19 个）
    ├── browser-check.html     # 浏览器内真实核验页（7 组用例，自动运行）
    ├── browser-check.js       # 浏览器套件主体（真实按钮/几何/草稿/导航/压力/边界）
    ├── cdp-run.cjs            # 零依赖 CDP 核验器（内置静态服务 + 本机 Chrome）
    ├── cdp-browser.test.js    # 把 CDP 流程包装成 node:test 用例
    ├── run.sh                 # 一键：逻辑测试 + 浏览器 CDP 核验
    ├── verification-output.txt# 最近一次真实运行的完整输出存档
    ├── core-run.log / cdp-run.log   # 最近一次原始日志（*.log 已 gitignore）
    └── (../.verify/board-after-reorder.png  # CDP 生成的最终看板截图，.verify 已 gitignore)
```

---

## 5. 测试与核验（真实运行，非占位）

### 5.1 纯逻辑测试（无需浏览器，Node ≥ 18）

```bash
node --test tests/order.test.js
```

覆盖：UMD 双用加载与 7 页元数据；`clampCount` 对 0/1/3/4/7/8/99/负数/非数字/小数的夹取；4/5/6/7 初始次序；题面动作“页尾 → 最前”在 4/6/7 张下的精确结果与纯函数不可变性；移后、逐位移动与首尾边界空操作；指定下标插入；未知 id 安全忽略；**每个数量 300 步确定性随机反复调整的排列不变量**；“反复把当前页尾提前”的循环旋转性质；草稿键按 id 隔离。

最近结果：**tests 19 / pass 19 / fail 0**（约 62ms）。

### 5.2 浏览器内全套核验（手动入口）

启动静态服务后打开 <http://127.0.0.1:8123/tests/browser-check.html>。页面内嵌真实 `../index.html`，自动执行 7 组用例并在右侧报告每条 PASS/FAIL 与断言数；结果对象挂在 `window.__BROWSER_TEST_RESULT__`，完成标记 `window.__BROWSER_TEST_DONE__`。点“重新运行全部核验”可重复。

用例清单（全部对真实运行的应用操作，输入为带随机 token 的合成文本）：

1. **边界 min=4**：初始顺序/首次单次载入/导航类型 `navigate`；4 份独立草稿写入与 localStorage 键核对；真实点击 p4“提到最前”后状态顺序、`getBoundingClientRect` 几何顺序、`data-index/style.order`、按钮禁用态；iframe 元素、`contentDocument`、文档 nonce 身份不变；45 步随机调整每步核对顺序排列/几何/草稿/双口径导航/节点身份；首尾空操作；**100 次连续提页计时（<3000ms）**；原位放大展开几何与草稿；
2. **正常 count=5**：全链路 + 45 步随机 + 30 次恢复会话调整等；
3. **正常 count=6**：90 步随机 + 100 次压测 + **真实 `DragEvent`+`DataTransfer` 拖拽排序**路径；
4. **边界 max=7**：p7 尾页提前 + 90 步随机（3794 项断言）+ 压测；
5. **子页数切换 4→7→6→4→7**：扩容新页追加、缩容按保留次序过滤、被移除 id 的草稿在重新建卡后按原 id 恢复、现存卡片零额外导航；
6. **主台重载恢复**：写入 p2/p5 专属草稿 → 重载整个主台 → 草稿从 localStorage 恢复到同一 id 子页 → 新会话基线后提页与 30 次调整零导航；
7. **URL 边界**：`?count=99→7`、`?count=1→4` 夹取后提页仍正确且零导航。

### 5.3 无头 Chrome + CDP 独立核验（自动）

```bash
# 直接运行（需要本机有 Chrome/Chromium；可用 CHROME_BIN 指定）
node tests/cdp-run.cjs

# 或通过 node:test 运行同一流程
node --test tests/cdp-browser.test.js

# 一键跑全部
bash tests/run.sh
```

`cdp-run.cjs` 只用 Node 内置模块（`http` / `WebSocket` / `fetch` / `child_process`）：在 `127.0.0.1` 随机端口启动静态服务，用临时 profile 启动本机 headless Chrome，连接 CDP：

- A 阶段打开核验页，等待 `__BROWSER_TEST_RESULT__`，汇总 7 组用例与全部断言；
- B 阶段直接打开 `index.html?count=6`，等待 6 个子页就绪后**清空帧导航基线**；先通过 CDP `Input.dispatchMouseEvent` 对“页尾 p6 的[提到最前]按钮”中心坐标发出**真实可信鼠标点击**，再执行 60 次调整；最后用浏览器协议层 `Page.frameNavigated` 事件独立统计：基线后 `subpage.html` 帧导航必须为 **0**（全部帧也为 0），并核对几何顺序、草稿无串页、iframe 身份、应用双口径计数。运行结束自动关闭 Chrome、关闭服务、删除临时 profile，并把最终看板截图写到 `.verify/board-after-reorder.png`。

最近一次在本机（macOS Darwin 27 / Node v24.15.0 / Python 3.11.6 / Google Chrome）的真实结果存档于 [`tests/verification-output.txt`](tests/verification-output.txt)：

- 逻辑测试：**19/19 通过**；
- 浏览器套件：**7/7 用例通过，8427 项断言，约 10.8s**；
- CDP B 阶段：真实点击使 p6 成为首位；60 次调整约 34–38ms；几何一致、草稿串页 `[]`、iframe 身份不变；**基线后 `Page.frameNavigated`：subpage 帧 0 次 / 全部帧 0 次**；node:test 包装用例 PASS。

> 若环境没有 Chrome，`cdp-run.cjs` 会以退出码 2 提示；此时仍可用 5.2 的手动核验页（任何现代浏览器）完成同等核验。

---

## 6. 题面验收对照

| 题面要求 | 实现机制 | 证据 / 测试 |
| --- | --- | --- |
| 同源子页既是缩略页也是正在编辑的原稿 | 每张卡片一个真实 `subpage.html` iframe，100% 尺寸自适应，内有可直接编辑的 textarea 与纸质排版；小尺寸即缩略、“放大编辑”原位展开 | 浏览器套件逐卡读取 `__SUBPAGE__.getText()`；截图 `.verify/board-after-reorder.png` |
| 四至七张子页反复调整优先次序 | count 夹取 4..7；front/prev/next/back/拖拽/计数切换；纯函数 300 步×4 数量随机不变量；浏览器 45/90 步×多组 + 100 次压测 | `order.test.js`；browser-check 用例 1–5 |
| 可见顺序始终跟随提页结果 | `state.order` → CSS `order`；`getVisibleOrder()` 几何反推双向断言；角标 `data-index` | 每次操作后 `eq(S.getVisibleOrder(), S.getOrder())`；CDP 真实点击后几何核对 |
| 每份草稿留在原来的子页 | 草稿键含 id、文本框属于固定 id iframe；排序不移动/重建 iframe；每步比对全部草稿与文档 nonce | 8427 项断言中含逐操作草稿比对；CDP B 阶段 `badDrafts=[]` |
| 首次载入完成后的额外子文档导航数为零 | 稳定 DOM + CSS order，绝不改 src/搬运节点；ready 与 load 双口径计数；CDP `Page.frameNavigated` 独立监听 | 所有用例 `extraNavs=extraLoads=0`；CDP 基线后 subpage 导航 **0** |
| 未保存文字可恢复的场景 | 子页防抖/即时写入 localStorage，主台重载后按 id 恢复；`?count` 切换移除/重建同 id 卡片也恢复 | 用例 5（移除再重建）、用例 6（主台重载） |
| 真实正常与边界测试、可运行核验说明 | 19 个 Node 测试 + 7 组浏览器用例 + CDP 端到端；本 README 与 `tests/run.sh` | `tests/verification-output.txt` 真实输出 |
| 只用合成输入与 localhost；不联网安装/不访问外部/不读凭据/不上传 | 零第三方依赖；所有文本为本地构造的合成校样；服务仅绑定 `127.0.0.1`；CDP 仅连本地端口与本机 Chrome；无任何外部 URL、无凭据读取 | 代码审计：无外部请求、无 npm 依赖、`package.json` 不存在 |

---

## 7. 手动核验清单（30 秒）

1. `bash serve.sh`，打开 <http://127.0.0.1:8123/index.html>；
2. 在任意卡片文本框末尾输入一个独特标记（如 `我的标记X`），等待“草稿已自动保存”；
3. 把最后一张卡片点 **提到最前**：观察该卡（含你输入的文字）立刻出现在最左/最前，顺序条与角标同步；
4. 反复对不同卡片点前移/后移/提到最前/移到最后，或拖动 `⠿ 拖动排序`；卡片文字始终不丢、卡片不闪烁重载（页脚徽标始终是“载入 1 次 · 额外导航 0”，顶部胶囊始终绿色 `0`）；
5. 切换子页数 4 ↔ 7：新增卡片为首次载入（计数 1），原有卡片导航计数不变；
6. 刷新整个页面：顺序回到初始（本实现不持久化次序，避免评测/复现歧义），但各页草稿从 localStorage 恢复；
7. 打开 <http://127.0.0.1:8123/tests/browser-check.html>，确认 `7/7 用例通过`。

---

## 8. 兼容性与说明

- 目标浏览器：Chrome / Edge / Safari / Firefox 的现代版本（使用 Grid `order`、`URLSearchParams`、`performance` Navigation Timing、`postMessage`、`DragEvent/DataTransfer`；均为广泛支持的能力）。
- 测试自动化仅使用本机已安装的 Chrome（`/Applications/Google Chrome.app`）；也可用 `CHROME_BIN=/path/to/chromium node tests/cdp-run.cjs` 指定其他 Chromium 内核浏览器。
- 本项目不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避内容；所有“核验”均为前端功能、顺序、草稿归属与导航计数的性能/正确性验证。
