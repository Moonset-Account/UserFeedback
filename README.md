# 校样图例发布物：注释安全的 CSS 发布与主题懒加载

本工作区是一道**纯本地、合成输入**的前端校样发布题实现。它把带内部打样注释和批号的浅/深两份 CSS，安全发布为公开 CSS，并提供内审稿差分基准、正常/边界浏览器矩阵和可复跑核验脚本。

所有资源均位于本仓库或 `127.0.0.1` 静态服务；测试不联网、不安装依赖、不读取凭据、不访问外部站点。

## 题面样例与验收点

随题样例：

- 输入示例：`基础图例为a/*合法*/b，宽窗与窄窗的条件色不同；未选主题保有单独地址。`
- 可观察结果：
  1. 条件规则保真：宽窗（≥761px）与窄窗（≤760px）分别得到对应字色；
  2. 公开正文不含内部注释，公开 CSS 中内部批号出现次数为 `0`；
  3. 冷开任一主题时，未选主题的 CSS 响应数为 `0`；切换到另一主题后才出现该主题响应；
  4. 两种视口、两种基础/主题响应次序下，公开稿与内审稿逐个图例的最终计算文字和颜色一致。

## 浏览器入口

先在仓库根目录启动任意静态服务器：

```bash
# 方式一：Node 零依赖静态服务器（本仓库脚本）
npm run serve
# 然后打开 http://127.0.0.1:8080/index.html?theme=light

# 方式二：Python 内置静态服务器
python3 -m http.server 8123
# 然后打开 http://127.0.0.1:8123/index.html?theme=dark
```

常用入口：

| 入口 | 用途 |
| --- | --- |
| `http://127.0.0.1:8080/index.html?theme=light` | 公开稿，冷开浅稿 |
| `http://127.0.0.1:8080/index.html?theme=dark` | 公开稿，冷开深稿 |
| `http://127.0.0.1:8080/review.html?theme=light` | 内审稿差分基准（直接加载带注释原始 CSS） |
| `http://127.0.0.1:8080/review.html?theme=dark` | 内审稿深稿基准 |

页面右上角可切换“浅稿 CSS / 深稿 CSS”。底部视口徽章会显示当前宽度以及命中的宽/窄条件。

## 目录结构

```text
index.html                         公开稿浏览器入口
review.html                        内审稿/差分基准入口
assets/data/legends.json           6 条合成图例与期望宽/窄颜色
assets/js/proof-app.js             图例渲染、主题注入、状态与视口徽章
assets/css/base.css                构建生成的公开基础 CSS（无注释/批号）
assets/css/themes/light.css        构建生成的公开浅稿 CSS
assets/css/themes/dark.css         构建生成的公开深稿 CSS
proof/internal/base.internal.css   内审基础规则、注释、批号、合法符号探针
proof/internal/themes/             内审浅/深主题及宽窄条件规则
scripts/build-public.mjs           字符串感知 CSS 注释剥离与发布门禁
scripts/serve.mjs                  零依赖 localhost 静态服务器
scripts/verify.mjs                 一键构建 + 单元测试 + 浏览器矩阵
tests/
├── unit.test.mjs                   Node CSS 转换、构建门禁与入口契约测试
├── server.test.mjs                 Node 静态服务器 MIME、404 与路径穿越测试
├── browser-matrix.mjs              Node Playwright 矩阵；无 Node 包时自动委托 Python
└── browser_matrix.py               Python Playwright 真实浏览器差分矩阵（本机已运行）
```

## 修复与实现要点

### 1. 合法图例中的 `/*`、`*`、引号不能被当成注释删除

题面基础图例精确为：

```text
a/*合法*/b
```

它被同时放在：

- `assets/data/legends.json`，由 `textContent` 安全渲染为可见文本；
- `proof/internal/base.internal.css` 的 `content: "a/*合法*/b"` CSS 字符串探针中；
- 另外 5 条边界图例覆盖 ASCII 双/单引号、转义引号、连续 `/**/`、`/*!*/`、空白空引号和中文引号。

