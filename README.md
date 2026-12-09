# 多卷校样公开 HTML · 跨卷独立折叠与标识预算

本仓库在一个空工作区内实现题面所述的「飞书原始题面」：把**三卷合成校样**（共 37 段，另有两卷/边界样本）在本地合成为一份可直接用静态 HTTP 服务打开的公开 HTML。核心修复是：**同名折叠组不再共用互斥身份**——第二卷展开标题时，第一卷正在读的正文不会被连带收起；每卷保留自己的默认展开段与独立开合状态；原生标题中的 `<em>/<strong>` 强调与获准正文原样保留；夹在标题与正文之间的内部题签、旁批及其编号从公开源码中彻底消失；37 段的组标识从带卷名的 1554 个 UTF-8 字节压缩到合计 37 字节。

全部输入均为随题合成的虚构内容，全部脚本只使用 Node.js 内置模块（**零依赖、无需联网安装**），浏览器测试驱动本机已安装的 Chrome，只访问 `127.0.0.1`。

---

## 1. 题面条款与实现/核验对照

| 题面要求 | 实现方式 | 自动核验 |
| --- | --- | --- |
| 几卷校样各自翻阅，同名折叠组本来互不相干 | 每个折叠组是原生 `<details class="pf-fold">`，**不写 `name` 属性**，开合状态由各元素自身承载；页面没有「展开一个就收起其余」的全局互斥控制器 | `browser.test.mjs` 在真实 Chrome 中点击跨卷分组，断言其余各组状态不变 |
| 合成公开 HTML 后，第二卷展开标题，第一卷正在读的正文跟着收起（缺陷复现） | 缺陷根因是同名组共用了互斥身份（HTML `<details name="同名">` 专属手风琴，或旧合成器按标题名/共享注册表驱动）。修复后每组拥有页内唯一短标识，原生细节元素互不隶属 | 主场景精确复现该操作序列并断言 `#a`（卷一默认段）在展开 `#e`（卷二另一段）后仍为 `open`；另用一个**旧版同名互斥夹具**证明测试能抓到该缺陷（旧页中卷一默认段确实被收起） |
| 每卷保有自己的默认展开段和独立开合状态 | 源数据每卷恰有一条 `defaultOpen: true`，渲染为该组的 `open` 属性；三卷默认段在交错序列最前三轮（令牌 `a/b/c`） | `source.test.mjs` 断言每卷恰有一个 open 且令牌与数据一致；浏览器断言初始仅 `a/b/c` 打开 |
| 原生标题里的强调文字、获准正文均应保留 | 从混合源片段中只抽取 `<h3 class="proof-heading">` 与 `<div class="proof-body">`，再经白名单编码器（仅允许 `em/strong/br/p`，标签属性一律剥离、文本转义） | 逐段断言输出块包含精确的标题/正文 HTML；统计 `<em>` 数量与源一致；浏览器中断言 `.pf-title em` 文本与 `querySelectorAll('details.pf-fold em').length` |
| 夹在其间的内部题签和旁批都应从公开源码消失 | 题签/旁批只存在于 `data/proofs.sample.json` 的 `fragmentHtml`（HTML 注释、`.internal-ticket`、`.margin-note`、`data-ticket/data-note`、`TQ-/PN-` 编号）；合成器从不渲染这些节点，抽取后再过白名单；静态服务器根目录就是 `site/`，`data/` 不会被 HTTP 暴露 | 20 个源码测试扫描成品：`题签`、`旁批`、`internal-ticket`、`margin-note`、`QX-`、74 个去重编号、`<!--`、`<aside` 均为 0 命中；CLI 冒烟测试用路径穿越请求 `../data/proofs.sample.json` 得到 403 且响应不含 `TQ-2026-001` |
| 两卷或三卷的条目交错排在同一页 | 确定性轮询交错：每轮按卷序取各卷下一段。 canonical 分布 12/13/12，顺序为 `v1,v2,v3` ×12 后接多出的 `v2` 第 13 段；另有两卷 3+3 夹具 | 断言 DOM/计划的卷序数组；浏览器断言实时 DOM 的 `data-volume` 序列 |
| 37 段若沿用带卷名的组标识，仅标识就占 1554 UTF-8 字节；预算合计 37 字节 | 旧标识模板 `collapsible-proof-group-<卷名>-para-<两位段号>-ctl`：卷名 `卷一` 等为 2 个汉字（6 字节），每个标识恰 42 字节，37×42=**1554**。新方案按交错页序分配 base-62 短令牌，37 段全部是单 ASCII 字节 `a…zA…K`，令牌载荷合计 **37** 字节 | `npm run budget` 打印两套计数并在不符时退出 1；`source.test.mjs` 断言 `legacyBytes===1554`、`compactBytes===37`、令牌唯一且均为 1 字节；成品中 37 个组 `id` 值字节和也是 37 |
| 提供可用本地 HTTP 静态服务打开的浏览器入口 | `site/index.html` 为自包含公开入口（内联 CSS/JS，无外部资源）；`scripts/serve.mjs` 零依赖静态服务器，根目录锁定 `site/`，含穿越防护 | 浏览器测试本身经 HTTP 加载该入口；另有 serve CLI 的真实 HTTP 冒烟（`/` 200、穿越 403、缺失 404） |
| 真实的正常和边界条件测试、运行与核验说明 | 25 个测试：20 个源码/结构/预算/最小化测试、2 个真实 Chrome CDP 交互测试、3 个性能/3700 段规模测试；覆盖两卷、单卷、53/62 令牌边界、特殊字符与越界标签中性化、确定性构建等 | 本文件第 4、5 节给出命令与本次实测结果 |

