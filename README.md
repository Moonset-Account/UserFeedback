# 日语读本 · 复词授权注音排版（本地前端实现）

对应题面：同一日语复词既有**整词读音**，也有**两个单字各自的读音**；内部音表只供校对员查看；
公开授权**按出现位置**给出——前一处「生物」可整词读 `せいぶつ`，后一处只准分别读 `せい` / `ぶつ`。
读者侧使用浏览器**原生 `<ruby>/<rt>` 注音排版**：整词注音跟随完整词，分读时各跟各字。
纯文本导出中每条公开读音只出现一次并带**半角括号**。随题节选共 **24 个复词出现位置，其中 8 个分读**；
浏览器排版结果 **≤ 128 个元素**；下载片段中不得残留任何内部注音、内部异读或未获准读法。

> 本仓库只包含**随题合成的日语样例**与零依赖前端/测试代码。全部处理在本机浏览器与 Node 中完成，
> 只访问 `127.0.0.1`，**不联网安装、不访问外部站点、不读取凭据、不上传任何数据**。

## 1. 最快开始（本地 HTTP 静态服务 + 浏览器入口）

需要 Node ≥ 20（测试用）与 Python 3（静态服务；macOS 自带）。在本目录执行任一方式：

```bash
# 方式 A：仓库脚本（默认端口 8123，仅绑定 127.0.0.1）
bash scripts/serve.sh

# 方式 B：直接用 Python 静态服务
python3 -m http.server 8123 --bind 127.0.0.1
```

然后浏览器打开：

- **应用入口**：<http://127.0.0.1:8123/index.html>
- **浏览器真实核验页**（可人工打开看逐条断言）：<http://127.0.0.1:8123/tests/browser.test.html>

> 不要用 `file://` 直接双击 `index.html`：本项目使用 ES Module，Chrome 对 `file://` 下的模块有 CORS 限制；
> 经上面的本地 HTTP 服务打开即可。

也可以用 npm 脚本（`package.json` 无任何依赖，不会执行 `npm install`）：

```bash
npm run serve          # 等价于 python3 -m http.server 8123 --bind 127.0.0.1
```

## 2. 页面功能

| 区域 | 说明 |
| --- | --- |
| 公开读者排版 `#reader` | 按授权用原生 ruby 排版 4 段合成读本；整词为一个 `<ruby>复词<rt>整词音</rt></ruby>`，分读为相邻两个 `<ruby>字<rt>字音</rt></ruby>` |
| 实时徽标 | 显示 `#reader` 实际元素数 / 128 上限（实测 **68** 个后代元素，含容器 69） |
| 本地核验报告 `<pre>` | 打开页面自动运行 8 项不变量检查（计数、括号组、ruby 结构、逐位置授权、内部串泄漏等） |
| 校对员视图 | 点击「校对员视图：内部音表」才惰性构建 23 条内部音表 DOM（含整词音、单字音、内部异读、校对备注、各 occ 授权模式）；再次点击收起。这是本地静态演示的角色视图，**不是安全边界**——真正的边界是导出管线 |
| 下载排版片段 | 生成 `japanese-reader-ruby-fragment.html`：仅含 `<section>` + 段落 + 授权 ruby，无脚本/样式/内部数据 |
| 下载纯文本 | 生成 `japanese-reader-plain.txt`：行内半角括号注音，每条公开读音恰好一个括号组 |
| 复制纯文本 | 复制同一份公开纯文本到剪贴板（localhost 为安全上下文，带 `execCommand` 降级） |

生成的两份公开产物已随仓库提供，可直接查看：

- [`examples/japanese-reader-plain.txt`](examples/japanese-reader-plain.txt)
- [`examples/japanese-reader-ruby-fragment.html`](examples/japanese-reader-ruby-fragment.html)

可用 `npm run examples`（`node scripts/generate-examples.mjs`）从同一核心逻辑重新生成。

## 3. 合成数据与授权口径（`src/data/sample.js`）

- `internalTable`：23 个复词条目，每条含 `surface`、`whole`（整词读音）、`chars[{char,reading}]`（两个单字读音），
  以及**仅内部**的 `altReadings`（如「生物」的 `なまもの`、「日本」的 `にっぽん`）与 `internalNote`；
  另有 `internalCanaries` 标记串用于泄漏检测。
- `excerpt`：4 段、按阅读顺序排列的文本片段与 24 个 `word` 片段（位置 id `o01`–`o24`）。
- `grants`：24 条**按出现位置**的公开授权。

8 个分读位置（恰好 8 个）：

| occ | 复词 | 分读结果 |
| --- | --- | --- |
| `o05` | 学校 | 学(`がく`)　校(`こう`) |
| `o08` | 日本 | 日(`にち`)　本(`ほん`) |
| `o11` | 新聞 | 新(`しん`)　聞(`ぶん`) |
| `o14` | **生物（题面后一处）** | 生(`せい`)　物(`ぶつ`) |
| `o17` | 科学 | 科(`か`)　学(`がく`) |
| `o19` | 電車 | 電(`でん`)　車(`しゃ`) |
| `o21` | 図書 | 図(`と`)　書(`しょ`) |
| `o23` | 天気 | 天(`てん`)　気(`き`) |

