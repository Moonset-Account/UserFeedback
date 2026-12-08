# 飞书分享组件 · 插槽顺序与草稿数据最小化本地验证台

本工作区在**独立空工作区**中实现飞书原始题面，不改写题目。全部输入为随题合成的虚构数据，
只访问 `127.0.0.1` / `localhost`，**不联网安装依赖、不访问外部目标、不读取凭据、不上传任何数据**。
技术栈为零依赖原生 HTML + ES 模块 + 原生 CSS；测试为零依赖 Node 断言套件，并可在真实浏览器中执行同一份断言。

---

## 1. 原始题面（逐字保留）

> 分享组件预览时，实际呈现的具名插槽和无名插槽都要保持顺序。已分发内容应取代后备文案，未分发的内部草稿必须在公开副本中消失。32个组件交替提供或省略标题，既要保留合法后备标题，也不得把隐藏草稿写入任何输出文本；交换插槽顺序后同样验收。屏幕只显示已分发内容，导出的32个组件里却都能找回草稿标记。

配套作业约束（题面之外的执行要求）：

> 只在本题独立空工作区实现飞书原始题面，不改写题目。提供可用本地 HTTP 静态服务打开的浏览器入口、真实的正常和边界条件测试、运行与核验说明。只用合成输入与 localhost；不联网安装、不访问外部目标、不读取凭据、不上传、不编造测试。只做本地前端功能、性能与防御性数据最小化验证；源码映射仅限随题合成样例，不探测外部站点，禁止实现或测试漏洞利用、过滤绕过、入侵与规避。

---

## 2. 题面要求 → 实现位置 → 测试对照

| 题面验收点 | 实现 | 自动断言（`tests/suite.mjs`） |
| --- | --- | --- |
| 具名插槽 `title` 与无名插槽 `default` 保持顺序 | `src/slot-engine.js` 的 `normalizeLayout / resolveCard / renderCardHtml` 按出口顺序渲染，每张卡片输出 `data-slot` 序列 | “正常渲染…插槽序列都是 title→default” |
| 已分发内容取代后备文案 | `resolveTitle / resolveDefault`：非空白分发内容优先，后备文案不输出；标题块来源标记 `data-title-source="distributed"` | “具名标题（已分发）：分发内容取代后备文案，后备标题不重复出现”“无名插槽…已分发正文” |
| 未分发内部草稿在公开副本消失 | 渲染层只读取 `distributed` 与 `fallback`，从不读取 `internalDraft` 正文；`findDraftLeaks` 扫描 | “隐私（屏幕渲染）…不含草稿正文/密令/私有句，也不含标记/ref” |
| 32 个组件交替提供/省略标题 | `src/data.js`：编号奇数 16 个分发标题，偶数 16 个 `title: null` | “交替标题：16 个分发、16 个省略” |
| 保留合法后备标题 | 省略标题时渲染模板 `fallback.title`，徽标“合法后备标题”，`data-title-source="fallback"` | “具名标题（省略）：保留合法后备标题并标记 fallback” |
| 不得把隐藏草稿写入任何输出文本 | 导出记录仅保留 `draftMarker/draftReference`；草稿正文三要素（text/secret/privateSentence）被扫描 | “导出最小化…JSON 文本均不含任何隐藏草稿正文”；Node 磁盘核验逐个读文件 |
| 交换插槽顺序后同样验收 | 布局 `template=title→default` / `swapped=default→title`；页面按钮真实切换；导出按当前布局生成 | “交换插槽顺序…序列变为 default→title，内容与来源全部保持正确”“交换顺序后导出同样验收”；浏览器 `autotest` 真实点击交换 |
| 屏幕只显示已分发内容 | 预览 DOM 由公开渲染函数生成；页面自检对 `#preview-grid.textContent` 与 `document.body.textContent` 做含标记的泄漏扫描 | 浏览器 `index.html?autotest=1` 的真实 DOM 断言 |
| 导出的 32 个组件都能找回草稿标记 | `src/export.js` 生成 32 条记录，每条含 `draftMarker`（`DRAFT-MARKER-01`…`32`）与归档 HTML 注释 `<!-- draft-marker:... -->`；CLI 写 32 个文件 | “导出…每条都保留唯一草稿标记”“导出可找回：32 个标记字符串都能检索到”；Node 逐文件磁盘核验 |