---

## 2. 目录结构

```
workspace/
├── README.md                     # 本文件：运行与核验说明
├── package.json                  # 零依赖脚本（type: module，Node >= 20）
├── .gitignore
├── data/
│   ├── proofs.sample.json        # 随题合成的 canonical 样本：3 卷 / 37 段混合源稿
│   └── fixtures/
│       ├── two-volume.json       # 边界：两卷各 3 段 + 跨卷同名组「同题」
│       └── boundary.json         # 边界：单卷、<img>/<script> 越界标签中性化
├── scripts/
│   ├── build-public.mjs          # 构建 CLI：data/*.json -> site/index.html
│   ├── serve.mjs                 # 静态服务器 CLI：serve site/（默认 127.0.0.1:8123）
│   ├── run-checks.mjs            # 一键：构建 -> 预算核验 -> 全部测试
│   ├── lib/
│   │   ├── budget.mjs            # 短令牌 + 旧卷名标识的字节计量（1554/37）
│   │   ├── sanitize.mjs         # 注释剥离、区域抽取、白名单编码
│   │   ├── synthesize.mjs       # 交错排序 + 页面模板 + 渲染（纯函数）
│   │   ├── serve.mjs             # 静态服务器工厂（路径穿越防护）
│   │   ├── cdp.mjs               # 零依赖 Chrome DevTools 驱动（内置 WebSocket）
│   │   └── stress.mjs           # 3700 段压测样本工厂
│   ├── tools/
│   │   ├── measure-budget.mjs    # 预算核算 CLI（不符则 exit 1）
│   │   └── probe-chrome.mjs      # 本机 Chrome / WebSocket 环境探测
│   └── test/
│       ├── source.test.mjs       # 20 个：结构/预算/保留/剔除/边界
│       ├── browser.test.mjs     # 2 个：真实 Chrome 跨卷交互 + 旧缺陷复现
│       └── perf.test.mjs        # 3 个：构建性能 + 3700 段 Chrome 规模
└── site/
    └── index.html                # 公开浏览器入口（已随仓库提供，也可随时重建）
```

`data/` 是**输入侧**合成源稿（含内部签批字样与编号，这正是要被剔除的对象）；`site/` 是**公开侧**产物，二者分离，静态服务器只暴露 `site/`。

---

## 3. 快速开始（本地 HTTP 入口）

要求：Node.js ≥ 20（开发与实测使用 Node v24.15.0；不需要 `npm install`，没有任何依赖）。

```bash
# 1) 从合成源稿重建公开 HTML（仓库已附带一份构建好的 site/index.html）
npm run build

# 2) 启动只服务 site/ 的本地静态服务器
npm run serve            # 默认 http://127.0.0.1:8123/
# 或指定端口： PORT=8200 npm run serve
# 或：         node scripts/serve.mjs 8200
```

浏览器打开 **http://127.0.0.1:8123/** 即是入口。

不使用 npm 时的等价方式：

```bash
node scripts/build-public.mjs
node scripts/serve.mjs
# 或用 Python（macOS 自带 python3，已验证 3.11）：
python3 -m http.server 8123 --directory site
# 然后打开 http://127.0.0.1:8123/
```

也可以直接用浏览器打开 `site/index.html`（`file://` 亦可）：页面无外部资源、无 fetch，折叠由原生 `<details>` 承担，工具栏脚本仅做「全部展开/收起」的渐进增强。

仓库根目录另有一个极简跳转页 `index.html`：如果你在**仓库根目录**启动任意静态服务器（例如 `python3 -m http.server 8123`）并打开 `http://127.0.0.1:8123/`，它会自动跳转到 `site/index.html`；直接打开 `http://127.0.0.1:8123/site/index.html` 则无需跳转。