构建器 `stripCssComments()` 使用字符状态机，只在 CSS 普通状态识别 `/* ... */`；进入单/双引号字符串后原样保留内容，并处理反斜杠转义。因此朴素正则 `replace(/\/\*.*?\*\//g, '')` 会把样例破坏成 `ab`，而本构建器保留完整 `a/*合法*/b`。

### 2. 宽/窄条件规则与响应次序无关

每个图例在浅/深主题中都有独立的：

- `--legend-wide-color`
- `--legend-narrow-color`
- 默认 `--legend-color: var(--legend-wide-color)`
- `@media (max-width: 760px)` 下切换为窄色；
- `@media (min-width: 761px)` 下显式恢复宽色。

基础样式只负责布局和 `color: var(--legend-color, var(--proof-ink))`，不与主题文件争抢同一颜色声明。主题选择器全部限定在 `html[data-theme="light|dark"]` 下。测试通过 Playwright 路由人为制造两种 CSS 响应次序：

- `base-first`：基础 CSS 立即继续，主题 CSS 延迟 350ms；
- `theme-first`：主题 CSS 立即继续，基础 CSS 延迟 350ms。

无论哪一份晚到，测试都等待 `window.__proofState.ready` 后读取最终计算值。

### 3. 冷开只下载所选主题，切换后才加载另一份

`index.html` 只静态链接 `assets/css/base.css`，不直接链接任何主题 CSS。`proof-app.js` 根据 `?theme=`、localStorage 或默认值确定初始主题，然后动态注入：

```text
assets/css/themes/light.css
assets/css/themes/dark.css
```

切换主题时：

1. 创建新主题 `<link>`；
2. 等待新 CSS `load`；
3. 删除旧主题 `<link>`；
4. 在同一更新周期把 `html[data-theme]` 切到新主题。

这样旧主题的晚到条件规则不会继续绘制旧颜色，也不会在冷开时产生未选主题请求。浏览器测试按 `resourceType === "stylesheet"` 统计请求，断言冷开未选主题计数为 `0`，点击切换后另一主题计数恰好增加 `1`。

### 4. 公开 CSS 内部批号为零

内审源文件中的批号仅用于测试和审计，例如：

```text
INTERNAL-BATCH-BASE-20261211-001
INTERNAL-BATCH-LIGHT-NARROW-20261211-007
```

构建器输出后执行双重门禁：

- 正则检查 `INTERNAL-BATCH`、`内部打样批号`、`BATCH-YYYYMMDD-...`；
- CSS 注释状态扫描，确认公开文件没有注释 token（合法字符串中的 `/*` 不算注释）。

单元测试还会重新运行构建并扫描三个公开 CSS 文件；浏览器矩阵会再次 fetch 当前公开 CSS 响应并检查批号正则。

## 运行测试与核验

### 一键核验

```bash
npm run verify
```

它依次执行：

1. `node scripts/build-public.mjs`：生成公开 CSS 并运行构建门禁；
2. `node --test tests/unit.test.mjs tests/server.test.mjs`：字符串剥离、朴素正则反例、转义/未闭合边界、构建产物、媒体查询、入口契约和静态服务器；
3. `node tests/browser-matrix.mjs`：优先使用 Node Playwright；若 Node 侧没有 Playwright 模块，则自动调用 `python3 tests/browser_matrix.py`。

也可以分开运行：

```bash
npm run build
npm run test:unit
npm run test:browser
```

### 浏览器矩阵覆盖

矩阵为：

```text
2 个主题（light/dark）
× 4 个视口（1280×800 宽窗、390×844 窄窗、760×900 断点上界、761×900 断点下界）
× 2 种响应次序（base-first / theme-first）
= 16 个端到端场景
```

每个场景都会：

