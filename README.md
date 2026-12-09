# MathML 多注释 → 公开节选（本地前端实现 + 真实测试）

本题在独立空工作区中实现飞书原始题面：**教材从带多份注释的 MathML 生成公开节选**。
全部输入为随题合成数据（分式分子仅 `1/2/3`、分母恒为 `4`），全部功能与测试只在本机
（`127.0.0.1` / `localhost`）完成；**零运行时依赖、不联网安装、不访问外部站点、不读取凭据**。

## 1. 题面要求与实现对照

| 题面要求 | 实现方式与证据 |
| --- | --- |
| 每式带排版读法（如 `1/4`）、纯文本读法（如 `1 of 4`）、内部校勘备注 | `src/samples.js` 合成 7 类样例；每式一条 `<mfrac>` + 3 条 `<annotation>`（`data-role`/`encoding` 双重标识），内部备注带唯一金丝雀标记 |
| 选择一种读法导出 | `exportExcerpt(xml, { mode: 'typographic' \| 'plain' })`，UI 分段切换，默认排版读法 |
| 导出后浏览器仍真正排出分子、分母 | 输出保留干净的 `<math><mfrac><mn>分子</mn><mn>4</mn></mfrac></math>`；Chrome 实测每个 `mn` 包围盒非零且分子在分母之上（`checkLiveDocument` 几何断言） |
| 逐式读取关联替代说明只得到所选读法 | 每个 `<math>` 仅用 `aria-describedby` 指向一个共享说明 `<p>`；说明文本**逐式取自该式自己的所选读法注释**，绝不按分子套模板。DOM 解析与 CDP 无障碍树（AX）双重验证 |
| 文档源码不出现内部校勘字样 | 输出删除全部 `annotation/semantics`；对 `校勘`、`内部校勘备注`、`INTERNAL-COLLATION`、金丝雀前缀等做源码扫描；UI 徽标、Node 测试、浏览器序列化扫描三处一致为 0 命中 |
| 24/37 式混排，整页最多 3 份独立替代说明 | 按“所选读法原文”全局去重，注册表只生成不同读法数量的说明节点；24/37 混排两种模式均恰为 **3 份**（`1/4、2/4、3/4` 或 `1 of 4、2 of 4、3 of 4`），引用计数之和等于公式数 |
| 调换首次出现的分子和读法，每式仍指回正确说明 | 提供 3 种调换回归样例：①首式分子槽与排版读法槽值互换（故意不一致）；②首式注释与 mfrac 顺序整体打乱；③首两式读法跨式互换。关联基于每式自带注释与去重键，不依赖序号/位置/分子模板 |
| 正常 + 边界条件真实测试 | 36 项 Node 测试（29 项转换/核验 + 7 项静态服务）；真实 Chrome（CDP）10 个场景 ×（11 结构 + 5 DOM/排版）+ 4 个 AX 探针 + 11 项工作台点击冒烟 |

## 2. 快速开始（浏览器入口）

需要 Node.js ≥ 20（开发机实测 Node v24.15.0）或 Python 3（任选其一），以及任意现代浏览器
（自动化核验使用本机 Google Chrome 158；Safari / Edge / Firefox 现代版本同样支持原生 MathML）。

```bash
# 方式 A：零依赖 Node 静态服务（推荐，MIME 已配置 .mjs）
npm run serve
# 然后打开 http://127.0.0.1:8123/

# 方式 B：Python 标准库
bash scripts/serve.sh            # 默认 8123，可传端口：bash scripts/serve.sh 8200
# 或：python3 -m http.server 8123 --bind 127.0.0.1
```

浏览器入口：

- **工作台（主入口）**：<http://127.0.0.1:8123/> —— 选择 7 种合成样例之一、切换两种读法，
  实时查看：总判定、结构/源码核验、真实 iframe 排版预览、逐式关联对照表、导出源码与泄露徽标；
  支持「下载导出 HTML」「新标签打开」「复制源码」。
- **完整浏览器测试页**：<http://127.0.0.1:8123/tests/browser-tests.html> —— 自动运行全部场景并渲染明细。
- **生成的静态导出稿**（运行 `npm run demo` 后）：`dist/excerpt-mixed-24-typographic.html` 等，
  可直接用浏览器打开，也可经服务访问 <http://127.0.0.1:8123/dist/>。

> 注意：ES 模块在 `file://` 下会被浏览器 CORS 策略拦截，请始终通过上述 HTTP 静态服务打开。
> 服务只绑定 `127.0.0.1`，且静态处理器含路径穿越防护。

## 3. 目录结构