**设计说明（数据最小化）**：草稿“正文”与草稿“标记”被严格区分。标记是不含正文的稳定追踪符
（`DRAFT-MARKER-NN` 与 `internal-drafts/share-NN` 引用），只进入导出副本（JSON 字段 + 导出归档 HTML 注释），
不进入屏幕渲染 HTML；草稿正文（合成句子、唯一密令 `DRAFT_SECRET_NN_*`、私有句）既不进入屏幕也不进入任何导出文本。

---

## 3. 目录结构

```
workspace/
├── index.html                 # 浏览器入口（预览台 + 实时核验面板）
├── serve.sh                   # 一键启动 python3 静态服务（默认 127.0.0.1:8123）
├── package.json               # 零依赖；npm test / npm run export / npm run verify
├── README.md                  # 本文件
├── .gitignore
├── src/
│   ├── data.js                # 32 个合成组件（交替标题、公开插槽内容、后备文案、内部草稿+标记）
│   ├── slot-engine.js         # 纯函数插槽解析/顺序渲染/HTML 转义/泄漏扫描/计时
│   ├── export.js               # 公开导出 bundle/记录构造（保留标记、剔除草稿正文）
│   ├── app.js                 # 页面接线：渲染、交换、导出下载、自检面板、?autotest=1
│   └── styles.css             # 本地样式（无外部资源）
├── tests/
│   ├── suite.mjs              # 共享验收套件（环境无关，Node 与浏览器同一份断言，19 用例）
│   ├── core.test.mjs          # node:test 适配器（node --test 复用同一套件）
│   ├── browser.html           # 浏览器内自检页入口
│   └── browser-run.js         # 浏览器自检页执行器，写入 BROWSER_SUITE_RESULT
├── scripts/
│   ├── run-tests.mjs         # Node 运行器：套件 + 重新导出 + exports/ 磁盘核验 + 入口完整性
│   ├── export.mjs             # 生成 exports/（2 个 bundle + 32 个组件 JSON + MANIFEST）
│   └── verify.sh              # 一键端到端核验（Node→静态服务→HTTP→Chrome headless→截图）
├── exports/                   # 由 npm run export / npm test 生成的公开副本产物
│   ├── share-components.export.json          # 模板顺序 bundle（32 条）
│   ├── share-components.swapped.export.json  # 交换顺序 bundle（32 条）
│   ├── MANIFEST.json
│   └── components/share-01.json … share-32.json
└── verification/
    ├── logs/                  # verify.sh 的真实运行日志（node-tests.log、*.dom.html 等）
    └── screenshots/           # preview.png、browser-tests.png
```

---

## 4. 打开浏览器入口（本地 HTTP 静态服务）

> ES 模块在 `file://` 下会被浏览器同源策略拦截，请务必经 HTTP 访问。

方式 A（推荐，仓库自带脚本）：

```bash
cd <本工作区目录>
bash serve.sh 8123
# 或：npm run serve -- 8123
```

方式 B（任意静态服务器，例如 Python 3）：

```bash
cd <本工作区目录>
python3 -m http.server 8123 --bind 127.0.0.1
```

然后浏览器打开：

- 预览台：<http://127.0.0.1:8123/index.html>
- 浏览器内全套断言：<http://127.0.0.1:8123/tests/browser.html>

页面操作：

1. 顶部可见“当前插槽顺序”胶囊与 **交换插槽顺序** 按钮：点击后 32 张卡片在
   `标题→正文` 与 `正文→标题` 两种出口顺序间切换，自检面板即时重算。
2. **导出 32 个组件（公开副本 JSON）** 按钮：按当前布局下载
   `share-components.export.json`（交换后为 `share-components.swapped.export.json`），
   每条记录含 `draftMarker`，且不含草稿正文。
3. 顶部绿色/红色核验面板可展开查看全部断言明细；`?autotest=1`（即
   <http://127.0.0.1:8123/index.html?autotest=1>）会自动执行真实点击端到端场景，
   成功时页面隐藏标记变为 `AUTOTEST_RESULT: PASS（N 项端到端检查）`、标题变为 `AUTOTEST PASS`。

控制台稳定 API（供核验脚本/人工调试）：

