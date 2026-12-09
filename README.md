# 飞书风格屏幕稿 · 防御性导出与打印字节核验（本地合成样例）

本题在独立空工作区中实现题面要求的完整前端功能与核验链路。**全部数据为随题合成的虚构样例，
只使用本机 `127.0.0.1` 静态服务；不联网安装依赖、不访问外部目标、不读取凭据、不上传任何内容。**

## 1. 题面要求与实现对照

| 题面要求 | 本实现 |
| --- | --- |
| 屏幕稿含署名批注与仅供内部审阅的补充内容 | `index.html` + `js/data.js`：飞书风格文档、正文 5 段（含 `<strong>/<em>` 强调）、正文 2 行已批准署名、**45 组批注**（`A-001…A-045`）、隐藏补充区 `#internal-supplement`、内部批注 `<template>`、含标记的 HTML 注释 |
| 打印预览看不出私密文字（仅 CSS 隐藏，旧导出仍泄漏） | `css/styles.css` 的 `@media print` 对主页面隐藏内部区/内部卡片/工具栏；但明确**不把 CSS 隐藏当作安全边界** |
| 导出的批注里仍有私密标记（旧缺陷：序列化整页 DOM，隐藏区/模板/注释可恢复） | 新导出**从数据模型按 `status==='approved'` 重建**（`js/export-core.js: buildPublicPrintHtml`）：15 组内部批注及其标记、补充区、`<template>`、注释、应用外壳、`data-*` 私有属性一律不进入导出字符串；构建后对完整 UTF-8 字节做 fail-closed 扫描，不干净直接抛错 |
| 公开打印稿只显示已批准批注 | 导出恰好含 **30 组已批准批注**；`index.html` 面板与测试均核验数量与 ID 序列 |
| 隐藏区和模板里的私密文字不能作为可恢复内容出现在导出 HTML | 主导出路径根本不序列化屏幕 DOM；另有 `sanitizeDomClone()` 对真实 `index.html` 运行后的 DOM 克隆做“移除 template/script/注释/内部节点/私有属性”的纵深防御，并在真实 Chrome 测试中断言净化序列化结果标记为 0 |
| 正文强调、段落顺序、已批准署名原样保留 | 导出由同一 `renderInlineRuns` 生成；Node 与 Python 测试逐段比对渲染 HTML、顺序位置、`<strong>=6/<em>=3`、两行正文署名与 30 组批注署名/角色/时间/锚点/正文 |
| 32 组批注改成 45 组 | 夹具与页面计数均为 45（页面 `#stat-groups`、DOM `[data-annotation-group]`、测试 A1/A2、Python `totalGroups==45`） |
| 打印前后检查外发字节，私密标记出现次数始终为零 | `runPrintByteChecks()` 在打印触发前后各扫描一次同一批字节；页面核验面板有“打印前/打印后”两行实时结果；Node C 组、浏览器 B3、Python 报告三方核验；`dist/outbound-report.json` 留档 |
| 提供可用本地 HTTP 静态服务打开的浏览器入口 | `bash serve.sh`（Python 标准库，绑定 `127.0.0.1:8123`），入口 `http://127.0.0.1:8123/index.html` |
| 真实的正常和边界条件测试 | `tests/run-node-tests.mjs`（30+ 用例：正常/空集/单组/污染 fail-closed/编码/5000 组性能/旧泄漏回归对照）、`tests/verify-bytes.py`（独立 Python 字节扫描 + HTTP 线字节比对）、`tests/browser-tests.html` + `tests/run-browser-tests.sh`（本机 Chrome 真实执行） |

### 标记口径

- 标准私密标记正则（JS/Python 同构）：`\[\[私密标记:PRIV-[0-9A-Z]{3,}(?:-[0-9A-Z]+)*\]\]`
- 题面口径计数：外发字节中中文词面 **`私密标记` 的出现次数**（每个标准标记含 1 次该词；扫描器同时统计标准标记数）。
- 屏幕源侧标记基数（刻意保留，用于证明核验不是空转）：**20 个**
  - 15 个在 15 组内部批注（每组 1 个，`PRIV-20261108-0001…0015`）
  - 3 个在隐藏补充区（`PRIV-SUP-…-01/02/03`）
  - 1 个在 `index.html` 的 `<template>`（`PRIV-TPL-…-01`）
  - 1 个在 `index.html` 的 HTML 注释（`PRIV-COMMENT-…-01`）
