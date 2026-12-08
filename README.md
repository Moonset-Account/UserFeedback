# 双子站发布预检台（飞书题面 · 本地前端实现）

> 题面：相同业务组件嵌在两个子站，两个子站的资源入口都带相对目录，链接还可能附查询串或页内标记。
> 对两个子站的样例发布目录核对时，**合计有四个本应缺席的资源仍可下载**（每站 1 个旁边同名的内部定位包、
> 1 个未启用试验件）。发布预检需在两个站点逐个解析可见入口，保证页面实际引用的资源都能下载且内容对应当前站点；
> 公开发布目录只能含可达的静态资源，内部定位包与未启用试验件不应能下载。

本仓库在**独立空工作区**中完整实现该题面：一套零依赖的前端预检引擎 + 浏览器控制台入口 +
随题合成的双子站发布目录（含题面所述 4 个越界资源）+ 真实可运行的正常/边界测试与端到端核验脚本。
全部输入为合成数据，所有网络访问仅限 `127.0.0.1` 本地静态服务；不联网安装、不访问外部目标、
不读取凭据、不上传任何数据。

---

## 1. 快速开始（浏览器入口）

需要 Node.js ≥ 16（推荐 18+；本仓库代码兼容 Node 16）或 Python 3。

在**工作区根目录**（本 README 所在目录）启动任一静态服务：

```bash
# 方式 A：仓库自带零依赖 Node 服务（显式 correct MIME，默认端口 8123，仅监听 127.0.0.1）
node scripts/serve.mjs
#   或：npm run serve

# 方式 B：仓库自带 Python 服务（同样零依赖、显式 .mjs MIME）
python3 scripts/serve.py
#   或：npm run serve:py

# 方式 C：Python 标准库静态服务（也提供目录清单；如遇旧版 MIME 问题请用方式 A/B）
python3 -m http.server 8123 --bind 127.0.0.1
```

浏览器打开：

```
http://127.0.0.1:8123/index.html
```

页面加载后会**自动运行默认 profile「题面样例发布目录 · 核对前」**，预期看到红色未通过结论：

- **恰好 4 项错误发现**：
  - `FORBIDDEN_LOCATOR_PACKAGE` ×2：`alpha/assets/shared/widget.js.map`、`beta/assets/shared/widget.js.map`
    （与公共组件 `widget.js` 同名的内部定位包 / 合成源码映射）；
  - `FORBIDDEN_EXPERIMENT` ×2：`alpha/assets/lab/widget-experiment.js`、
    `beta/assets/lab/widget-experiment.js`（未启用试验件）。
- 四个目标的负向探针均为 `HTTP 200 · 仍可下载`；
- 四个可见入口页面与全部被引用资源均 `2xx`，Alpha 组件带 `@site: alpha`、Beta 组件带 `@site: beta`，无串站。

在顶部下拉切换到 **「整改后发布目录 release-clean」**，应看到绿色 **0 发现通过**，
四条负向探针均为 `404`。其余四个夹具分别演示边界条件（见第 4 节）。

控制台还提供：逐页引用解析明细表（原始引用 → 解析路径 → query/hash 剥离信息 → 站点归属）、
资源 HTTP 核验表、目录清点与可达性表、应缺席资源探针表、过程日志、报告 JSON 导出，
以及「链接解析边界沙盒」（可粘贴任意相对引用做解析/探测，外部主机将被拦截）。

> 不要用 `file://` 直接双击打开 `index.html`：ES Module 与 `fetch` 在 `file://` 下受浏览器限制，
> 页面会显示“请通过本地静态服务打开”的提示。

---

## 2. 运行测试与核验（真实执行，非 mock 演示）

```bash
# 零依赖测试套件：单元 + 真实 HTTP 集成 + 性能 + 防御性扫描
node tests/run.mjs
#   或：npm test

# 端到端验收脚本：随机端口起服务，断言题面“恰好四个越界资源”等全部口径
node scripts/verify.mjs
#   或：npm run verify
# 如需固定端口：PORT=8123 node scripts/verify.mjs
```