```
index.html                  浏览器工作台入口
styles.css                  工作台与核验报告样式
src/
  xml-lite.js               零依赖 XML 子集解析器 + 转义工具（Node/浏览器同一份）
  samples.js                随题合成 MathML 样例与 ground truth（24/37、调换、边界）
  exporter.js               核心转换：分类注释 → 逐式提取 → 读法去重注册表 → 导出 HTML
  verify.js                 共用核验：checkExport（结构/源码）+ checkLiveDocument（DOM/几何）
  app.js                    工作台交互
tests/
  exporter.test.mjs         node:test 核心套件（29 项，正常/边界/调换/转义/性能）
  server.test.mjs           node:test 静态服务套件（7 项，HTTP 入口/MIME/穿越防护）
  browser-tests.html        浏览器内核验页
  browser-tests.js          浏览器套件（iframe 真实文档 + 几何 + AX 探针布置）
  browser-check.mjs         零依赖 CDP 运行器：启动本机 Chrome、驱动测试页与入口冒烟、读 AX 树
scripts/
  serve.mjs                 零依赖静态服务器（也可作为模块导出 startServer）
  serve.sh                  Python3 静态服务包装
  generate-demo.mjs         生成 dist/ 演示产物与 report.json
package.json                脚本（无 dependencies）
dist/                       `npm run demo` 产物（gitignore，可重新生成）
```

## 4. 核心设计说明

### 4.1 注释分类与逐式关联

`classifyAnnotation` 按优先级判定每条 `<annotation>`：

1. `data-role`（`reading-typographic` / `reading-plain` / `internal-collation`）；
2. `encoding` 关键字（`typographic` / `plain` / `internal|collation|校勘`）；
3. 内容形状兜底（`1/4` → 排版读法；`1 of 4` → 纯文本读法；内部标记词 → 内部备注）。

因此注释顺序被打乱、属性写法变化都不影响关联。每式的替代说明文本**直接取该式选中注释的
`textContent`**，注册表以该原文为键去重并分配稳定 id（`pex-desc-t-1`、`pex-desc-p-2`…），
`<math aria-describedby="...">` 指向对应节点。即使首式分子与读法被故意调换造成内容不一致，
渲染的 mfrac 仍如实保留分子槽内容，而说明仍指向该式自带读法 —— 两条通道各自正确。

### 4.2 最多 3 份独立替代说明

题面域内分子只有 `1/2/3`、分母恒为 `4`，每种模式的读法字符串至多 3 种。注册表按读法原文去重：

- 24 混排（确定性 LCG 分布，前 3 式强制 1/2/3）：排版引用计数如 `4+10+10=24`；
- 37 混排：恰 3 份；
- 37 道同分子 `=2`：仅 1 份、37 个 math 共享；
- 值槽互换的回归样例人为产生第 4 种读法（首式读法变成 `1`），此时核验按“不同读法数”断言，
  而题面要求的 ≤3 严格成立于 24/37 正常混排样例（测试中以 `capDescriptions: 3` 锁定）。

说明节点使用视觉裁剪（clip）而非 `hidden`/`display:none`，保证 `aria-describedby` 解析与
无障碍树可读；不使用逐式 `aria-label`，避免产生 24/37 份额外替代文本。

### 4.3 数据最小化与防御性输出

- 导出文档只包含：干净的 `mfrac` 分式、共享说明节点、最小版面样式与中性说明文字；
  **不输出任何 annotation/semantics、内部备注、未选读法**。
- 生成的文本与属性一律经 `escapeText/escapeAttr`；说明 id 由注册表生成而非来自输入，
  读法中的引号/尖括号不会破坏属性或注入标记（有专门测试）。
- 样例序列化时同样转义，使“标记型备注”以合法 XML 实体存在，解析后仍只在内存中、绝不落盘。
- 静态服务防路径穿越；CDP 运行器只访问临时随机端口的 `127.0.0.1`。

## 5. 运行测试与核验

### 5.1 Node 套件（无需浏览器、无需安装依赖）

```bash
npm test
# 等价于：node --test tests/*.test.mjs
#   tests/exporter.test.mjs —— 转换与核验核心（29 项）
#   tests/server.test.mjs   —— 本地静态服务（7 项：入口/MIME/索引/穿越防护/404）
```

实测结果（Node v24.15.0，macOS Darwin 27）：**tests 36 / pass 36 / fail 0**
（其中核心套件单独运行 `node --test tests/exporter.test.mjs` 为 29/29）。覆盖：

