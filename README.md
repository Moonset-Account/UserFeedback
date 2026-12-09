# 卡片两层结构独立说明页（甲 / 乙 · 24–37 交错卡位）

一个**零依赖、纯本地、仅用合成输入**的静态前端核验产物：实现题面要求的独立说明页——
甲、乙两种卡片各有「一层立即可见的标题」和「一层首次展开时才实例化的样板」；
任何一层的序列化源码都只含获准内容；24–37 个卡位甲乙交错时，每处标题与展开文字都对应本卡版本；
整份静态 HTML 只保存 **2 个顶层可复用样板**，卡位增长只克隆样板、不复制整套样板。

- 浏览器入口：`index.html`（经任意本地静态服务打开，例如 <http://127.0.0.1:8123/index.html>）
- 真实浏览器用例页：<http://127.0.0.1:8123/tests/verify.html>（打开即自动执行 14 组核验）
- 不联网安装、不访问外部目标、不读取凭据、不上传数据；无 `dependencies`。

---

## 1. 题面要求 → 实现映射

| 题面要点 | 本仓库的实现与证据 |
| --- | --- |
| 独立说明页，甲、乙两种卡片 | `index.html` + `assets/card-page.js`；两类家族 `jia`（甲，蓝）/`yi`（乙，棕），各有独立视觉与数据 |
| 每层有可见标题层 + 稍后才实例化的样板层 | 每张卡是嵌套 `<details>`：外层 `<summary class="card__title">` 立即填充本卡标题/版本；内层 `.layer--inner` 的正文容器初始为空，首次点击/`toggle` 时由 `ensureDetail()` 惰性构建（`assets/card-page.js` 的 `bindCard`） |
| 只展开外层看似干净，点开第二层却出现内部审稿字样 | 根因类问题按**数据最小化**根治：产品数据只有白名单获准字段（`pickApprovedView`），受限措辞探针以码点构造（`assets/safety.js`），所有层序列化经 `auditSerialized` 扫描；页面与运行时源码不含任何题面所指内部审稿类字面措辞（`node scripts/audit-source.mjs` 强制） |
| 任何一层的序列化源码只含获准内容 | 自检覆盖：两个 `template.innerHTML`、每张卡 `outerHTML`、标题层 `outerHTML`、内层 `outerHTML`、以及整份 `document.documentElement.outerHTML`；浏览器矩阵对 24–37 每个卡位逐层断言 0 命中 |
| 24–37 个卡位交错出现，标题与展开文字对应本卡版本 | 默认 30 个、严格 甲→乙 交错；版本规则 `v{1|2}.{全局卡位}.0`（甲 major=1，乙 major=2），编号 `J-/Y-` + 全局位序，全局唯一；标题逐字等于记录 `title`，展开正文的版本令牌集合必须只含本卡版本。`tests/verify.js` 对 n=24…37 共 427 个卡位逐个真点击核验 |
| 整份静态 HTML 最多 2 个顶层可复用样板 | `index.html` 中恰好 `<template id="tpl-jia">`、`<template id="tpl-yi">` 两个，且为 `<body>` 直接子节点；审计与测试断言 `document.querySelectorAll('template').length === 2`、`body > template` 为 2 |
| 卡位增长不应复制整套样板 | 所有卡位由 `template.content.cloneNode(true)` 生成；增长测试从 24 追加到 39，断言 template 节点仍是同一对、列表内无新 template、新卡全部回引两个样板 id |

## 2. 目录结构

```
workspace/
├── index.html                  # 浏览器入口：说明页 + 恰好 2 个顶层 <template>
├── assets/
│   ├── styles.css              # 离线样式（系统字体，无外部资源）
│   ├── cards-data.js           # 纯合成数据模型：24–37 交错记录、版本/编号、计数钳制、白名单投影
│   ├── safety.js               # 序列化审计：码点构造的受限探针、文本扫描、版本令牌提取
│   └── card-page.js            # 渲染/克隆/惰性实例化/工具栏/自检报告 + window.CardPage API
├── tests/
│   ├── verify.html             # 真实浏览器核验页（同源 iframe 加载 ../index.html）
│   ├── verify.js                # 14 组浏览器用例（矩阵、边界、增长、阴性对照、真实交互、程序化打开）
│   ├── verify.css
│   └── node/
│       ├── cards-data.test.mjs    # node:test：模型/边界/白名单/扫描器（8 个用例）
│       ├── source-audit.test.mjs  # node:test：静态源码审计与入口约束（3 个用例）
│       └── browser-cdp.test.mjs   # node:test：用本机 Chrome + CDP 跑完整浏览器矩阵（1 个用例）
├── scripts/
│   ├── serve.mjs               # 零依赖 localhost 静态服务器（默认 127.0.0.1:8123）
│   ├── audit-source.mjs        # 源码静态审计 CLI（也被 source-audit 测试复用）
│   ├── run-browser-tests.mjs    # 零依赖 CDP 驱动：自动起服务、启动 Headless Chrome、收集报告
│   └── verify.sh                # 一键核验：审计 → Node 测试 → HTTP 检查 → 浏览器矩阵
├── package.json                # 仅脚本与 engines，无任何依赖
└── README.md
```