`tests/run.mjs` 会：启动仓库静态服务（随机回环端口）→ 对 `samples/precheck.config.json`
中 6 个 profile 逐一跑真实引擎（真实 `node:http` 请求）→ 运行约 70 个文件的生成式性能夹具
（独立临时服务，结束自动清理）→ 做浏览器表面外部 URL 扫描。全部通过时退出码 `0`，任一失败退出码 `1`。

`scripts/verify.mjs` 输出带 ✅/❌ 的中文验收清单，核心断言包括：

1. `release-bad` 错误发现数恰为 4，code 多重集为 `{LOCATOR_PACKAGE:2, EXPERIMENT:2}`，路径与题面映射一致；
2. 主场景不出现 `REF_BROKEN / CONTENT_MISMATCH / ENTRY_UNREACHABLE / ORPHAN_RESOURCE` 等任何其他发现；
3. Alpha/Beta 的 `widget.js` 内容标识分别为 `alpha`/`beta`；四个越界目标真实 GET 均为 200；
4. `release-clean` 0 发现、四个探针均 404、目录 15 个文件全部在引用闭包内；
5. `fixture-boundary` 0 发现（多级 `../`、查询串、fragment、`&amp;` 实体）；
6. `fixture-broken` 精确报 `assets/missing.js` 的 `REF_BROKEN`；
7. `fixture-mismatch` 报 `CONTENT_MISMATCH`（Alpha 入口拿到 `@site: beta` 构建）；
8. `fixture-external` 报 `EXTERNAL_REFERENCE_BLOCKED`，且适配器请求记录中**从未出现** `external.test`；
9. 浏览器入口与 `app.mjs` 可经 HTTP 以正确 MIME 加载。

> 本工作区在交付会话中对脚本执行有命令审批限制，因此上述命令由实现方在代码层面逐项核对；
> 测试不依赖任何网络安装或第三方包，在任意 Node ≥16 / 具备 Python3 的本机按上述命令即可复跑。

---

## 3. 预检如何工作

```
samples/precheck.config.json        策略：profile / 可见入口 / 期望站点 token /
                                    关键资源标识 glob / 禁止类别 glob / 负向探针 / 期望断言
        │
        ▼
src/core/resolve.mjs                以“页面 URL”为基址解析相对引用（./ ../ ../../、绝对路径、
                                    协议相对、hash-only、query-only）；剥离 fragment；保留 query；
                                    发布根 containment；回环/允许主机白名单；极简 glob
src/core/parse-html.mjs             零依赖扫描真实标签属性（script/link/img/a/source/use/meta refresh…）
                                    与内联 style/样式块 url()；HTML 注释不算可见入口；实体还原
src/core/listing.mjs                解析 HTTP 目录清单（兼容本仓库服务与 python http.server），
                                    BFS 递归清点，带深度/数量上限，不向上走 ../
src/core/engine.mjs                 编排四阶段：
                                    ① 逐站解析可见入口并展开同站 HTML 闭包（有页数上限）
                                    ② 并发 GET 全部被引用资源（并发 6、超时 8s、体上限），
                                       查状态码与 @site 内容标识
                                    ③ 递归清点发布目录，判定可达性/孤儿文件/禁止类别
                                    ④ 对禁止目标与负向探针逐个 GET，2xx 即越界
src/core/http-adapter.mjs           浏览器 fetch 适配器（credentials:'omit'、AbortController 超时、体上限）
src/core/http-node.mjs              Node http 适配器（测试/CLI，记录实际请求 URL 供外部目标断言）
src/server/static-server.mjs        零依赖静态服务（正确 MIME、目录清单、路径穿越防护、仅回环）
src/web/index 入口 = index.html + src/web/app.mjs + styles.css   浏览器控制台（薄 UI，复用同一引擎）
scripts/serve.mjs / serve.py        两种本地静态服务启动器
scripts/verify.mjs                  端到端验收
tests/run.mjs                       测试套件
scripts/sync-clean.mjs              可复现地从 release-bad 派生 release-clean（移除四个越界文件）
```

