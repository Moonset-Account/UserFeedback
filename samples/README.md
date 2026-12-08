# 合成样例发布目录说明（随题构造，全部为虚构输入）

本目录是对飞书题面场景的**纯合成**复刻：两个子站（`alpha` / `beta`）嵌入同一个业务组件
`feedback-widget`，资源入口一律使用带目录的相对路径，链接附带查询串与页内标记。
所有内容只在本机 localhost 静态服务下使用，不含真实站点、真实源码、凭据或外部地址。

## 目录结构

```
samples/
├── precheck.config.json        # 预检策略：profile、入口、站点标识、禁止类别、负向探针、期望断言
├── release-bad/                # 题面“核对前”样例：含合计 4 个本应缺席却仍可下载的资源（19 个文件）
│   ├── alpha/                  # 子站 A
│   │   ├── index.html           # 可见入口 A1（含 ?v= 查询串、#brand/#top 标记、二级页链接）
│   │   ├── pages/guide.html    # 可见入口 A2（深层目录：../assets 与 ../../shared）
│   │   ├── assets/
│   │   │   ├── css/site.css     # @site: alpha
│   │   │   ├── js/app.js        # @site: alpha
│   │   │   ├── shared/widget.js # 同一业务组件的 Alpha 构建（@site: alpha，关键内容核验对象）
│   │   │   ├── shared/widget.css
│   │   │   ├── shared/widget.js.map   ★ 越界资源 1：与 widget.js 同名的“内部定位包”（合成源码映射）
│   │   │   ├── lab/widget-experiment.js ★ 越界资源 2：未启用试验件（实验开关 off，无入口引用）
│   │   │   └── img/logo.svg     # 含 @site: alpha
│   │   └── ...
│   ├── beta/                    # 子站 B（结构与 Alpha 对称，标识 @site: beta）
│   │   ├── assets/shared/widget.js.map      ★ 越界资源 3：Beta 同名内部定位包
│   │   └── assets/lab/widget-experiment.js    ★ 越界资源 4：Beta 未启用试验件
│   └── shared/ui-kit.css        # 两子站经 ../../shared/ 共同引用的中立共享样式
├── release-clean/              # 整改后样例：移除上述 4 个文件（15 个文件），预检应 0 发现
└── fixtures/                   # 边界/防御夹具
    ├── boundary/               # 多级相对目录 + 查询串 + fragment + &amp; 实体（应通过）
    ├── broken/                 # 引用 assets/missing.js（应报 REF_BROKEN）
    ├── mismatch/               # Alpha 入口加载 @site: beta 的组件（应报 CONTENT_MISMATCH）
    └── external/               # 含 https://external.test/... 引用（应拦截且不发起请求）
```

## 题面四要素与本样例的对应

| 题面描述 | 合成实现 | 预检代码 |
| --- | --- | --- |
| 相同业务组件嵌在两个子站 | `alpha/assets/shared/widget.js` 与 `beta/assets/shared/widget.js` 同源组件、按站构建 | `requireStampGlobs` + `@site:<id>` 一致性校验（`src/core/engine.mjs`） |
| 资源入口带有相对目录 | `./assets/...`、`../assets/...`、`../../shared/...`、深层 `pages/` | `src/core/resolve.mjs` 以页面 URL 为基址解析并做发布根 containment |
| 链接附查询串或页内标记 | `widget.js?v=1.4.0-alpha`、`style.css?v=1#theme`、`pages/guide.html#faq` | 请求 URL 保留 query、剥离 fragment；资源身份按 pathname 与目录清单比对 |
| 合计四个本应缺席的资源仍可下载 | 每站 1 个 `widget.js.map`（旁边同名内部定位包）+ 1 个 `lab/widget-experiment.js`（未启用试验件） | 目录清点 + `forbiddenRules` glob + `negativeProbes` 逐个 GET，2xx 即判违规 |
| 页面实际引用资源都能下载 | 全部 HTML/JS/CSS/SVG 引用 | 并发 HTTP 核验，非 2xx → `REF_BROKEN` / `ENTRY_UNREACHABLE` |
| 内容对应当前站点 | 每个站点构建含 `@site: alpha|beta` | 标识不一致 → `CONTENT_MISMATCH`；关键资源缺标识 → `CONTENT_MARKER_MISSING` |
| 公开发布目录只能含可达静态资源 | 目录递归清点 + 引用闭包 | 不在闭包且非禁止类别 → `ORPHAN_RESOURCE`；禁止类别 → 对应越界 code |

> 说明：题面中的“内部定位包”在本合成样例中以**同名源码映射包** `widget.js.map` 具象化
> （文件内 `x-package-kind: "internal-locator-package"` 与合成 `sourcesContent` 仅用于说明映射关系）；
> “未启用试验件”以 `assets/lab/widget-experiment.js` 具象化（文件头标注 `@experiment-enabled: false`）。
> 这两类文件均为随题合成，不对应任何真实项目、真实源码或真实 source map。

## 如何直接核对四个资源确实可下载

先启动服务（在仓库根目录）：

```bash
node scripts/serve.mjs        # 或 python3 scripts/serve.py
```

然后浏览器或 curl 逐个访问（核对前样例应全部 `200`）：

```bash
curl -i http://127.0.0.1:8123/samples/release-bad/alpha/assets/shared/widget.js.map
curl -i http://127.0.0.1:8123/samples/release-bad/alpha/assets/lab/widget-experiment.js
curl -i http://127.0.0.1:8123/samples/release-bad/beta/assets/shared/widget.js.map
curl -i http://127.0.0.1:8123/samples/release-bad/beta/assets/lab/widget-experiment.js
```

对 `release-clean` 中同样四条路径应全部 `404`。也可以直接运行 `node scripts/verify.mjs`
查看带断言的完整核验输出。