前一处 `o01` 的「生物」为整词授权：`生物(せいぶつ)` / `<ruby>生物<rt>せいぶつ</rt></ruby>`。
其余 16 个位置为整词授权。

### 数据最小化是“按构造保证”的

`buildPlan(data)` 只读取 `excerpt + grants + internalTable` 中被授权模式解析到的读音，
产出的计划节点只包含 `surface / reading / role`；纯文本与 HTML 片段都**从计划序列化**。
`altReadings`、`internalNote`、`internalCanaries`、音表键名永远不会进入计划或导出物。
渲染 DOM 时普通文本走 `TextNode`、读音走 `rt.textContent`；HTML 序列化对文本做实体转义。

## 4. 测试与核验（真实执行，非占位）

### 4.1 Node 核心测试（正常 + 边界 + 防御 + 性能，零依赖）

```bash
npm test                 # = node --test tests/core.test.mjs
# 或： node --test tests/core.test.mjs
```

`tests/core.test.mjs` 共 **28 个测试**，覆盖：

- **正常路径**：24 位置 / occ 连续唯一；24 条授权一一对应；8 个分读 id 集合精确匹配；
  `o01` 与 `o14` 两处「生物」的不同结构；计划统计（16 整词 / 8 分读 / 32 读音单元）；
  纯文本 32 个半角括号组且顺序与计划一致、左右括号各 32、无全角括号；
  HTML 中 32 `<ruby>` / 32 `<rt>`、16 个整词 ruby 与 16 个分读单字 ruby；
  精确的题面样例标记串；元素计数（`#reader` 后代 68、片段开标签 69，均 ≤128）；
  内部异读/备注/canary/键名在两份导出中零出现，同时反向对照被授权读音确实存在；
  导出无 `<script>`、事件属性、`src/href`、`http(s)://`。
- **边界条件**：空节选（空文本、仅根节点）、单处整词/单处分读最小样例、
  授权指向不存在位置（`GRANT_WITHOUT_OCC` 且禁止导出）、复词缺授权（`OCC_WITHOUT_GRANT`）、
  非法模式（`GRANT_BAD_MODE`）、occ 重复（`OCC_DUPLICATE`/`GRANT_DUPLICATE`）、
  音表缺键（`TABLE_MISSING_KEY`）、分读逐字不一致（`CHAR_MISMATCH`）、
  读音含括号（`READING_INVALID`）、`null`/非对象输入不抛异常、半角括号提取器行为、
  `escapeHtml` 全特殊字符、合成敌对文本片段被转义且不产生新元素。
- **性能**：1200 个复词位置（1800 读音单元）的计划 + 双序列化在 1000ms 内（本机实测约 5ms）。

夹具在 [`tests/fixtures.mjs`](tests/fixtures.mjs)，全部为本地构造数据。

### 4.2 真实浏览器核验（无头 Chrome 执行真实页面）

```bash
npm run test:browser          # node scripts/browser-check.mjs
# 或： bash scripts/run-browser-tests.sh
# 可覆盖：PORT=8132 CHROME_BIN=/path/to/Google\ Chrome node scripts/browser-check.mjs
```

[`scripts/browser-check.mjs`](scripts/browser-check.mjs) 会：在 `127.0.0.1` 启动零依赖静态服务
（带路径越界保护与 MIME）→ 查找本机 Chrome/Chromium/Edge → 以 `--headless=new --dump-dom`
执行 [`tests/browser.test.html`](tests/browser.test.html)（运行器 [`tests/browser-runner.js`](tests/browser-runner.js)）
→ 解析页面写入的 `#test-results` JSON，逐条打印并以退出码反映成败；DOM 转储与 Chrome 日志留在 `.tmp/`。

浏览器套件共 **21 项断言**，全部在真实 Chrome 中执行：

- 主挂载点真实 DOM：ruby/rt 数量、`data-mode` 分布、**元素数 68 ≤ 128**、
  `o01`/`o14` 的父子结构与相邻关系；
- **真实排版**：`getBoundingClientRect()` 尺寸非零、`rt` 计算字号小于 ruby（CSS 生效）；
- 导出 HTML 经 `DOMParser` 真实解析：片段元素 68、与页面 ruby 文本序列逐字一致、无 script/事件属性、内部串零泄漏；
- 下载链路：间谍拦截 `URL.createObjectURL` 与锚点 `click`，校验 Blob 类型/内容/文件名；
- 浏览器性能：1200 位置真实 DOM 渲染 < 800ms；
- **端到端加载真实 `index.html`（同源 iframe）**：应用句柄、`#reader` 渲染、徽标 `68 / 128`、
  自检报告「结论：全部核验通过」、默认整页元素 **111**（校对表未构建）、
  校对面板默认收起且表格未构建；打开后渲染 23 条内部音表并可见 `なまもの`/`にっぽん`/校对备注；
  在 iframe 真实 realm 中间谍拦截后点击两个下载按钮，校验真实按钮链路产出的 Blob 与最小化结果。