---

## 4. 测试与核验

### 4.1 一键核验（推荐）

```bash
npm run check
```

它依次执行：构建 `site/index.html` → 预算核算（1554/37 断言）→ 运行三个测试文件（共 25 个测试，含真实 Chrome）。

也可以：

```bash
npm test                 # 等价于 pretest 构建 + node --test 三个测试文件
npm run test:source      # 仅 20 个确定性源码测试（无需浏览器，最快）
npm run test:browser     # 仅真实 Chrome CDP 交互测试
npm run test:perf        # 构建性能 + 3700 段 Chrome 规模测试
npm run budget           # 只打印并校验标识字节预算
```

不经过 npm：

```bash
node --test scripts/test/source.test.mjs scripts/test/browser.test.mjs scripts/test/perf.test.mjs
```

浏览器测试会自动查找 `/Applications/Google Chrome.app`、Chromium、Edge 或 PATH 中的 chromium；也可用 `CHROME_BIN=/path/to/chrome npm run test:browser` 指定。Chrome 以临时 profile、`--headless=new`、仅监听 `127.0.0.1` 的方式启动，测试结束自动关闭并清理。

### 4.2 本次在本机的实测结果（真实运行，非杜撰）

环境：macOS（Darwin 27）、Node v24.15.0、Google Chrome 158.0.8127.90（本机为 Arm Mac 上经 Rosetta 运行的 x64 Chrome）。

- `node --test` 全量：**tests 25 / pass 25 / fail 0 / cancelled 0 / skipped 0**。
- 预算 CLI/断言：canonical 37 段 → 旧方案 `legacyBytes = 1554`（每标识 42 字节），新方案 `compactBytes = 37`，令牌序列 `a…z A…K`。
- 构建：canonical 页面渲染约 **0.4 ms/次**，成品约 **27.5 KB**；3700 段压测样本渲染约 **30 ms**、约 **1.75 MB**，3700 个标识仍唯一且每个 ≤2 字节。
- 真实 Chrome（37 段页）：跨卷独立性主场景全部检查通过；旧同名互斥夹具成功复现「展开卷二 → 卷一默认段被收起」，证明测试具有判别力。
- 真实 Chrome（3700 段页）：`DOMComplete ≈ 904 ms`，连续点击 400 个折叠标题约 **34 ms**；打开数恰为 `403 = 3 个卷默认段 + 400 个目标组`，三个默认段始终保持打开；随后收起卷一其余组，卷二/卷三已展开数量不受影响（各 134）。
- serve CLI 冒烟：`GET /` → 200 且含页面与披露规则；`GET /%2e%2e%2fdata%2fproofs.sample.json` → **403** 且响应不含内部编号；`GET /does-not-exist.html` → 404。

> 环境备注：在上述 Rosetta + headless 组合下，实测该 Chrome 未对关闭的 `<details>` 应用 UA 隐藏规则（关闭体仍有布局高度）。因此页面在原生行为之外，额外加了一条作者 CSS 契约 `.pf-fold:not([open]) > .pf-body { display:none; }`，使「关闭即不可见」在任何运行时都确定成立；开合的**状态源仍是原生 `open` 属性**，浏览器测试同时断言 `open` 状态与计算样式/布局高度。在常规 Chrome/Safari/Firefox 中两条机制叠加，行为一致。

### 4.3 手动核验脚本（浏览器里 30 秒复现题面场景）

1. `npm run build && npm run serve`，打开 <http://127.0.0.1:8123/>。
2. 初始可见页面前三张卡片分别是交错序列最前的 `卷一·灯窗第一·初校`（`id=a`，默认开）、`卷二·河干第一·展卷`（`id=b`，默认开）、`卷三·芸台第一·开架`（`id=c`，默认开）。
3. 找到第 4 张卡片 `卷二 · 舟中 · 夜话`（`id=e`，初始收起），点击标题行展开它：
   - `e` 展开；卷二默认段 `b`、卷三默认段 `c` 保持；
   - **题面缺陷点：卷一正在读的 `a`（第一张卡片）仍然展开**，不会被收起。
4. 找到两个同名 `凡例` 卡片：卷一 `凡例 · 校字三则`（`id=j`）与卷二 `凡例 · 通例五条`（`id=q`）。先展开 `q`，`j` 仍关闭；再展开 `j`，两者同时打开；分别点击可各自收起。
5. 点工具栏「全部收起」→ 37 组全部关闭；「全部展开」→ 全部打开。
6. 右键「查看网页源代码」，搜索 `TQ-2026`、`PN-2026`、`题签`、`旁批`、`internal-ticket`：**均无结果**；搜索 `<em>` 可看到标题强调标记保留；源码中没有任何 `http(s)://` 外部资源引用。
7. 把窗口拖窄到手机宽度：卷别色标与标题换行正常，折叠点击行为不变。