```js
window.SharePreview.getState()          // { layout, lastExportCount }
window.SharePreview.getLastExport()     // 最近一次构造/点击导出的 bundle 对象
window.SharePreview.swapLayout()        // 真实点击交换按钮
window.SharePreview.buildExport()       // 构造当前布局 bundle
window.SharePreview.runSuite()          // 运行共享套件，返回 { total, passed, failed, results }
```

---

## 5. 运行测试与核验（三种层级，全部离线）

### 5.1 Node 单元/契约测试 + 导出物磁盘核验（主测试）

```bash
cd <本工作区目录>
node scripts/run-tests.mjs
# 或（package.json 已声明 type: module，零依赖）：
npm test
```

该命令会：

1. 执行 `tests/suite.mjs` 的 19 个用例（正常 + 边界 + 顺序 + 隐私 + 导出 + 性能）；
2. 重新生成 `exports/` 全部产物；
3. 直接读盘核验：`exports/components/share-01.json … share-32.json` 每个文件
   **包含对应 `DRAFT-MARKER-NN` 与 ref**，且**不含**草稿全文/密令/私有句；两个 bundle 与
   `MANIFEST.json` 同样核验；
4. 核验 `index.html`、各模块、`serve.sh`、本 README 等入口文件齐全。

退出码：全部通过为 `0`，否则为 `1`。

也可以用 Node 标准测试运行器执行同一套断言（Node 18+）：

```bash
node --test tests/core.test.mjs   # 或 npm run test:unit
```

单独生成导出产物：

```bash
node scripts/export.mjs   # 或 npm run export
```

### 5.2 真实浏览器内执行同一份套件

启动静态服务后打开 <http://127.0.0.1:8123/tests/browser.html>：
页面横幅显示 `BROWSER_SUITE_RESULT: PASS（19/19 项）`，下方 `<pre>` 列出每条 PASS/FAIL 与性能耗时。

### 5.3 一键端到端核验（Node + HTTP + Chrome headless + 截图）

```bash
bash scripts/verify.sh
# 可选：VERIFY_PORT=8124 bash scripts/verify.sh
```

脚本自动：选择 Node（优先 `~/.nvm` 下的现代 Node，其次 PATH）→ 跑 5.1 →
在 Node ≥ 18 时追加 `node --test tests/core.test.mjs` →
启动 `python3 -m http.server` → 对 13 个资源做 HTTP 200 检查 →
用本机 Chrome/Chromium/Edge 的 headless 模式 `--dump-dom` 运行
`tests/browser.html` 与 `index.html?autotest=1` 并 grep 结果标记 →
输出截图到 `verification/screenshots/`、完整日志到 `verification/logs/`。
汇总行为 `核验汇总：N 步通过，0 步失败` 且 `结果：VERIFY ALL PASSED`，退出码 0。

> 浏览器仅以 headless 方式访问 `127.0.0.1`；脚本不访问任何外部站点。
> 若机器没有浏览器，步骤 5.3 的浏览器部分会跳过并明确提示，Node 套件仍完整执行。

手动 headless 核验（也可直接复制）：

```bash
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
"$CHROME" --headless=new --disable-gpu --no-sandbox --virtual-time-budget=10000 \
  --dump-dom http://127.0.0.1:8123/tests/browser.html | grep -o 'BROWSER_SUITE_RESULT: PASS[^<]*'
"$CHROME" --headless=new --disable-gpu --no-sandbox --virtual-time-budget=10000 \
  --dump-dom 'http://127.0.0.1:8123/index.html?autotest=1' | grep -o 'AUTOTEST_RESULT: PASS[^<]*'
```

---

## 6. 测试覆盖清单（真实断言，非占位）

`tests/suite.mjs` 共 19 个用例，覆盖：

**正常路径**

1. 数据规模：恰好 32 个组件；id / marker / 密令唯一；编号与标记形态正确。
2. 交替标题：16 个奇数编号分发标题、16 个偶数编号省略（`title === null`）。
3. 模板顺序渲染：32 张卡片，每张 `data-slot` 序列为 `title→default`，标题出口位置早于正文。
4. 已分发标题取代后备：标题块含分发文本，且整张卡片 HTML **不含**后备标题串。
5. 省略标题保留合法后备：标题块含 `fallback.title`，来源标记 `fallback`，徽标存在。
6. 无名插槽：32 张卡片均含全部已分发正文段落，来源 `distributed`。
7. 顺序与分发先后无关：反序构造数据（键序/赋值顺序相反）输出逐字节一致。
8. 交换布局：序列 `default→title`，位置反转，标题/正文内容与来源标记全部不变；布局名/数组/缺省解析正确。

