# 多语言页面局部节选导出 · 语言/方向/读音逐词核验台

对应题面：从多语言页面导出局部节选后，同一段里的**读音**与**书写方向**必须与原位置一致；
从原页摘出的阿拉伯语段落不得因丢失外层祖先的语言/方向语境而出现从左至右的词；
段落继承外祖先语言、个别行内词切回原语言；**私人编辑者标签不能随祖先被复制，导出后不得残留编辑者编号**。
样例为 **32 段在中文 / English / العربية 三种语境中严格交错**的合成页面，提供逐词核对与自动化测试。

> 边界声明：全部输入均为随题虚构的合成数据；只使用本机 `localhost` 静态服务；
> 不联网安装依赖、不访问外部站点/词典、不读取凭据、不上传任何数据。项目零第三方依赖。

---

## 1. 最快运行（浏览器入口）

需要 Python 3（macOS 自带）与一个现代浏览器（Chrome/Edge/Safari/Firefox 均可）。

```bash
cd <本工作区目录>
python3 -m http.server 8123 --bind 127.0.0.1
# 或： ./serve.sh 8123
```

然后浏览器打开：

- **核验台入口**：<http://127.0.0.1:8123/index.html>
- **浏览器自动化测试页**：<http://127.0.0.1:8123/tests.html>

> 必须经 HTTP 静态服务打开：页面使用 ES Module，`file://` 下模块会被浏览器 CORS 策略阻止。
> 端口被占用时换一个端口即可，例如 `python3 -m http.server 8200 --bind 127.0.0.1`。

打开 `index.html` 后会**自动执行全量 32 段修复版导出 + 逐词核验**，页面顶部应看到：

- 导出段落 `32/32`、词元约 700 个；
- 语言一致 `N/N`（绿色）、方向一致 `N/N`、读音一致 `N/N`；
- 编辑编号残留 `0 处`；
- 绿色横幅“修复版导出核验通过”；
- 下方每段可展开逐词表（词面 / 有效语言 源→导出 / 方向 / 读音 / 判定）。

可交互能力：

- 点击原页任意段落切换导出范围（默认全选 32 段），支持全选/清空、按段落筛选、仅看不一致、展开/折叠全部；
- 「① 导出修复版并逐词核验」：清除编辑标记 + 把原位置解析出的 `lang/dir` 物化盖写到每个导出段落；
- 「复现朴素导出（丢语境）」：只清编辑标记、不补语境，作为**负面对照**——阿拉伯语词会出现 `ar→und、rtl→ltr` 不一致，精确复现题面缺陷，证明核验测试有判别力；
- 「复制片段 HTML」「下载导出 .html」「下载核验报告 .json」；
- 勾选“高亮私人编辑标记”可在原页圈出编辑标签/属性。

## 2. 自动化测试与核验命令

### 2.1 Node 零依赖测试（正常 + 边界）

要求 Node ≥ 16（开发环境为 v16.13.0）。

```bash
node tests/node/run.js
# 或 npm test
```

预期结尾：`Node 测试结果：NN passed, 0 failed`，进程退出码 0。
覆盖：语言继承链/方向推导/分词/读音归一、编辑者属性与标签判定、文本擦洗、残留扫描误报边界、
32 段结构与中英阿循环、编辑标记基线、**按行内 lang 栈还原后对全部词元做读音表 100% 覆盖检查**。

### 2.2 浏览器真实 DOM 测试（端到端，生产代码路径）

方式 A（手动）：先启动静态服务，打开 <http://127.0.0.1:8123/tests.html>，
页面顶部应显示 `TEST_RESULT pass=18 fail=0`（共 18 组用例，内含数百条断言），每条用例列出 ✅/❌ 与错误堆栈；
结果同时写入 `window.__BROWSER_TEST_RESULTS__`，`document.title` 变为 `BROWSER_TESTS_PASS 18`。

方式 B（无头 Chrome 自动驱动，可选）：

```bash
node tests/node/headless-browser.js
# 或 npm run test:browser
# 可指定： CHROME_BIN=/path/to/Chrome PORT=8124 node tests/node/headless-browser.js
```

驱动会自行在 `127.0.0.1` 随机端口启动静态服务、调用本机 Chrome 无头模式：

- 跑 `/tests.html` 并解析 `TEST_RESULT pass=.. fail=..`；
- 对 `/index.html` 做入口冒烟（自动核验通过、残留 0、报告已渲染）；
- 任一失败退出码非 0，并把 DOM 转存到系统临时目录便于排查。

