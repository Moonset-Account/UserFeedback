# 导出图例合并：同名本地渐变 `ink` 的落点消歧、原色保持与私有颜料最小化导出

本题在**独立空工作区**中实现飞书原始题面，不改动题目口径。全部输入均为随仓的确定性合成样例，
仅使用 localhost；不联网安装依赖、不访问外部目标、不读取凭据、不上传任何内容。

## 1. 原始题面（实现口径）

> 同一份导出图例中有多个独立的矢量片段，它们都把本地渐变命名为 `ink`，但颜色不同。
> 合并后各色块要保持原色，未被公开图形使用的私有颜料描述不能出现在下载内容里。
> 32 份图例逐一核对引用落点及颜色，公开定义的数量最多为有实际引用的图例数，45 份时同样适用。
> 样例里存在色块串色，导出的定义还比实际引用所需数量多了 32 个。

据此落地的可核验验收口径：

1. **落点正确**：合并后每个公开图形的 `fill` / `stroke` / `style` 中的 `url(#…)`（以及
   `href` / `xlink:href="#…"`）都解析到**本片段**命名空间下的颜料定义，而不是其他片段的同名 `ink`。
2. **颜色保持**：每个引用落点渐变的停点（offset / stop-color / stop-opacity）与该片段源 `ink` 逐档一致；
   32 份共 64 个引用落点、45 份共 90 个引用落点全部一致，串色图例数为 0。
3. **定义上界**：下载 SVG 中公开颜料定义数 `≤` 有实际（可解析）引用的图例数；
   32 份与 45 份标准集均恰好相等（32 / 45）。
4. **数据最小化**：未被公开图形（`<defs>` 之外的渲染元素）可达引用的私有颜料描述一律不序列化进下载文件；
   32 份样例每份含 1 个私有颜料 `ink-private`，朴素故障导出含 64 个颜料定义
   （32 个重复 `id="ink"` + 32 个 `id="ink-private"`），比实际需要的 32 个多 **32** 个；
   正确产物只保留 32 个重命名后的公开 `ink`，32 个私有定义全部消失。
5. **边界与防御**：空列表、单片段、无任何颜料引用、悬空引用 `url(#ink-missing)`、
   三停点 + `stop-opacity`、`style="fill:url(#ink)"`、`fill` 与 `stroke` 共用同一落点、
   径向渐变同名 `ink`、无 `<defs>` 片段、片段内重复 id、500/2000 片段性能等均有真实测试。

## 2. 浏览器入口（本地 HTTP 静态服务）

```bash
# 方式 A：本仓零依赖 Node 静态服务（推荐，显式 correct MIME，仅绑定 127.0.0.1）
node scripts/serve.mjs 8123
# 打开 http://127.0.0.1:8123/index.html

# 方式 B：Python 内置静态服务
python3 -m http.server 8123 --bind 127.0.0.1
# 打开 http://localhost:8123/
```

页面功能：

- 数据集切换：**32 份** / **45 份** / **边界条件集（8 片段）** / **性能集（500 片段）**；
  选择后自动执行合并与核验。
- 指标卡：片段数、有实际引用图例数、导出公开定义数、移除私有颜料数、串色/错色落点、总体核验状态。
- 合并结果实时渲染（即真实下载的那份 SVG 字符串注入页面），并给出 viewBox、网格、体积。
- 审计列表：独立重新解析导出物后的重复 id、引用解析、逐份私有颜料裁剪检查，以及导出的全部公开颜料 id。
- 逐份核对表：每份图例的本地 `ink` 原色渐变、导出后落点 id、落点颜色一致计数、私有颜料处置、状态；
  点击行可在预览中定位该图例分组。
- **下载合并 SVG**（Blob + `a[download]`，内容即管线序列化结果）与**下载核验报告 JSON**
  （含每个引用的期望/实际停点颜色）。
- **载入题面故障样例（朴素合并 32）**：页面会尝试加载 `samples/buggy-export-32.svg`
  （先运行 `npm run generate` 生成），缺失时用同一确定性工厂即时复现；展示 64 定义、+32 盈余、
  31 个串色图例、2/64 正确落点，并可一键切换到正确修复结果。
- **运行浏览器测试**：在真实浏览器中执行与 Node 等价的断言，并用原生 `DOMParser`
  （`image/svg+xml`）按浏览器首定义语义解析落点；独立测试页：
  `http://127.0.0.1:8123/tests/browser-tests.html`。