**防御性数据最小化**

9. 屏幕 HTML（两种布局、逐卡 + 整网格）对草稿正文、密令、私有句、marker、ref 零命中。
10. 导出 bundle 32 条；标记集合与数据集完全相等；每条 `dataMinimization` 标志正确；归档注释含 marker。
11. bundle JSON 与每条记录 JSON 均不含草稿三要素。
12. 32 个 marker 与 ref 在导出 JSON 原文中全部可检索。
13. 交换布局导出同样满足 32 标记齐全、草稿零泄漏、`slotOrder=['default','title']`。
14. 导出记录的 `publicRenderedHtml` 与屏幕渲染函数输出完全一致（屏幕与公开导出同源）。
15. 确定性：同一布局两次导出 JSON 逐字节一致。

**边界条件**

16. 标题为 `''` / `'   '` / `'\t\n  '` / 字段缺失：一律回退合法后备标题，不产生空 `<h3>`。
17. 正文为 `[]` / 全空白块 / `distributed` 缺失：回退合法后备正文且不抛错（两种布局）。
18. 输出转义：已分发内容含 `<script>`、`<img onerror>`、`& < > " '` 时全部编码，
    原始可执行标签/事件属性不存在；`escapeHtml` 五字符单测。
    （这是防御性输出编码验证，使用合成字符串，不包含也不测试任何漏洞利用/绕过。）

**性能**

19. 32 卡 × 100 轮交替布局渲染总耗时 < 1000ms，单次 32 卡渲染 < 100ms（预算宽松、可复跑；
    实际毫秒数会打印在测试输出与浏览器页面中）。

此外 `scripts/run-tests.mjs` 增加**磁盘级**核验（读 `exports/` 真实文件而非内存对象），
`index.html?autotest=1` 增加**真实浏览器 DOM + 真实按钮点击 + 真实导出处理器**的端到端核验
（含真实 DOM 中特殊字符样本以文本节点存在、未生成注入元素）。

---

## 7. 合成样例与隐私边界

- 32 个组件、标题/正文/类别、草稿句子、`DRAFT-MARKER-NN`、`DRAFT_SECRET_NN_*` 均为
  `src/data.js` 中确定性生成的虚构合成数据，无真实人物、项目、凭据或网络地址。
- 页面与测试不发起任何网络请求；静态服务只监听 `127.0.0.1`。
- 不包含 source map、不映射任何外部源码；无第三方依赖、无构建步骤、无安装行为。
- 草稿数据仅存在于 `src/data.js`（源码中的内部夹具）与测试断言中；
  所有“输出文本”（预览 HTML/DOM 文本、导出 JSON、`exports/` 文件）均通过上述断言验证为最小化副本。

---

## 8. 核验结果记录

> 本节由实际运行 `scripts/verify.sh` / `npm test` 后填写；命令输出原件保存在 `verification/logs/`。

| 核验项 | 命令 | 结果 | 证据 |
| --- | --- | --- | --- |
| Node 共享套件 + 导出磁盘核验 | `node scripts/run-tests.mjs` | 待核验流水线执行 | `verification/logs/node-tests.log` |
| 静态服务资源可达 | `bash scripts/verify.sh` 内 curl 12 个资源 | 待执行 | `verification/logs/http-server.log` |
| 浏览器内 19 项套件 | Chrome headless `tests/browser.html` | 待执行 | `verification/logs/browser-suite.dom.html` |
| 页面真实点击端到端 | Chrome headless `index.html?autotest=1` | 待执行 | `verification/logs/autotest.dom.html` |
| 截图证据 | Chrome headless `--screenshot` | 待执行 | `verification/screenshots/` |

本地开发会话说明：在本工作区的构建会话中，命令权限层对“执行项目脚本/解释器”的调用返回了
“requires approval”（而 `node --version`、`node --check`、`mkdir`、`git` 等只读/语法检查命令可执行）；
因此实现者在会话内完成了全部代码与逐行走查，但**未取得测试运行的真实通过输出**，
故上表不预填结果、不编造测试。请在具有脚本执行权限的核验环境运行 `bash scripts/verify.sh`
（或 `npm test` 后打开 `tests/browser.html`）；该脚本会生成全部日志与截图作为客观证据。
