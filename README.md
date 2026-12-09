# 分享组件 · 公开副本导出工作台（题面本地实现 + 自动核验）

本仓库在一个**独立空工作区**中实现飞书题面：一个带「具名插槽 `#meta`」和「无名（默认）插槽」的分享组件工作台。预览只呈现已分发的公开内容；导出的「公开副本」按画面顺序保留两种插槽内容、正确处理分发标题与后备文案，并通过白名单投影确保 32（及 45）个组件的内部草稿不会出现在任何输出文本中。核验器在真实浏览器里对同一张卡片连续 32 次加/移标题，并在增至 45 个组件、交换两种插槽顺序后再重复 32 次，逐拍证明其余 31 / 44 张卡片零移出、零重插、零替换。

题面原文与约束见 [`TASK.md`](./TASK.md)（原样保留，未改写数字与口径）。

> 全部数据均为随题合成的虚构内容；只访问 `127.0.0.1` / `localhost`；零第三方依赖、不联网安装、不上传、不读取凭据。

---

## 1. 浏览器入口（用本地静态服务打开）

需要 Node ≥ 20（仅测试/浏览器 runner 用）与 Python 3（起静态服务；macOS 自带）。**不要直接双击 `index.html` 用 `file://` 打开**——页面使用 ES 模块，`file://` 下会被浏览器拦截。

在本目录启动静态服务：

```bash
# 方式一：npm 脚本（等价于下面的 python 命令）
npm run serve            # 绑定 127.0.0.1:8123

# 方式二：直接用脚本
bash scripts/serve.sh    # 可用 PORT=8124 覆盖

# 方式三：任意静态服务器，根目录指向本仓库
python3 -m http.server 8123 --bind 127.0.0.1
```

然后浏览器打开：

| 入口 | 地址 | 作用 |
| --- | --- | --- |
| **工作台（题面浏览器入口）** | <http://127.0.0.1:8123/index.html> | 32 张分享卡片预览、标题加/移、32↔45 数量切换、插槽顺序交换、实时文本/JSON 公开副本、复制/下载、草稿泄漏扫描、卡片根节点稳定性读数 |
| **自动核验页** | <http://127.0.0.1:8123/verify.html> | 在同源 iframe 中加载真实 `index.html`，自动执行题面两阶段 32+32 场景并给出 PASS/FAIL 报告；也可点「重新运行核验」 |

页面上可手动复现题面操作：在第一张卡片 `share-card-01` 右下角反复点击「加上标题 / 移去标题」，右侧导出面板会在每次点击后立即重算；用顶部 `32 / 45` 切换数量、「交换两种插槽顺序」反转画面顺序。

---

## 2. 自动化测试与核验

### 2.1 纯逻辑测试（Node 内置 test runner，零依赖，最快）

```bash
npm test
# 等价于：
node --test tests/share-model.test.js tests/scenario.test.js tests/perf.test.js
```

本机实测结果（Node v24.15.0）：**24 项全部通过**，覆盖：

- **正常路径**：32/45/1000 张合成卡片生成与编号；默认/交换两种插槽顺序的文本与 JSON 输出；分发标题与后备标题；白名单投影字段集合；旧的有缺陷导出确实会找回全部 32 份草稿（证明泄漏断言有效，而非空断言）。
- **边界条件**：标题为 `null / undefined / '' / 纯空白 / 数字 / 对象` 时回退后备文案；后备文案缺失用内置文案；插槽对象缺失/内容为空；插槽顺序非法、缺项、重复时规范化回退；0 个组件；含 `<img onerror=...>`、`<script>` 的合成文本被当作数据原样保留（DOM 层用 `textContent` 渲染，不执行）；扫描器对真实命中的定位。
- **题面场景（模型级）**：`ShareStore` 真实动作驱动阶段 A（32 卡 × 32 次）与阶段 B（45 卡 + 换序 × 32 次），每步断言导出即时正确、零泄漏，并用「稳定身份记录渲染器」逐拍比对其余 31 / 44 张卡片的根引用、实例 uid、位置与移除事件；另含一个「按索引整体重建」的缺陷渲染器对照，证明度量能抓到 31 张替换。
- **性能与数据最小化**：45 卡连续 64 轮切换 + 每轮双格式导出 + 泄漏扫描（实测约 45 ms，阈值 2000 ms）；1000 卡投影/序列化（实测约 256 ms，阈值 500 ms）；32 次切换后导出体积无历史堆积。