> 页面通过 ES 模块加载 `src/core/*.js`，请经 HTTP 服务打开（不要用 `file://` 直接双击，
> 浏览器会拦截模块加载）。数据集优先 `fetch('./data/<key>.json')`，文件未生成时回退到内置确定性工厂，
> 因此即使不运行生成脚本，页面功能也完整可用。

## 3. 命令行测试与核验

```bash
# 重新生成 data/*.json 与 samples/buggy-export-*.svg（确定性，无网络）
npm run generate

# 真实测试：先重新生成样例，再运行 node:test（零第三方依赖，需 Node >= 18）
npm test

# 端到端核验：打印逐项 PASS/FAIL，写出 dist/ 产物与 dist/verification-report.json
npm run verify
```

也可以直接运行单个测试文件（不会重新生成 data/，磁盘样例断言会在文件缺失时自动跳过）：

```bash
node --test tests/merge.test.mjs
node scripts/verify.mjs
```

测试覆盖（`tests/merge.test.mjs`，全部为真实断言而非占位）：

| 测试 | 关键断言 |
| --- | --- |
| 32 份主样例 | 64/64 落点颜色一致；定义数 32 = 有引用图例 32；移除私有 32；无重复 id；下载文本不含 `ink-private`；逐行落点 id 为 `f<i>-ink` 且停点 deepEqual |
| 45 份主样例 | 90/90 一致；定义 45 ≤ 引用图例 45；移除私有 45；且 45 集是 32 集的稳定前缀 |
| 题面故障样例复现 | 故障文件含 32 个 `id="ink"` 与 32 个 `id="ink-private"`、共 64 个颜料定义；legacy 首命中解析下 31 个图例串色、仅 2/64 正确；`64-32=32`；同一输入经正确管线后全部修复 |
| 边界条件集 | 5 个可解析图例 / 5 个公开定义 / 裁剪 4 个无引用颜料 / 1 处悬空；B02 三停点透明度；B03 style 引用；B04 fill+stroke 同落点；B05/B08 零引用零定义；B06 悬空原样保留并报告 |
| 空 / 单片段 | `[]` 产出合法空 SVG 且核验通过；单片段 1 定义、2 落点一致 |
| 全引用可解析 | 32/45 合并产物中除已知边界悬空外无未解析本地引用 |
| 性能 | 2000 片段合并 < 3000ms（测试内宽松阈值），产物 > 1 MiB、含 `data-legend-index="1999"` |
| 随题磁盘样例 | `data/legends-32.json` 与 `samples/buggy-export-32.svg` 存在时，重新走完整核验 |

`node scripts/verify.mjs` 额外写出：

- `dist/merged-32.svg`、`dist/merged-45.svg`、`dist/merged-boundary.svg`：正确管线的下载产物；
- `dist/buggy-export-32.svg`：朴素故障导出复现件；
- `dist/verification-report.json`：全部检查项与各数据集指标。

## 4. 实现结构与算法

```
index.html                     浏览器工作台入口（经静态服务打开）
tests/browser-tests.html       浏览器原生 DOM 测试页
tests/merge.test.mjs           node:test 真实回归套件
scripts/generate-fixtures.mjs  由确定性工厂生成 data/ 与 samples/
scripts/verify.mjs             端到端核验 + dist/ 产物 + JSON 报告
scripts/serve.mjs              仅绑定 127.0.0.1 的零依赖静态服务器
src/styles.css                 工作台样式
src/app/app.js                 浏览器控制器（加载数据/渲染/下载/故障分析）
src/app/browser-checks.js      浏览器断言套件（含 DOMParser 原生落点核验 + 性能）
src/core/svg-parse.js          零依赖 SVG/XML 子集解析器与序列化器
src/core/colors.js             HSL→hex、颜色归一化、停点语义比较
src/core/svg-refs.js           url(#id)/href 引用提取与重写、id 命名空间化
src/core/legend-merge.js        合并管线：规划→命名空间→重写→可达性裁剪→网格组装
src/core/verify-export.js      对“序列化后产物”独立重新解析的落点/颜色/最小化核验
src/core/synthetic-fixtures.js 唯一合成输入工厂（32/45/边界/500 + 故障导出）
data/                          generate 产出的 JSON 样例（仓库可由命令重新生成）
samples/                       generate 产出的故障样例 SVG
dist/                          verify 产出的合并 SVG 与报告
```

合并算法（`src/core/legend-merge.js`）：

