# 校样页：三组样式优先级与异步到达顺序核验

按飞书原始题面在独立空工作区实现的前端功能与浏览器核验工程。
全部输入均为**合成数据**，只访问 `127.0.0.1` / `localhost`，不联网安装任何依赖、
不访问外部目标、不读取凭据、不上传任何内容。

## 1. 题面约定（实现的唯一契约）

校样页冷页面挂入 **24–37 张**编号校样（`?n=24` / `?n=37` 可固定边界；不带 `n` 时冷页随机取该区间整数）。

四个样式组：

| 组 | 文件 | 状态 | 字色 `color` | 上边线色 `border-top-color` |
|---|---|---|---|---|
| 基础 base | `web/styles/base.css` | 冷页随 HTML 加载（唯一冷页样式表） | `#1e40af` | `#0d9488`（仅偶数样张强制边线） |
| 标记 mark | `web/styles/mark.css` | 点击/调用后动态挂载 | `#b45309` | `#7e22ce` |
| 警示 warning | `web/styles/warning.css` | 点击/调用后动态挂载 | `#dc2626` | `#15803d` |
| 存档 archive | `web/styles/archive.css` | **未启用**：页面不引用、不预取、按钮禁用 | `#6b7280` | `#9ca3af` |

每组字色与边线是一对不同色值；所有色值均为合成令牌。

优先级（与样式表到达顺序无关，由 CSS cascade layer 的固定层序保证）：

- **普通字色**：警示 > 标记 > 基础；
- **带强制标记的上边线**（偶数编号样张，基础指定 4px 强制边线）：优先级恰好相反 —— 基础 > 标记 > 警示；
- **奇数编号样张**没有强制边线，结构样式为 `border-top: 2px solid currentColor`，因此上边线始终沿用本张实际字色。

逐阶段、逐奇偶的期望实际颜色（测试据此断言 `getComputedStyle`）：

| 已到达组 | 奇数张：字色 / 边线 | 偶数张：字色 / 边线 |
|---|---|---|
| 仅基础（冷页） | `#1e40af` / `#1e40af`（currentColor） | `#1e40af` / `#0d9488`（强制） |
| +标记（无论警示是否已到） | 标记字色 `#b45309` / 同左 | `#b45309` / **`#0d9488`（基础反向优先，不倒退）** |
| +警示（标记未到） | 警示字色 `#dc2626` / 同左 | `#dc2626` / **`#0d9488`** |
| 三组全开 | `#dc2626` / `#dc2626` | `#dc2626` / **`#0d9488`** |

因此：先到警示再到标记时，字色保持警示色不被弱规则覆盖；偶数强制边线在任何到达顺序下始终是基础边线色。

网络约束：从冷页面到两组附加样式均打开，网络中**最多 3 份 CSS**（`base.css`、`mark.css`、`warning.css`）；
`archive.css` 真实存在于服务器但任何流程都不请求（无 `<link>`、无 `prefetch`、无 JS 抓取）。

## 2. 目录结构

```
workspace/
├── web/                         # 浏览器入口与全部前端资源（静态根）
│   ├── index.html               # 校样页入口（只 <link> base.css；内联空 favicon）
│   ├── js/app.js                # 渲染 24–37 张校样、动态挂组、逐张读色、自检面板、ProofLab 钩子
│   └── styles/
│       ├── base.css             # 层优先级声明 + 全部页面结构样式 + 基础组色对
│       ├── mark.css             # 标记组色对（动态到达）
│       ├── warning.css          # 警示组色对（动态到达）
│       └── archive.css         # 未启用存档样式（服务器存在，页面永不引用）
├── tests/
│   ├── browser-check.mjs         # 【主核验】零依赖 CDP 驱动本机 Chrome 的真实浏览器测试
│   ├── playwright.spec.js      # 【可选】Playwright 同契约规格（环境已有 @playwright/test 时）
│   └── playwright.config.js     # Playwright 配置（默认用系统 Chrome，免下载浏览器）
├── scripts/
│   ├── serve.sh                 # 本地静态服务（python3，缺失时回退 node static-server.cjs）
│   ├── static-server.cjs       # 零依赖 Node 静态服务器
│   ├── verify.sh                # 一键运行主核验器
│   └── probe-env.cjs           # 本机 Node/浏览器/自动化库环境探测（可选）
├── package.json
└── README.md
```

## 3. 打开浏览器入口（手工核验）

方式 A —— 脚本（默认端口 8123）：

```bash
bash scripts/serve.sh            # 或 bash scripts/serve.sh 8123
```