### 2.2 真实浏览器端到端核验（Chrome/Chromium + CDP）

```bash
# 方式一：npm 脚本（自动找本机 Chrome/Chromium/Edge，自动起临时静态服务与调试端口）
npm run verify:browser
# 或
bash scripts/run-browser-verify.sh
# 可用 CHROME_BIN=/path/to/Chrome、PORT 等环境变量覆盖（runner 默认随机空闲端口）

# 方式二：作为 node:test 用例运行（与上面同一 CDP 运行器，断言全部硬性指标）
npm run test:browser
# 或一次跑全部 25 个测试（含浏览器）
npm run test:all
```

运行器（[`scripts/browser-verify.mjs`](./scripts/browser-verify.mjs)）只用 Node ≥ 22 内置的 `fetch` / `WebSocket` 实现极简 CDP 客户端：启动 `python3 -m http.server` → 启动本机 headless Chrome 打开 `verify.html` → 等待页面写入 `window.__VERIFY_RESULT__` → 落盘产物并按 `overallPass` 退出（通过 0 / 失败 1 / 无浏览器 2）。找不到 Chromium 系浏览器时 `tests/browser-e2e.test.js` 显式 **skip**，不会伪造通过。

产物写入 `.verify-out/`（已 gitignore）：

- `browser-verify-result.json`：完整结构化报告（19 项断言、64 个步骤逐条结果、扰动计数、观测事件、耗时）；
- `browser-verify-dom.html`：核验结束时报告页 DOM；
- `browser-verify.png`：核验页截图；
- `browser-console.log`：浏览器控制台与未捕获异常。

**本机实测（macOS，HeadlessChrome/158，x64 经 Rosetta 运行于 Arm）：`npm run test:all` → 25/25 通过；浏览器核验 19/19 断言通过，`overallPass=true`。** 关键数字（摘自 `browser-verify-result.json`）：

| 阶段 | 组件数 | 切换次数 | 导出即时正确 | 其余卡片扰动 | 草稿泄漏命中 | 插槽顺序 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| A | 32 | 32（目标 `share-card-01`，奇加偶移） | 32/32 | **31 张合计 0** | **0** | 具名 → 无名 |
| B | 45 | 32（同一目标） | 32/32 | **44 张合计 0** | **0** | 无名 → 具名（已交换） |

> 报告里的 `phaseMs` / `stepMs` 包含核验器每步一次 `setTimeout(0)` 等待 MutationObserver 投递，且本机同时运行着用户的 Chrome 与 Rosetta 转译，早期步骤有 JIT/调度预热噪声（稳态每步 7–60 ms）。应用自身的点击→渲染→双格式导出开销由 2.1 的性能测试度量（45 卡 64 轮约 45 ms）。

也可以直接用普通浏览器打开 `verify.html`（先按第 1 节起服务），页面会自动运行并把逐步骤日志与 JSON 报告渲染在右侧，顶部出现绿色 `核验结论：PASS` 横幅；该页同样可在人工打开的预览保持打开状态下观察。

### 2.3 语法自检

```bash
npm run check
```

---

## 3. 核验是如何保证「计数为零」可信的

`src/verify.js` 不调用产品页自带的稳定性读数，而是在 **iframe 内真实的 `index.html`** 上另装一套独立观测，并做三重交叉计数：