也可以直接用 Chrome 命令行抓取测试结果：

```bash
python3 -m http.server 8123 --bind 127.0.0.1 &
"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --headless=new --disable-gpu --no-sandbox \
  --virtual-time-budget=20000 --dump-dom \
  http://127.0.0.1:8123/tests.html | grep -o 'TEST_RESULT pass=[0-9]* fail=[0-9]*'
```

### 2.3 建议的人工核验清单

1. `index.html` 首屏汇总全部绿色、残留 `0 处`；
2. 展开 `P03`（阿语语境）：首词 `عند` 为 `ar / rtl / inda`，行内 `lang` 为 `en / ltr / /læŋ/`；
3. 展开 `P06`：行内中文 `逐/词/核/对` 均为 `zh-Hans / ltr`，拼音 `zhú cí hé duì`；
4. 展开 `P14`：行内英语 `Runtime` 保留，其内部嵌套的 `<editor-note>ED-14…</editor-note>` 已删除；
5. 展开 `P07/P31`：挂在 `<p>` 上的 `data-editor-id="ED-07/ED-31"` 已剥除，段落与普通正文保留；
6. 选择 `P03、P14、P31`（乱序点选亦可）导出：输出按文档序，报告通过、零残留；
7. 点「复现朴素导出」：`P03` 的 `عند` 显示 `ar→und / rtl→ltr` 不一致，而修复版为 `ar/rtl`；
8. 在导出源码中搜索 `editor`、`ED-`、`编辑者编号`、`<!--`：无任何编辑者编号/标记残留。

## 3. 实现原理（为什么能修好题面缺陷）

### 3.1 有效语言与方向（`src/core/langdir.js`，纯函数，Node/浏览器共用）

- **有效语言**：从词所在文本节点的父元素起沿祖先链取第一个非空 `lang`；`lang=""` 视为未声明并穿透；
  全链缺失为 `und`。这正是题面“段落继承外祖先语言，个别行内词又改回原语言”的规则。
- **书写方向**：链上最近的显式 `dir="ltr|rtl"` 优先；`dir="auto"`/空值不直接决定；
  无显式方向时按有效语言脚本推导（`ar/he/fa/ur/ps/sd/yi/ku/dv` → `rtl`，其余 → `ltr`）。
- **分词**：汉字按单字切分（逐字核对拼音），其他字母/组合标记序列为一个词，数字独立成词；
  标点空白仅作分隔。
- **读音**：随题合成表 `READINGS`（汉字拼音 / 阿语 ASCII 转写 / 英语 IPA），
  按“有效语言 + 词形”解析；查表时小写并归一阿拉伯语音符（如 `حلّان→حلان`），表键同样归一。

### 3.2 导出与核验流水线（`src/core/exporter.js`，真实 DOM）

1. 原页由 `src/core/sample-data.js` 的 32 条规格生成：`P01` 直接挂在 `<main lang="zh-Hans">` 下；
   `P02..P32` 各有 `<section lang/dir>` 语境容器；`P04` 额外包 `lang="" dir=""` 的 bridge 验证穿透；
   每段含行内 `lang/dir` 切换与分布在各处的编辑者标记。
2. 导出只**深拷贝选中的 `<p>`**，在副本上执行 `stripEditorTree`（原页不被修改）：
   - 整元素删除私人编辑标签（`editor-note`、`editor:xxx`）与 `editor-mark/editor-marker/…` 类标记元素；
   - 剥除所有 `data-editor-*`、`editor-*` 属性；若 `id` 值本身是编辑者编号也剥除；
     挂在保留段落上的编辑属性只剥属性、不删段落（如 P07/P31/P13）；
   - 删除全部 HTML 注释（私有注释通道不进入节选）；
   - 擦洗文本节点中的 `【编辑者编号：NN】`、`编辑者编号 N`、`ED-NN`、`editor id NN` 等模式。
3. **关键修复**：修复版把段落在原位置解析出的 `{lang, dir}` 显式 `setAttribute` 到导出的每个 `<p>`。
   节选因此自包含——即使被单独打开、粘贴到别处或进入无语言上下文的文档，阿语段仍为 `ar/rtl`、
   中文段为 `zh-Hans/ltr`、行内切换继续覆盖。**不克隆任何祖先容器**，祖先上的私人编辑标签
   因而不可能“跟着祖先一起被复制”。