方式 B —— 任意静态服务器：

```bash
python3 -m http.server 8123 --bind 127.0.0.1 --directory web
```

浏览器打开：

- 默认随机张数（24–37）：<http://127.0.0.1:8123/index.html>
- 边界固定：<http://127.0.0.1:8123/index.html?n=24> 、<http://127.0.0.1:8123/index.html?n=37>
- 页内数量下拉也可切换 24 / 27 / 30 / 37（会带 `?n=` 重载）。

手工核验步骤：

1. 冷页打开后，页面列出 24–37 张卡片；每张卡片上的两个色 chip 直接显示浏览器计算出的
   `color` 与 `border-top-color` 的 `rgb(...)`；顶部核验面板显示 `✓ N/N 张符合约定`。
2. 打开 DevTools → Network，筛选 CSS：冷页只有 `base.css` 一份。
3. 点「打开『标记』样式组」：所有字色变 `rgb(180, 83, 9)`；偶数卡上边线保持
   `rgb(13, 148, 136)`，奇数卡边线与字色同色。Network 新增 `mark.css`（共 2 份）。
4. 点「打开『警示』样式组」：所有字色变 `rgb(220, 38, 38)`；偶数边线仍是
   `rgb(13, 148, 136)`。Network 共 3 份 CSS；**始终没有 `archive.css`**。
5. 点「重置为冷页面」后改用相反顺序（先警示后标记）重复 3–4，结果必须完全相同
   （字色不会在标记到达时退回标记色）。
6. 「存档组（未启用）」按钮为禁用态；可直接访问
   <http://127.0.0.1:8123/styles/archive.css> 确认存档文件存在，但页面从不请求它。

## 4. 自动化测试（真实浏览器，正常 + 边界 + 顺序 + 网络 + 性能）

主通道**不需要 `npm install`、不需要 Playwright**：`tests/browser-check.mjs` 只用
Node ≥ 22 内置的 `http` 与全局 `WebSocket` 实现最小 CDP 客户端，驱动本机
Google Chrome / Chromium（自动探测常见路径；也可用 `CHROME_BIN=/path/to/chrome` 指定）。

```bash
bash scripts/verify.sh
# 或
node tests/browser-check.mjs
# 或
npm test
```

核验器会：自己在 `127.0.0.1` 随机端口启动只服务 `web/` 的静态服务器；
为每个场景启动独立临时 profile 的 headless Chrome；通过 CDP 逐张读取
`getComputedStyle` 并与测试侧独立持有的调色板/优先级模型比对；结束后输出
逐项 `✓/✗` 与汇总，全部通过时打印 `RESULT: PASS` 并以退出码 0 结束，
任何断言失败打印失败项并以退出码 1 结束（环境缺浏览器则退出码 2 并给出提示）。

覆盖的真实场景：

1. **存档文件可达但页面零引用**：直接 HTTP 取 `archive.css` 得 200 且含存档色；
   入口 HTML 只引用 `base.css`；`app.js` 含 archive 禁用守卫。
2. **冷页边界 n=24（下界）**：DOM 24 张、`ProofLab.count=24`；24 张两色全部等于
   基线表；CSS 响应仅 `base.css`；无任何 archive 请求；DOM 无 archive/prefetch 链接、
   存档按钮禁用；记录挂载与全量读色耗时。
3. **冷页边界 n=37（上界）+ 性能**：37 张全表正确；断言渲染挂载 < 1000ms、
   37 张两次 `getComputedStyle` 全量读取 < 500ms（阈值面向共享 CI 放宽，实测值会打印）。
4. **真实鼠标点击（CDP Input 事件）标记先 → 警示后（n=30）**：点击坐标取自
   `getBoundingClientRect` 并先滚动入视；每阶段逐张断言；按钮 disabled 状态；
   重复点击已打开组不产生新快照；页面自检面板含 `✓` 与 30；网络 CSS 恰为三份。
5. **API 顺序 警示先 → 标记后（n=27）**：两个阶段表逐张断言；并核验页面记录的
   三个历史快照（基线 / 警示到达 / 标记到达）中每张色值都符合**当时**已加载集合，
   即“每到一组即可逐张读到正确两色、后到弱规则不倒退”。
6. **网络竞态 + 强制到达顺序（随机 n）**：用 CDP `Fetch.enable` 拦截
   `mark.css`/`warning.css`，并发触发两个打开动作；通过请求放行闸门分别强制
   **mark 先到**与 **warning 先到**（后到组延迟 700ms）两个子场景；断言：
   随机冷页张数 ∈ [24,37]、实际 `arrivalOrder` 与网络响应顺序被强制为预期、
   第一组到达的中间快照符合 `{base+first}` 表、最终表符合三组全开、
   CSS 响应总数 ≤ 3 且 archive 零请求。