1. **节点身份比对**：每个测量窗口开始时，为「除目标外的全部卡片」记录根元素引用、`data-instance-uid` 与在 `#previewList` 中的子节点序号；每次点击后逐张比对——引用变化计 `referenceChanged`，不在文档/父列表中计 `disconnectedOrDetached`，序号变化计 `indexChanged`。
2. **独立 MutationObserver**：以 `{ childList: true, subtree: true }` 观察预览列表，仅把 added/removed 中带 `data-card-id` 的**卡片根节点**计入 `rootAddedOther / rootRemovedOther`（标题文本节点变化、阶段 B 插槽节点在卡片内部的移动都不会被误计为卡片级扰动）。
3. **应用内 monitor 交叉留痕**：`StabilityMonitor`（`src/stability-monitor.js`）在产品页内只监听列表直接子节点，其事件数组在报告中一并导出供对照；界面上的绿色药丸「卡片根节点移出/替换：0」是同一事实的可视化。

测量窗口在「场景建立（点 32/45、交换顺序）完成并等待观测投递」之后才开始；阶段 B 的基线是在**增至 45 且换序完成之后**拍摄的，因此新增的 13 张卡片与换序时插槽节点的移动都不计入 44 张的 32 次更新窗口。报告还额外验证：32→45 扩容时原有 32 个根引用不变、新卡片接在尾部；换序时全部 45 个卡片根引用与位置不变；每张卡片的插槽 DOM 顺序与 `getBoundingClientRect().top` 几何顺序都等于设定顺序。

为证明这套度量本身不是「永远通过」，`tests/scenario.test.js` 里有一个按索引整体重建列表的缺陷渲染器对照，断言它会被同一口径抓到 **31 张替换**；`tests/helpers/legacy-export.js` 则模拟旧版整体序列化导出，断言 32 份草稿全部可被找回——即修复前的缺陷与修复后的性质都有真实测试锚定。

---

## 4. 实现要点（需求 → 代码映射）

| 题面要求 | 实现位置 |
| --- | --- |
| 预览只显示分发到标题/插槽的内容，不显示内部草稿 | [`index.html`](./index.html) + [`src/share-renderer.js`](./src/share-renderer.js)：只渲染 `title/fallbackTitle` 与两个插槽；`draft/internalNote` 从不进入 DOM |
| 导出公开副本、按画面顺序保留具名/无名插槽 | [`src/share-model.js`](./src/share-model.js) 的 `projectPublicCard / buildPublicCopy / renderPublicText / renderPublicJSON`；`slotOrder` 规范化与交换 |
| 有标题显示分发标题；省略保留后备文案 | `hasDistributedTitle`（null/空串/纯空白均视为省略）→ `titleSource: distributed/fallback`；渲染器同步标题文案与徽标 |
| 未分发草稿不得出现在任何输出文本 | 白名单投影（返回对象只有 `id/title/titleSource/slots`）；`findDraftLeaks` 对文本、JSON、iframe 页面文本逐卡片扫描草稿全文/`DRAFT_SECRET_nn`/`INTERNAL_NOTE_nn`；复制、下载均复用同一序列化函数 |
| 32 次切换后导出立即反映当前内容 | Store 动作同步发订阅 → 渲染器定向更新 + 导出同步重算；核验器每次真实点击后立刻读取可见 `<pre>` 并与 `store.exportText()` 及 JSON 解析结果比对 |
| 其余 31/44 张零移出、零插入、零替换 | [`src/share-renderer.js`](./src/share-renderer.js)：`Map<id, root>` 持久根节点、绝不 `innerHTML` 全量重绘；`setTextIfChanged` 无变化不写 DOM；换序只 `appendChild` 移动已有插槽节点；列表事件委托 |
| 增至 45、交换两插槽顺序后复测 | [`src/store.js`](./src/store.js) `setCount`（尾部追加/裁剪，旧引用不变）、`swapSlotOrder`；[`src/verify.js`](./src/verify.js) 阶段 B |
| 性能与数据最小化验证 | [`tests/perf.test.js`](./tests/perf.test.js)、[`tests/share-model.test.js`](./tests/share-model.test.js) |