### 4.4 数据最小化的命令行核验

```bash
# 内部编号与内部节点标记在公开成品中必须为 0
grep -oE 'TQ-2026-[0-9]{3}|PN-2026-[0-9]{3}' site/index.html | wc -l   # 0
grep -E '题签|旁批|internal-ticket|margin-note|data-ticket|data-note|QX-' site/index.html | wc -l  # 0

# 37 个组标识、单字节、序列正确（可用浏览器或下列命令粗看）
grep -oE 'id="[A-Za-z]+"' site/index.html | wc -l                        # 37

# 公开文件不得引用外部资源
grep -E 'https?://|<script[^>]+src=|<link[^>]+href=' site/index.html   # 无输出
```

注意：`data/proofs.sample.json` 中**故意保留**了内部题签/旁批原文与编号，作为合成输入与剔除对象；它不会被 `npm run serve` 暴露（服务器根为 `site/`）。

---

## 5. 测试覆盖与边界条件

- **正常路径**：三卷 37 段 canonical 样本；两卷 6 段夹具；交错顺序；每卷一个默认段；同名跨卷组并存；工具栏批量开合。
- **边界条件**：单卷单段（令牌 `a`、预算 1 字节）；令牌字母表边界（`compactToken(25)='z'`、`26='A'`、`36='K'`、`61='9'`、`62='ba'`）与 3700 段唯一性；未知卷键抛错；确定性构建（两次渲染字节一致）；成品入口与模板一致的粗不变量。
- **防御性编码（仅数据最小化/输出编码，不涉及任何漏洞利用或过滤绕过）**：源片段混入 HTML 注释、`<script>`、`<img onerror=...>` 等越界标签时，抽取器删除注释、白名单保留合法标签、其余标签整体转义为文本；测试断言成品组块中出现 `&lt;script&gt;…&lt;/script&gt;`、`&lt;img` 且不存在可执行的原始 `<script>`/`<img>`。
- **性能**：构建耗时/体积阈值、3700 段渲染与标识规模、真实 Chrome 的加载与 400 次开合延迟及大规模状态隔离。
- **测试判别力**：`browser.test.mjs` 内含一个最小旧版夹具（两个跨卷 `<details name="pf-shared">` 加一个共享互斥控制器），断言旧行为确实复现题面缺陷；若修复被回退，主场景会失败而该夹具继续证明测试有效。

---

## 6. 设计说明（为什么这样修）

1. **根因**：HTML 的 `<details name="x">` 会把同名细节组成「排他手风琴」——打开一个会关闭同组其他项；旧合成器也可能直接用标题文字/卷名拼出共享组键或全局选择器。条目交错到同一页后，跨卷同名组（如两个「凡例」）或一个全局组就会互相牵连。修复不是去给同名组改名隐藏问题，而是：**不使用 `name` 互斥分组**，让每个 `<details>` 成为独立状态载体，并赋予页内唯一、紧凑的 `id`（同时作为锚点与测试钩子）。
2. **标识预算**：标识只承担「页内唯一键」职责，不需要携带卷名/段义。按交错显示顺序用 base-62 最短令牌，canonical 37 段恰好落在单字节区间（26 小写 + 11 大写 = `a–zA–K`），标识值总字节 37；旧卷名模板每个 42 字节、合计 1554 的基线由同一套代码在同一数据上实测复现。
3. **数据最小化是「结构性剔除 + 白名单编码」双保险**：渲染数据模型只取公开区域；内部节点根本不进入模板；即使源片段含有越界标记，编码器也只放行白名单标签并转义一切文本。服务器以 `site/` 为唯一根并做规范化路径校验，输入侧 `data/` 不进 HTTP 暴露面。
4. **可核验性优先**：所有关键不变量都有可重复执行的自动化断言与命令行核算；浏览器测试通过 CDP 做真实点击与布局/计算样式检查，而不是只做字符串匹配。

## 7. 安全与范围声明

本任务仅使用随题合成的中文校样样例与 `localhost`；不联网安装依赖、不访问外部站点、不读取凭据、不上传任何数据。仓库不含任何外部 URL、CDN、统计或远程脚本。所做的「越界标签中性化」测试是对自有合成夹具的输出编码/数据最小化验证，不实现、不测试任何漏洞利用、过滤绕过、入侵或规避技术。