- 7 个合成样例的题面域约束（24/37 计数、分子∈{1,2,3}、分母=4、三种注释齐备、源含内部字样）；
- 24/37 × 两种模式：11 项结构核验全过、说明恰 3 份、计数守恒；
- 跨模式不混存另一种读法（规范样例的整源码子串断言）、内部标记/金丝雀 0 泄漏；
- 三种调换扰动的逐式 ground-truth 关联；纯文本槽位的独立互换；
- 边界：单式（1 份）、37 同分子（1 份）、缺所选读法（报错且不生成引用）、无 mfrac（跳过计数）、
  畸形 XML 抛错、标记型内容转义/丢弃；
- 性能：37 式导出+核验 < 250ms，20 次平均 < 50ms（实测浏览器内平均约 13–20ms）。

### 5.2 真实浏览器套件（Chrome CDP，零 npm 依赖）

```bash
npm run test:browser
# 或：node tests/browser-check.mjs
# 自定义浏览器：CHROME_BIN=/path/to/Chrome node tests/browser-check.mjs
```

运行器会：启动 `scripts/serve.mjs` 随机端口 → 启动本机 Chrome（headless=new、独立临时 profile、
`--remote-debugging-port=0`，通过 `DevToolsActivePort` 与内置 WebSocket 直连 CDP）→
打开 `tests/browser-tests.html` 轮询结果 → 采集 `Runtime.exceptionThrown` →
用 `Accessibility.getFullAXTree` 核对 AX 描述 → 再开 `index.html` 做 11 项真实点击冒烟。

最近一次实测（Google Chrome 158.0.0.0 Headless，2026-12-09）全部通过：

```
✓ 10 个场景：结构 11/11、浏览器 DOM/排版 5/5（含 24/37、三种调换、单式、37 同分子）
✓ CDP AX 探针：f001「1/4」f002「2/4」f003「3/4」f004「2/4」AX 描述均含所选读法
✓ index.html 入口冒烟 11/11：初始 mixed-24/排版 为 24 行、iframe 内 math=24、共享说明 alt=3；
  切纯文本首式「1 of 4」且源码无「1/4」；切 37 式仍 alt=3；
  切调换样例首式读法「1」且全表 pill ✓、源码无校勘字样
页面异常：无；运行器退出码 0
```

也可以人工打开 <http://127.0.0.1:8123/tests/browser-tests.html> 查看逐项明细
（每个场景的导出稿都在独立 iframe 中真实渲染）。

运行器还会在初始「24 式 + 排版读法、总判定全绿」状态下截取整页工作台图到
`dist/app-workbench.png`（该文件为运行产物，不入库；截图中可直观看到预览区的真实上下分式、
逐式关联表与源码洁净徽标）。

### 5.3 生成静态产物

```bash
npm run demo
# 生成 dist/excerpt-*.html（10 个文件）与 dist/report.json
```

实测 10 个产物全部 `11/11` 结构核验通过；对 `dist/` 全目录扫描
`校勘|CANARY-COLLATION|internal-collation|annotation|semantics` **0 匹配**。

### 5.4 人工核验清单（建议评审按此点一遍）

1. `npm run serve` 后打开 <http://127.0.0.1:8123/>，默认 24 式 + 排版读法：总判定绿色；
   预览中每个分式都是上下排列的真实 MathML；
2. 切到「纯文本读法」：表格第 1 式读法变为 `1 of 4`，预览分式不变；源码区搜索 `校勘` 无结果；
3. 选「37 道分式混排」：对照表 37 行，核验面板「独立替代说明不超过 3 份」实际为 3；
4. 选「调换首式分子与读法」：首行读法显示 `1`、DOM 解析 pill 为 `✓ 解析为「1」`，总判定仍绿；
5. 打开 `tests/browser-tests.html`，所有折叠场景均为 ✓；
6. `npm test` 与 `npm run test:browser` 均以退出码 0 结束。

## 6. 环境与边界说明

- 仅使用 Node 内置模块（`node:test`、`node:http`、`node:fs`、全局 `WebSocket/fetch`）与浏览器原生
  API（DOMParser、MathML、ARIA）；`package.json` 无 `dependencies`，不需要 `npm install`。
- 浏览器自动化优先查找 macOS 标准路径的 Google Chrome，其次 Chromium/Edge 与 Linux 常见路径，
  可用 `CHROME_BIN` 覆盖；找不到时运行器以退出码 2 给出明确提示，不尝试下载任何浏览器。
- 所有样例、备注、编号、金丝雀标记均为虚构合成数据；不包含真实教材内容、个人信息或凭据。
- 本项目只做本地前端功能、性能与防御性数据最小化验证；不包含、也不测试任何漏洞利用、
  过滤绕过、入侵或规避技术。测试中的“标记型内容”仅用于验证输出转义与备注移除。