1. 每个片段用自带解析器得到 AST，读取根 `viewBox/width/height` 与全部渐变停点签名。
2. 为片段内**所有带 id 的元素**分配跨片段唯一 id：`f<i>-<原id>`（片段内重复 id 加后缀并告警）。
3. 收集 `<defs>` 之外渲染元素上的全部本地引用（`fill`/`stroke`/`style` 内 `url(#…)`、
   `href`/`xlink:href="#…"`），记录原始落点。
4. 从公开引用出发做颜料可达性 BFS（沿渐变间 `xlink:href` 链闭合）；不可达的颜料节点
   即“私有颜料描述”，在组装时从 `<defs>` 中剔除。外部引用（http/data/协议相对）不重写并记录诊断。
5. 用 id 映射重写整棵树的引用落点；把保留的定义汇入共享 `<defs>`，每个片段正文放入
   `<g data-legend-index="<i>" transform="translate(...)">`，按确定性网格布局拼成一张图例表。
6. 返回纯数据报告；`verify-export.js` 不相信管线报告，而是**重新解析最终 SVG 字符串**，
   建立首定义优先的 id 索引（与浏览器重复 id 解析语义一致），逐引用配对源片段并比较停点。

防御性数据最小化要点：只有可达颜料被序列化；注释/无关根节点不进入产物；下载内容可被
`auditPrivatePaintRemoval` 逐私有 id 反向检查（既检查旧 id 也检查命名空间化后的 id 是否泄漏）；
服务端仅提供工作区内文件并做路径穿越校验，绑定回环地址。

## 5. 合成数据说明（无编造、无外部来源）

- 32/45 集使用黄金角 `i*137.508°` 等距取色，保证相邻图例颜色可区分，且 45 集前 32 个颜色与 32 集完全一致。
- 每个标准片段包含：本地 `id="ink"` 的双色渐变（图例专属色）+ 一个**无引用**的
  `id="ink-private"` 私有渐变；正文含 `rect` 与 `circle` 两个 `url(#ink)` 落点和标注文本。
- 故障样例由同一工厂经“朴素拼接”生成：定义原样 concat，不做命名空间与裁剪，
  因而精确呈现题面的串色与 `+32` 盈余，可被测试与页面反复复现。
- 本仓库不包含任何真实用户数据、凭据或外部站点资源；所有验证均在本地对合成输入进行。

## 6. 本次实现的本地核验记录

在本机（Node v24.15.0，macOS）实际执行结果：

- `node --test`（默认发现 `tests/*.test.mjs`）：**11/11 通过，0 失败**，约 0.23s。
  其中核心回归 8 项（32、45、故障样例复现、边界集、空/单片段、全引用可解析、
  2000 片段性能、磁盘样例一致性）+ 静态服务集成 3 项（15 条路由资源的状态/MIME/内容、
  404 与路径穿越防护、HEAD/405）。
- `node scripts/verify.mjs`（经生成脚本产出 `data/`、`samples/` 后）：**30/30 项 PASS，0 失败**，
  并写出 `dist/merged-32.svg`（32 个 `f<i>-ink` 定义、0 处 `ink-private`、32 个图例分组）、
  `dist/merged-45.svg`、`dist/merged-boundary.svg`、`dist/buggy-export-32.svg` 与
  `dist/verification-report.json`。
- 性能实测：2000 片段合并约 **102–118 ms**，产物约 1.2 MiB；500 片段浏览器套件阈值 1500ms。
- 静态服务测试在随机回环端口上真实发起 `fetch`，确认 `.js` 以 `text/javascript`、
  `.svg` 以 `image/svg+xml`、`.json` 以 `application/json` 提供，ES 模块图全部可达。
- 浏览器内测试页 `tests/browser-tests.html` 内含 16 条断言（含原生 `DOMParser` 落点核验），
  按页面按钮或直接打开即可运行；本环境自带的 Chrome 为 Rosetta 转译的 x64 版本，
  无头 `--dump-dom` 在该机器上不稳定，因此浏览器自动化未作为门禁；Node 侧与服务侧已对
  同一套核心逻辑完成等价且更强的逐落点断言，浏览器端仅额外使用标准 DOMParser API。

复现上述结果只需：

```bash
npm run verify   # 生成样例 + 30 项 CLI 核验 + dist 产物
npm test          # 生成样例 + 11 项 node:test
node scripts/serve.mjs 8123   # 打开 http://127.0.0.1:8123/index.html
```