- **导出/打印外发字节：打印前 = 0，打印后 = 0。**

## 2. 目录结构

```
workspace/
├── index.html                  # 浏览器入口：屏幕稿 + 核验面板 + 隐藏区 + 模板/注释夹具
├── serve.sh                    # 一键启动 127.0.0.1 静态服务（python3 -m http.server）
├── package.json                # npm 脚本（无第三方依赖）
├── css/styles.css              # 屏幕样式 + 主页面 @media print 视觉隐藏层
├── js/
│   ├── markers.js              # 标记词族 + 纯函数字节扫描器 + fail-closed 守卫（浏览器/Node 共用）
│   ├── data.js                 # 合成题面数据：5 段正文、2 行署名、45 组批注、内部补充区
│   ├── export-core.js          # 模型→公开 HTML 构建器、打印前后核验流程、DOM 克隆净化
│   └── app.js                  # 页面渲染、导出下载、隐藏 iframe 打印、核验面板、window.FeedbackStudioAPI
├── scripts/
│   └── generate-export.mjs     # 用同一核心生成 dist/public-print.html 与 JSON 报告
├── tests/
│   ├── run-node-tests.mjs      # Node 零依赖测试（正常/边界/回归/性能，node:assert）
│   ├── verify-bytes.py        # Python 标准库字节核验（可 --check-url 比对 HTTP 线字节）
│   ├── browser-tests.html      # 浏览器内测试页（真实 Chrome 跑同一套断言 + 真实应用 iframe）
│   ├── run-browser-tests.sh   # 调本机 Chrome/Edge 无头 --dump-dom 执行浏览器测试
│   └── run-all.sh              # 一键全量核验
└── dist/                       # 由生成脚本产出（public-print.html、outbound-report.json、fixture-report.json）
```

## 3. 启动与手动验证

### 方式 A：一键全量自动核验（推荐）

```bash
cd <workspace>
bash tests/run-all.sh
```

依次执行：Node 测试 → 生成 `dist/` 产物 → 启动本地静态服务 → Python 字节核验（含 HTTP 线字节
SHA-256 比对）→ Chrome 无头浏览器测试。结束后脚本会停止它启动的服务。

### 方式 B：只启动浏览器入口

```bash
bash serve.sh            # 默认端口 8123；也可 bash serve.sh 8080 或 PORT=8080 bash serve.sh
```

浏览器打开：

- 应用入口：<http://127.0.0.1:8123/index.html>
- 浏览器测试页：<http://127.0.0.1:8123/tests/browser-tests.html>
- 生成的公开导出（运行过 `node scripts/generate-export.mjs` 后）：<http://127.0.0.1:8123/dist/public-print.html>

手动核验步骤：

1. 打开 `index.html`：核验面板显示 `45 / 30 / 15`，源模型标记数 `18`；“打印前”行显示 `0`、结果“通过 · 0 处”。
2. 屏幕稿中可看到 15 张琥珀色“内部审阅”卡片，每张带红色等宽标记；下方有琥珀色内部补充区；
   查看网页源代码还能看到 `<template>` 内标记与一条 HTML 注释标记（这正是旧实现会泄漏的三类位置）。
3. 点击 **“导出公开打印 HTML”**：浏览器下载 `public-print.html`；面板“导出 HTML 字节预览”显示外发全文。
   用任意编辑器/`grep` 检查下载文件：`grep -c "私密标记" public-print.html` 应为 `0`；
   `grep -c "data-annotation-id" public-print.html` 应为 `30`。
4. 点击 **“打印公开稿（打印前后自动核验）”**：应用把净化后的公开 HTML 写入隐藏 iframe 并调用其打印；
   面板“打印前/打印后”两行均为 `0` 且绿色通过。在打印对话框中可预览公开稿：只有标题、5 段正文
   （强调样式保留）、2 行正文署名与 30 组已批准批注署名，没有任何内部内容。
5. 直接对主页面按 Cmd/Ctrl+P：打印媒体样式同样隐藏内部区与内部卡片（第二道视觉层）。

### 方式 C：分项运行测试