## 3. 打开浏览器入口（本地 HTTP）

题目要求经本地 HTTP 静态服务打开；ES 模块在 `file://` 下会被浏览器 CORS 策略阻止，请勿直接双击 `index.html`。

方式 A —— 自带零依赖服务器（需 Node ≥ 22）：

```bash
node scripts/serve.mjs --port 8123
# 入口：        http://127.0.0.1:8123/index.html
# 浏览器用例页： http://127.0.0.1:8123/tests/verify.html
```

方式 B —— Python 自带静态服务器（Python 3 即可）：

```bash
python3 -m http.server 8123 --bind 127.0.0.1
# 然后打开 http://127.0.0.1:8123/index.html
```

页面支持的入口参数（也可在工具栏下拉中选择 24–37）：

- `?count=24` … `?count=37`；别名 `?n=`、`?num=`、`?total=`、`?slotCount=`、`?cards=`。
- 越界值自动钳制到 24/37 并在工具栏给出提示（已被 `?count=99`、`?count=5` 两个边界用例覆盖）。

## 4. 运行测试与核验

### 4.1 一键完整核验（推荐）

```bash
bash scripts/verify.sh
```

依次执行：源码静态审计 → Node 单元/边界测试 → 启动静态服务并检查 6 个 HTTP 资源 →
Headless Chrome（CDP）运行 `tests/verify.html` 的 14 组用例。结束时打印
`VERIFY_ALL_PASS` 或 `VERIFY_HAS_FAILURES`。浏览器驱动会依次查找
`CHROME_BIN`、`/Applications/Google Chrome.app/...`、Chromium、Edge、PATH 中的 chrome/chromium。

### 4.2 分项命令

```bash
# 静态源码审计（2 个样板、无字面受限措辞、克隆路径、无外部引用）
node scripts/audit-source.mjs

# Node 单元 + 源码审计测试
node --test tests/node/cards-data.test.mjs tests/node/source-audit.test.mjs

# 真实 Chrome 浏览器矩阵（会按需自动启动 scripts/serve.mjs）
node --test tests/node/browser-cdp.test.mjs
# 或直接运行驱动（需 Node ≥ 22 的全局 WebSocket）
node scripts/run-browser-tests.mjs

# 全部 Node 测试（含浏览器矩阵，约 15 秒）
npm test
```

没有 Chrome 时，仍可先启动静态服务，再用任意现代浏览器打开
`http://127.0.0.1:8123/tests/verify.html`：页面自动运行全部用例，
逐条显示 PASS/FAIL、耗时与失败详情，并在页面底部输出机器可读 JSON
（同时挂到 `window.__VERIFY_REPORT__`，`document.title` 变为 `VERIFY_PASS` / `VERIFY_FAIL`）。

### 4.3 用例覆盖（正常 + 边界 + 防御）

浏览器 14 组用例：

1. 默认入口 `?count=30`：30 卡、甲 15/乙 15、API 就绪标记；
2. 整页恰好 2 个 `template` 且均为 body 顶层，两个样板静息序列化干净；
3. 边界 `?count=24`：24 卡、甲 12/乙 12、末位乙；
4. 边界 `?count=37`：37 卡、甲 19/乙 18、末位甲；
5. `?count=99` → 钳制 37 并提示；
6. `?count=5` → 钳制 24 并提示；
7. **24–37 全矩阵（14 个计数 × 共 427 卡位）**：交错类型、标题与记录逐字一致、
   展开前正文为空（惰性）、真实点击内层 summary 后实例化、展开文本只含本卡版本令牌、
   5 类序列化层全部 0 探针命中、每次渲染后 template 仍为 2；