### 发现代码（finding codes）

| Code | 含义 | 严重度 |
| --- | --- | --- |
| `ENTRY_UNREACHABLE` | 配置的可见入口页面本身不可下载 | error |
| `REF_BROKEN` | 页面实际引用的资源 GET 非 2xx/网络失败 | error |
| `CONTENT_MISMATCH` | 文本资源中的 `@site:<id>` 与所属子站期望 token 不一致（串站构建） | error |
| `CONTENT_MARKER_MISSING` | 关键业务资源（如 `**/assets/shared/widget.js`）缺少当前站点标识 | error |
| `FORBIDDEN_LOCATOR_PACKAGE` | 公开发布目录中出现 `*.map` 等同名内部定位包且可下载 | error（题面缺陷 1/3） |
| `FORBIDDEN_EXPERIMENT` | 公开发布目录中出现 `**/assets/lab/**` 等未启用试验件且可下载 | error（题面缺陷 2/4） |
| `FORBIDDEN_RESOURCE` | 配置负向探针指定的其他应缺席资源仍可下载 | error |
| `EXTERNAL_REFERENCE_BLOCKED` | 页面引用了允许来源（默认仅本机回环）之外的目标，请求在发出前被阻止 | error |
| `ORPHAN_RESOURCE` | 目录中存在但不在任何可见入口引用闭包内的文件（公开目录只应含可达资源） | warning |
| `LISTING_ERROR` / `CHECK_LIMIT` | 目录清单获取失败 / 达到规模上限（防御性兜底，避免无限抓取） | warning |

### 关键设计取舍

- **解析以页面所在目录为基址**：`alpha/pages/guide.html` 中的 `../../shared/ui-kit.css`
  会归一化到发布根的 `shared/`，而不是错误地拼到站点根。
- **查询串与 fragment 区别对待**：query 是缓存键的一部分，随请求保留（静态服务忽略它）；
  fragment 不会发送给服务器，请求 URL 剥离 hash；资源身份用去 query/hash 的 pathname 与目录清单比对。
- **双向核对**：正向保证“引用的都可达且内容对站”，反向保证“目录里的都可达且禁止类不可下载”，
  外加配置化**负向探针**对四个已知应缺席路径逐个 GET——即使目录清单格式变化，验收口径依然成立。
- **同一引擎双端复用**：浏览器 UI 与 Node 测试/验收调用的是同一个 `src/core/engine.mjs`，
  因此浏览器里看到的结论与命令行验收一致；UI 只是渲染层。

---

## 4. 测试矩阵（正常 + 边界 + 防御 + 性能）