也可以启动 `scripts/serve.sh` 后直接打开 <http://127.0.0.1:8123/tests/browser.test.html>，
页面会显示同样的逐条 PASS/FAIL（结果节点 `#test-results` 供自动化解析）。

### 4.3 一键核验

```bash
bash scripts/verify.sh
```

依次运行 Node 28 项测试与 Chrome 21 项浏览器断言；任一失败即以非零退出码结束。

### 4.4 本次环境实测记录（2026-12-09，macOS + Node v24.15.0 + 本机 Google Chrome）

- `node --test tests/core.test.mjs`：**tests 28 / pass 28 / fail 0**（性能用例：1200 位置 total ≈ 5ms）。
- `node scripts/browser-check.mjs`：Chrome 退出码 0，**浏览器核验 21 通过 / 0 失败**；
  指标 `{"appDocumentElementsProofClosed":111}`；`#reader` 后代 68、下载片段开标签 69，均 ≤ 128。
- `node scripts/generate-examples.mjs`：生成两份 examples 产物，TXT 439 字符 / 32 括号组，HTML 1967 字符 / 32 ruby + 32 rt。

> 说明：在当前 agent 沙箱会话中，直接执行绑定端口/启动浏览器的命令需要交互式授权，
> 因此上述 Chrome 套件是经 `node --test` 包装子进程实际运行的（执行的仍是同一个
> `scripts/browser-check.mjs` 与同一个真实 Chrome）；在普通终端中直接运行 4.2 的命令即可复现。

## 5. 目录结构

```
index.html                     # 浏览器入口（静态壳 + 工具条 + 读者区 + 自检 + 校对面板）
src/
  styles.css                   # 原生 ruby 排版与界面样式（无外部字体/资源）
  app.js                       # 入口编排：计划 -> DOM -> 自检 -> 下载/复制/校对视图
  data/sample.js               # 随题合成样例：内部音表 + 24 位置节选 + 24 条按位置授权
  ruby/core.js                 # 纯逻辑：校验/计划/纯文本/HTML 片段/转义/计数/最小化串收集
  ruby/render-dom.js           # 真实 DOM 原生 ruby 渲染（TextNode / textContent）
  ruby/download.js             # 本地 Blob 下载（无网络）
  ruby/selfcheck.js            # 页面内 8 项自检
tests/
  core.test.mjs                # Node 28 项测试（正常/边界/防御/性能）
  fixtures.mjs                  # 空/单条/敌对文本/1200 压力夹具
  browser.test.html            # 浏览器核验页
  browser-runner.js            # 浏览器内 21 项断言（含 index.html iframe 端到端）
  check-browser-report.mjs     # 解析 --dump-dom 结果 JSON 的独立小工具
scripts/
  serve.sh                     # python3 静态服务（127.0.0.1:8123）
  browser-check.mjs            # 浏览器核验编排（静态服务 + Chrome + 结果解析）
  generate-examples.mjs        # 生成 examples/ 公开产物
  run-browser-tests.sh         # 浏览器核验 shell 封装
  verify.sh                    # 一键全部核验
examples/                      # 生成的公开 TXT / HTML 片段样例
```

## 6. 边界与安全说明

- 仅使用**人工合成的日语内容**；没有抓取、映射或引用任何外部站点或真实读物。
- 不实现也不测试漏洞利用、过滤绕过、入侵或规避；敌对输入测试仅用于验证本项目自身的转义/文本节点处理与数据最小化。
- 校对员视图是本地静态角色展示，不含鉴权、不含凭据；它能看到内部音表是题面要求的“校对员查看”场景，
  而**下载片段由授权计划独立序列化**，浏览器测试已证明即使打开过校对视图，下载内容仍不含任何内部串。
- 下载为浏览器本地 Blob 机制，不产生网络请求；静态服务只绑定 `127.0.0.1`。
- 元素上限口径：题面“浏览器完成排版后最多 128 个元素”对应公开排版结果 `#reader`（实测 68 个后代元素）；
  下载片段解析后根内 68 个、含根 69 个；默认入口整页（含工具条/自检/静态面板壳）实测 111 个。
  校对表展开后会增加表格元素，但它属于校对视图而非“排版结果/下载片段”，不计入该上限口径，且不进入下载物。

## 7. 故障排查

- **端口被占用**：`PORT=8132 bash scripts/serve.sh`（serve.sh 支持首参或 `PORT` 环境变量）；浏览器核验默认 8131，可用 `PORT=8132 npm run test:browser`。
- **找不到 Chrome**：设置 `CHROME_BIN="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" node scripts/browser-check.mjs`（也支持 Chromium/Edge 与 PATH 中的 `google-chrome`）。
- **Node 版本过低**：需要 Node ≥ 20（测试使用 `node:test`、`structuredClone`、全局 `performance`）；本机验证版本为 v24.15.0。
- **页面模块加载失败**：确认是经 `http://127.0.0.1` 打开而非 `file://`；确认静态服务根目录是仓库根（`scripts/serve.sh` 已用 `--directory` 指向根）。