4. 核验时把“清洗 + 语境物化后的源段落”作为期望，把导出片段经 `DOMParser` 重新解析（隔离于本应用
   自身的 `html lang` 继承）后逐词比对 `text/lang/dir/reading`，并做段落级归一化文本比对与
   8 条残留规则扫描；报告同时输出语言/方向/读音差异计数与耗时。
5. 预览使用带 `sandbox` 的隔离 `<iframe srcdoc>`，与“导出文件被单独打开”的环境一致。

### 3.3 测试分层

| 文件 | 运行方式 | 内容 |
| --- | --- | --- |
| `tests/node/run.js` | `node tests/node/run.js` | 零依赖运行器 + 15 组纯逻辑/数据/覆盖率用例（正常与边界） |
| `tests/browser/browser-tests.js` | 打开 `tests.html` | 18 组真实 DOM 端到端用例（含数百条断言）：32 段结构、手写 32 段期望语境表、标记基线、全量通过、产物清除、逐词抽查、嵌套/属性边界、非连续乱序子集、空选择、朴素导出负面对照、读音 100% 覆盖、3000ms 性能边界、入口文档冒烟 |
| `tests/node/headless-browser.js` | `node tests/node/headless-browser.js` | 自带静态服务 + 本机 Chrome 无头执行上述浏览器套件与入口冒烟 |

测试中的“真实”含义：浏览器套件直接解析 `sample-data.js` 生成的页面、直接调用生产模块
`exporter.js` 的 `runPipeline/verifyExcerpt/exportExcerpt`，并重新解析导出 HTML；
朴素导出用例故意断言失败发生在 `ar→und / rtl→ltr`，与修复版形成对照，避免“测试永远通过”的空转。

## 4. 目录结构

```
.
├── index.html                 # 核验台浏览器入口（UI 骨架）
├── tests.html                 # 浏览器测试页入口
├── serve.sh                   # 一键本地静态服务（127.0.0.1:8123）
├── package.json               # 仅脚本与 type:module，无依赖
├── README.md                  # 本文件
├── src/
│   ├── styles.css             # 全部样式（无外部字体/CDN）
│   ├── app.js                 # 核验台 UI 接线
│   └── core/
│       ├── langdir.js         # 语言继承/方向推导/分词/读音（纯函数）
│       ├── editor.js          # 编辑者标记识别/清除/残留扫描（纯函数 + DOM 清除）
│       ├── sample-data.js     # 32 段合成页面规格、HTML 生成器、合成读音表
│       └── exporter.js        # DOM 导出 + 重新解析 + 逐词核验流水线
└── tests/
    ├── node/run.js            # Node 零依赖测试
    ├── node/headless-browser.js # 无头 Chrome 驱动（自带静态服务）
    └── browser/browser-tests.js # 浏览器真实 DOM 测试套件
```

## 5. 故障排查

- **打开页面空白 / 控制台报模块 CORS**：没有用 HTTP 服务，或直接双击了 `index.html`（`file://`）。
  请用第 1 节的 `python3 -m http.server` 后访问 `http://127.0.0.1:端口/`。
- **8123 端口被占用**：`python3 -m http.server 8200 --bind 127.0.0.1` 或 `./serve.sh 8200`。
- **`node tests/node/run.js` 报 `Unexpected token 'export'`**：请在工作区根目录运行（根目录
  `package.json` 声明了 `"type": "module"`）；Node 需 ≥ 16。
- **无头驱动找不到 Chrome**：设置 `CHROME_BIN=/path/to/chrome`，或直接手动打开 `tests.html` 查看结果。
- **Safari 下复制按钮不可用**：页面已内置 `execCommand('copy')` 回退；也可直接在“导出源码”页手动选择复制，
  或使用“下载导出 .html”。

## 6. 数据与合规说明

- 样例中的人名式编辑编号（`ED-000…ED-999`）、编辑者标签、32 段文本、读音表全部是**为本任务手写的合成数据**，
  不对应任何真实页面或真实个人；
- 前端不包含任何外部 URL、CDN、字体或统计脚本；`package.json` 无依赖，不需要 `npm install`；
- 所有处理均在本机浏览器/Node 内完成；下载的 HTML/JSON 由浏览器本地 Blob 生成；
- 本项目只实现题面要求的本地导出保真与防御性数据最小化核验，不涉及任何漏洞利用、过滤绕过或外部探测。