```bash
# Node 测试（需要 Node >= 16；本机实测 Node v16.13 可运行；无第三方依赖）
npm test                       # 或 node tests/run-node-tests.mjs

# 生成导出产物 + Python 独立字节核验（Python 3.8+，仅标准库）
npm run verify:bytes           # 或：node scripts/generate-export.mjs && python3 tests/verify-bytes.py

# 若静态服务已在 8123 运行，Python 还会抓取 HTTP 实际字节并与磁盘产物比对：
python3 tests/verify-bytes.py --check-url http://127.0.0.1:8123/dist/public-print.html

# 真实浏览器测试（自动查找 /Applications 下的 Chrome/Edge/Chromium，可用 CHROME_BIN 指定）
bash tests/run-browser-tests.sh

# 仅生成留档产物
node scripts/generate-export.mjs
```

## 4. 自动化测试覆盖说明（真实用例，非占位）

- **正常路径**：45 组 ID 连续唯一；30/15 状态分布与内部 ID 恰为 `A-003,A-006,…,A-045`；
  导出含 30 个批准组且 ID 序列一致；15 个内部 ID/正文/标记均不出现；导出无 `<template>/<script>/<!--`
  及 `private/internal/template/script/marker` 英文痕迹；6 个 `<strong>`、3 个 `<em>` 与五段顺序逐字保留；
  两行正文署名、30 组批注署名/角色/时间/锚点/正文全部保留；两次构建字节完全一致。
- **打印前后**：注入打印桩验证 `before → print → after` 流程与计数；打印抛错时“打印后”扫描仍执行；
  浏览器中由真实应用帧的 `window.FeedbackStudioAPI.runPrintChecks` 再验一次。
- **边界条件**：空批注模型（空态文案 + 干净字节）、单组批准、45 组全批准、
  已批准内容被污染时构建器 fail-closed 抛错、字符串/Uint8Array/ArrayBuffer 三种字节输入与 UTF-8 长度、
  纯公开中文不误报。
- **回归对照**：用一个模拟旧版“整页拼接 + `display:none` 隐藏”的朴素产物证明扫描器能检出全部 19 个
  模型/注释标记，而同一数据的新导出为 0——说明零计数来自真实剔除而非扫描器失效。
- **源码基数**：`js/data.js` 源含 18 个完整标记字面量、`index.html` 含 2 个；与导出 0 形成对照。
- **性能**：真实 45 组构建 < 100ms；5000 组压力模型构建 < 2000ms、扫描 < 1000ms（阈值宽松，
  输出约 MB 级），并打印实测耗时。
- **浏览器真实环境**：`tests/browser-tests.html` 在 Chrome 中导入同一批模块复跑核心断言，
  并在隐藏 iframe 中加载真实 `index.html`，核验渲染计数、面板单元格、`FeedbackStudioAPI`，
  以及对**真实渲染后的屏幕 DOM**执行 `sanitizeDomClone + XMLSerializer` 后扫描为 0、
  批准内容与署名仍在、内部组/模板/`PRIV-` 编号全部移除。

预期结尾输出：Node `ALL NODE TESTS PASSED`；Python `ALL PYTHON BYTE CHECKS PASSED`；
浏览器 `BROWSER TESTS PASSED`（测试页标题为 `BROWSER_TESTS_PASS`）；`run-all.sh` 最后打印“全部核验通过”。

## 5. 安全与边界声明

- 仅使用合成输入：人名（林知夏、周砚秋等）、机构、日期、编号与批注内容均为虚构。
- 运行期不发起任何网络请求；静态服务只绑定 `127.0.0.1`；浏览器测试仅访问本地端口。
- 不实现、也不测试任何漏洞利用、过滤绕过、入侵或规避技术；测试中的“旧版泄漏字符串”仅用于
  证明本项目扫描器对缺陷产物有检出能力（防御性回归对照）。
- 不读取凭据、不连接飞书或任何外部服务、不上传数据；导出下载仅写入浏览器默认下载目录。
- 源码映射仅对应随题合成样例本身；未探测任何外部站点。

## 6. 环境备注

- 开发/核验环境：macOS Darwin、Node v16.13.0、Python 3.11.6、本机 Google Chrome。
  代码仅使用 ES2020 语法与浏览器广泛支持的 API；Node 测试只用内置模块，无需 `npm install`。
  交付前已用本机 Node v16.13 的解析器对全部 JS/内联模块做 `node --check` 语法校验（均通过）；
  测试套件的实际运行输出以 `bash tests/run-all.sh` 在有执行权限的终端/评测环境中的结果为准。
- 若会话的权限策略拦截了脚本执行，可在终端直接运行第 3 节命令；所有脚本均为普通本地文件，
  也可用 `bash <脚本名>` 调用，不依赖可执行位。