8. 惰性实例化幂等：重复点击不重复生成正文；
9. 防串卡回归：首卡 `v1.1.0` 与第 37 卡 `v1.37.0` 各自正确且互不混入；
10. 样板复用增长：24 → 追加 15 个到 39 卡，同一对样板节点不变、列表内无新样板、新卡版本正确；
11. `CardPage.audit()` 完整报告通过，独立复扫 iframe 整页序列化干净；
12. 阴性对照：码点探针能被扫描器检出（证明测试不是空转），白名单投影丢弃额外字段；
13. 工具栏真实交互：下拉切换 24/30、全部展开/收起、追加卡位、URL 同步；
14. 程序化打开：直接设置 `inner.open = true`（无点击）也经 `toggle`/`MutationObserver` 路径惰性实例化，版本与序列化同样正确。

Node 侧另有 11 个断言组：常量边界、交错规则、24/37 计数与唯一性、
`normalizeCount` 各输入、白名单剥离、探针码点正确性、合成数据集自身不含探针、
源码审计、入口引用、零依赖声明。

### 4.4 最近一次本机实测结果

环境：macOS（Darwin 27）、Node v24.15.0、Google Chrome 158（Headless，CDP）。

- `node --test` 三个测试文件：**12/12 顶层用例通过**（其中浏览器文件内含 **14/14** 组浏览器断言）；
- 浏览器矩阵 24–37 全量约 1.9–2.6 秒；全部浏览器用例约 13 秒；
- `node scripts/audit-source.mjs`：`RESULT: PASS`（2 个样板开闭标签、扫描文件无字面探针）；
- 驱动输出：`汇总：14/14 通过，0 失败` → `RESULT: BROWSER_PASS`。

> 以上为本次实现的真实运行输出；你在本机重跑 `bash scripts/verify.sh` 可复现。

## 5. 页面内手动核验（DevTools Console）

打开 `http://127.0.0.1:8123/index.html` 后：

```js
document.querySelectorAll('template').length;            // 2
document.body.querySelectorAll(':scope > template').length; // 2
CardPage.render({ count: 37 });      // 渲染边界最大值
CardPage.instantiateAll();           // 实例化全部第二层（正常交互是逐卡点击）
CardPage.audit();                    // 返回 { ok:true, cardCount:37, ... } 并刷新报告面板
CardPage.getRecords().length;        // 37
CardPage.addSlot();                  // 增长到 38，样板数仍为 2
document.querySelectorAll('template').length;            // 仍为 2
```

页面顶部的「序列化自检」状态条与底部报告面板会实时展示每层扫描与版本对应结论；
「重新序列化自检」按钮会先实例化全部第二层再出完整报告。

## 6. 安全与数据最小化说明

- **只使用合成输入**：`assets/cards-data.js` 中所有标题、段落、编号、版本均为随题编造的样例，
  不对应任何真实文档或真实审稿记录；源码映射仅限这些随题合成样例。
- **受限内容不落源码**：`safety.js` 的探针词全部由 Unicode 码点 `String.fromCodePoint(...)` 构造，
  注释也不重复字面措辞；`audit-source.mjs` 会扫描 `index.html`、`assets/*`、`tests/*`、`scripts/*`
  的字节，发现任何解码后的探针字面量即失败。
- **白名单投影**：渲染与序列化只取 `pickApprovedView` 的 12 个获准字段；
  即使记录上被附加额外内部字段，也不会进入 DOM 或序列化结果（有用例证明）。
- **安全 DOM 构造**：所有卡片文本经 `textContent` / `createElement` 插入，不使用 `innerHTML` 拼接数据。
- **离线与最小权限**：无第三方依赖、无外部 URL/字体/脚本、服务仅绑定 `127.0.0.1`、
  服务器含路径穿越防护与 `nosniff`；测试驱动使用临时 Chrome profile 并在结束后清理。
- 本仓库不包含、也不实现任何漏洞利用、过滤绕过或入侵规避内容；扫描器仅用于本地页面的防御性自检。

## 7. 实现要点备忘

- 两个 `<template>` 是静态写在 `index.html` 的唯一样板；`card-page.js` 不包含任何
  `<template>` 标记字面量，只通过 `getElementById(...).content.cloneNode(true)` 实例化。
- 每张卡的惰性回调从 `board` 上的 `data-card-id` 经 `state.registry` 取回**本卡记录**，
  不依赖循环变量闭包，从结构上杜绝「所有展开文字都显示最后一张卡版本」的串卡问题。
- 版本编码使「标题版本 == 展开版本 == `data-version` == 数据记录版本」可被机器逐卡断言；
  展开正文中的版本令牌正则提取后必须全部等于本卡版本。
- 计数范围同时在 UI 下拉、URL 解析、`normalizeCount`、数据模型与测试矩阵中保持一致；
  `addSlot()` 不受 37 上限限制，专门用于验证样板复用下的卡位增长。