测试中的期望值由 `tests/browser-check.mjs` 顶部独立常量与 `expectedRows(n, loaded)`
计算（不读取页面自检结果），因此是对浏览器真实计算样式的独立核验；CSS 色值若与
约定令牌不一致，计算色断言会直接失败。

### 可选：Playwright 规格

若本机环境已安装 `@playwright/test`（本工作区不执行任何安装），可运行同一契约的
Playwright 版本（含 `page.route` 延迟制造逆序）：

```bash
npm run test:pw
# 若 Playwright 自带浏览器未安装，可指定系统 Chrome：
PW_CHANNEL=chrome npm run test:pw
```

`tests/playwright.config.js` 会用 `python3 -m http.server 8123 --directory web`
起服务（`reuseExistingServer`），也可用 `PROOF_BASE_URL=http://127.0.0.1:端口`
指向已运行的服务。

## 5. 实现要点与题面条款对照

| 题面要求 | 实现位置 | 核验 |
|---|---|---|
| 冷页面挂入 24–37 张校样 | `app.js` 中 `count` 解析 `?n=` 并在区间内随机；DocumentFragment 批量渲染 | 场景 2/3/6 |
| 三组启用样式各给字色与边线一对不同色值 | `base/mark/warning.css` 的 `text-*` / `edge-*` 层规则，六色互不相同 | 全部颜色断言 |
| 字色优先级 警示>标记>基础，与到达顺序无关 | `base.css` 顶部一次性声明层序 `… text-base, text-mark, text-warning` | 场景 4/5/6 两种顺序 |
| 强制上边线优先级恰好相反 基础>标记>警示 | 层序 `edge-warning, edge-mark, edge-base`；边线规则仅匹配 `[data-forced="true"]` | 偶数卡边线在所有阶段恒为 `#0d9488` |
| 基础只对偶数编号指定强制边线；奇数最初沿用字色 | 偶数卡 `data-forced="true"` + 4px；结构规则 `border-top: 2px solid currentColor` | 断言 `forced` 标记与 2px/4px 宽度、奇数边线=字色 |
| 每到一组就能逐张读到实际两色 | `openGroup` 在样式表 load 后 `readAll()` 并写入 `snapshots`、刷新面板、派发 `proof:group-loaded` | 场景 5 历史快照、场景 6 竞态中间快照 |
| 后来抵达的弱规则不能让颜色倒退 | 优先级由层序固定而非插入顺序；测试按阶段精确比对 | 逆序与竞态场景 |
| 到两组附加样式均打开，网络最多 3 份样式 | 仅三个 `<link>`（base 在 HTML，其余按需注入）；无其他 CSS | 每场景 Network 统计 |
| 未开的存档不能预取 | `archive.css` 无任何引用；archive 按钮 disabled；`openGroup('archive')` 直接拒绝 | archive 请求/DOM/守卫断言 + 直接访问存档文件 200 |
| 前端功能与性能验证 | 挂载/读色耗时阈值与实测输出 | 场景 2/3 |

## 6. 合规与边界说明

- 仅使用合成校样文本与合成颜色；无任何真实用户数据。
- 仅监听 `127.0.0.1`；无外部字体、CDN、统计或任何外网请求；favicon 用内联 `data:,`。
- 未运行 `npm install` / `pip install`，未联网下载浏览器；主测试通道复用本机已装的 Google Chrome。
- 本工程只做样式级联的功能与性能验证，不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避内容。
- 边界输入处理：`?n=` 非整数或超出 24–37 时回退为区间内随机数；未知/存档组打开请求被拒绝；
  样式表 `error` 事件会让打开 Promise 失败并在日志/面板报错（测试中不会出现静默错色）。

## 7. 故障排查

- **提示找不到 Chrome**：安装 Chrome/Chromium，或 `CHROME_BIN="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" node tests/browser-check.mjs`。
- **端口 8123 被占用**：`bash scripts/serve.sh 8124`；自动化核验器自身使用随机端口，不受影响。
- **想只看手工效果**：直接用任意静态服务器指向 `web/` 即可，不要用 `file://` 打开（部分浏览器对本地文件的样式表/CDP 行为不同）。
- **Node 版本过低**：主核验器需要 Node ≥ 22（本工作环境为 Node 24）；手工浏览页面本身只需要现代浏览器。