### 可供自动化评审调用的接口

`index.html` 加载后在 iframe/页面 `window.ShareStudio` 上暴露（冻结对象）：

```js
window.ShareStudio.store            // ShareStore：cards / slotOrder / targetId
window.ShareStudio.renderer         // PreviewRenderer：roots(Map id->Element)、getSlotDomOrder(id)
window.ShareStudio.monitor         // StabilityMonitor：events / removalCount()
window.ShareStudio.getExportText()  // 当前公开副本纯文本
window.ShareStudio.getExportJSON()  // 当前公开副本 JSON
window.ShareStudio.getVisibleExportText() // 导出面板当前可见文本
window.ShareStudio.setFormat('text' | 'json')
window.ShareStudio.refreshExport()
```

常用动作：`ShareStudio.store.toggleTitle('share-card-01')`、`setCount(45)`、`swapSlotOrder()`、`resetScenario()`。核验页自身的最终结论在父页面 `window.__VERIFY_RESULT__`（含 `overallPass` 与全部明细），并把 `<html data-verify="pass|fail">` 与 `#verdict[data-verdict]` 同步写入 DOM，便于任何浏览器自动化读取。

---

## 5. 目录结构

```
index.html                  浏览器入口：工作台页面
verify.html                 题面场景自动核验页（iframe 驱动真实 index.html）
styles.css                  工作台与核验页样式（无外部资源）
TASK.md                     题面原文（原样保留）
package.json                测试/服务/核验脚本（零运行时依赖）
src/
  share-model.js            纯逻辑：合成数据、白名单投影、文本/JSON 导出、泄漏扫描
  store.js                  状态容器：32/45 数量、标题切换、插槽顺序、导出
  share-renderer.js         稳定身份 DOM 渲染器（定向更新、持久卡片根）
  stability-monitor.js      卡片根节点 MutationObserver 计数
  app.js                    index.html 装配与控件/复制/下载
  verify.js                 verify.html 的两阶段 32+32 场景执行器与报告
scripts/
  serve.sh                  启动 127.0.0.1 静态服务
  run-browser-verify.sh     浏览器核验入口（转调 browser-verify.mjs）
  browser-verify.mjs        零依赖 CDP 运行器（启服务+Chrome+等结果+落产物）
tests/
  share-model.test.js       正常 + 边界 + 泄漏/投影测试（15 项）
  scenario.test.js          32/45 题面场景的模型级稳定性测试（5 项）
  perf.test.js              性能与数据最小化测试（4 项）
  browser-e2e.test.js       真实 Chrome 端到端断言（无浏览器时 skip）
  helpers/legacy-export.js  旧缺陷导出夹具（证明测试能抓到原泄漏）
.verify-out/                最近一次浏览器核验的真实产物（gitignore，可删）
```

---

## 6. 说明与边界

- 本实现是**本地前端功能、性能与防御性数据最小化**验证：不包含、也未测试任何漏洞利用、过滤绕过、入侵或规避；不探测任何外部站点。
- 复制到剪贴板优先用 `navigator.clipboard`（localhost 属安全上下文），不可用时回退 `document.execCommand('copy')`；下载通过 `Blob` + 临时 `<a download>` 完成，均不发起网络请求。
- 若 8123 端口被占用，可 `PORT=8124 bash scripts/serve.sh` 后访问对应端口；CDP 核验器每次使用随机空闲端口，不依赖固定端口。
- 若本机没有 Chromium 系浏览器，`npm run test:browser` 会跳过；在任意现代浏览器中打开 `verify.html` 仍可得到完整人工/自动核验。
- 想重新生成 `.verify-out/` 证据：`npm run verify:browser`（约 10–20 秒，取决于机器与 Chrome 启动）。