- 启动仓库内零依赖静态服务器和全新浏览器上下文；
- 用路由延迟制造两种样式响应次序；
- 加载公开稿与 `review.html` 内审稿；
- 对 6 个图例逐个比较：
  - 可见 `textContent`；
  - CSS `::before` 计算 `content` 解码结果；
  - `getComputedStyle(.legend-text).color`；
  - 宽/窄媒体查询命中状态；
- 对照 `assets/data/legends.json` 中期望的十六进制颜色；
- 统计基础与主题样式表请求数；
- 扫描当前公开 CSS 响应中的内部批号标记；
- 断言页面发出的全部请求都指向本次临时 `127.0.0.1` 端口，并记录 ready 耗时；
- 点击另一主题，验证新主题响应只在切换后出现，并验证切换后的文字和颜色；
- 收集页面 `pageerror`，任何浏览器脚本错误都会使场景失败。

本机核验环境中没有 Node 版 `playwright` 包，但存在 Python Playwright 1.58.0 与缓存的 Chromium，因此 `tests/browser-matrix.mjs` 会自动运行等价的 `tests/browser_matrix.py`。也可以直接执行：

```bash
python3 tests/browser_matrix.py
```

若使用 Node Playwright，可在安装了 `playwright` 的环境中直接运行 `node tests/browser-matrix.mjs`；脚本会尝试普通模块解析以及 `/usr/local/lib/node_modules/playwright`、`/opt/homebrew/lib/node_modules/playwright`。两种运行器断言同一组矩阵。

### 手工核验清单

1. 启动静态服务后打开 `index.html?theme=light`，打开 DevTools → Network，筛选 CSS：
   - 应有 `base.css` 和 `themes/light.css`；
   - 不应出现 `themes/dark.css`。
2. 将视口分别设为 `1280`、`390`、`760`、`761`，检查 6 个图例文字均完整包含 `a/*合法*/b` 等符号，颜色与卡片标注/数据文件一致。
3. 在 Network 中用路由/节流把 `base.css` 或主题 CSS 延迟，刷新后最终结果仍与 `review.html?theme=...` 相同。
4. 点击“深稿 CSS”：Network 中才出现 `dark.css`，页面切换为深色背景和深稿宽/窄色；再切回浅稿不会重复请求当前已加载主题之外的异常资源。
5. 打开 `assets/css/base.css`、`assets/css/themes/light.css`、`assets/css/themes/dark.css`，搜索 `BATCH` 或“内部打样”，应无结果；搜索 `a/*合法*/b` 应在 `base.css` 的字符串中保留。
6. 打开 `review.html?theme=light` 与公开稿同主题、同视口逐项比对计算样式。

## 本次工作区的实际核验记录

以下命令已在当前工作区执行（仅使用本机已有 Node/Python/Playwright 与 localhost）：

| 命令 | 结果 |
| --- | --- |
| `node --check scripts/build-public.mjs scripts/serve.mjs scripts/verify.mjs assets/js/proof-app.js` | 通过，无语法错误 |
| `node --test tests/unit.test.mjs tests/server.test.mjs` | 11 个测试全部通过 |
| `node --test tests/browser-matrix.mjs`（自动委托 `tests/browser_matrix.py`） | 16/16 场景通过，JSON `status: passed`；最终代码运行的公开稿 ready 时间 419–612ms，平均 527ms（预算 15000ms） |

浏览器矩阵覆盖的 16 个场景全部通过：2 主题 × 4 视口（1280、390、760、761）× 2 响应次序。每个场景均完成公开稿/内审稿逐图例文本、CSS `content` 探针、计算颜色、媒体命中、CSS 批号扫描、冷开主题请求计数、切换后请求/颜色断言、全部请求仅指向临时 `127.0.0.1` 端口的最小化网络检查，以及页面脚本错误检查。

## 测试输入说明

所有输入均为随题要求构造的合成中文/符号样例和固定色值，不包含真实用户、凭据、内部系统地址或外部资源。测试服务器仅监听 `127.0.0.1`，浏览器测试只访问该本地服务器。