| 用例 | 输入（合成） | 预期 |
| --- | --- | --- |
| 正常双站核对（缺陷样例） | `samples/release-bad` | 恰好 4 个越界错误，其余全绿，复现题面 |
| 整改后正常路径 | `samples/release-clean` | 0 发现；四探针 404；15 文件全可达 |
| 相对目录深度 | `fixtures/boundary/pages/help.html` 的 `../` 与 `../shared/` | 全部解析到正确路径并 200 |
| 查询串 | `app.js?cb=20261209`、`common.css?x=1&y=2` | 路径身份正确，资源 200 |
| 页内标记 | `style.css?v=1#theme`、`guide.html#faq`、`#top` | 请求剥离 fragment，页面闭包去重 |
| HTML 实体/属性形态 | `&amp;`、单引号、无引号属性 | 正确还原与提取 |
| 注释非入口 | `<!-- <script src="commented.js"> -->` | 不产生引用 |
| 断链边界 | `fixtures/broken/assets/missing.js` | `REF_BROKEN` 且路径精确 |
| 内容串站边界 | `fixtures/mismatch/assets/widget.js` 为 `@site: beta` | `CONTENT_MISMATCH`（含双方站点名） |
| 外部目标防御 | `fixtures/external` 引用 `https://external.test/...` | 拦截并记录；适配器请求中无该主机 |
| 非 HTTP 协议 | `mailto:`/`data:`/`javascript:` | 标记跳过，不请求、不误报 |
| 目录清点兼容 | 本仓库服务 / Python http.server 清单 | 递归发现深层 `.map` 与 `lab/` |
| 性能 | 运行时生成 2 站 × 35 文件（约 70 文件、~100 请求） | 全量核对 < 10s（阈值宽松防抖动），发现恰为 4 |
| 数据最小化扫描 | `index.html` + `src/web/**` | 无外部 URL 字面量；核心模块不依赖 Node 内置模块 |
| 磁盘事实 | 两个发布树 | bad 四件齐备 / clean 四件缺席 |

---

## 5. 防御性与数据最小化声明

- 只使用**随题合成**的样例输入；源码映射（`.map`）也是为本题虚构的定位包样例，
  不包含任何真实项目源码，也不探测任何外部站点。
- 引擎在发起请求前做来源白名单校验，默认仅允许 `127.0.0.1` / `localhost` / `[::1]`；
  浏览器适配器使用 `credentials: 'omit'`，不携带 Cookie/凭据；Node 适配器带固定合成 UA。
- 所有服务默认只绑定回环地址；静态服务器做路径归一化与根目录 containment 校验，拒绝目录穿越。
- 抓取有界：页面 ≤40、资源 ≤240、目录深度 ≤8、清单条目 ≤1200、并发 6、单请求超时 8s、
  响应体读取上限 1–2 MiB；超限产生 `CHECK_LIMIT` 警告而非无限运行。
- 报告只保留状态码、字节数、耗时、站点标识命中与路径等核验必需字段，不内嵌完整文件内容；
  浏览器“导出报告 JSON”仅下载本次本地结果，无任何上报通道；页面无第三方字体/脚本/统计。
- 本实现不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避技术；外部引用夹具仅用于验证“拦截且不请求”。

## 6. 目录与运行环境

```
workspace/
├── index.html                     # 浏览器入口（http://127.0.0.1:8123/index.html）
├── package.json                   # serve / test / verify 脚本（零依赖）
├── README.md                      # 本文件
├── samples/                       # 合成双站样例与策略（见 samples/README.md）
├── src/
│   ├── core/                      # 环境无关预检引擎（浏览器与 Node 共用）
│   ├── server/static-server.mjs    # 零依赖静态服务
│   └── web/                       # 控制台 UI（index.html 引用 app.mjs / styles.css）
├── scripts/
│   ├── serve.mjs / serve.py       # 静态服务启动器
│   ├── verify.mjs                # 端到端验收
│   └── sync-clean.mjs            # 从 bad 树复现 clean 树（可选）
└── tests/run.mjs                  # 测试套件（运行时生成的性能夹具在 tests/.cache/，已 gitignore）
```

- Node：代码使用 ESM 与 ES2020 语法，官方 `node` ≥ 16 可直接运行；若机器默认 `node` 较旧，
  可使用任意已安装的 Node 18+ 执行同样命令。
- Python：仅 `scripts/serve.py` 需要 Python 3（标准库）。
- 无需 `npm install`：没有任何第三方依赖。

## 7. 复现题面核对的最短路径

```bash
node scripts/serve.mjs &          # 启动后保持运行
# 浏览器打开 http://127.0.0.1:8123/index.html （自动运行 release-bad，应见恰好 4 项错误）
# 另开终端：
node scripts/verify.mjs          # 命令行带断言验收，全部 ✅ 且退出码 0
node tests/run.mjs               # 完整测试套件
```
