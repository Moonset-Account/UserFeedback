# 色票检索页 · 索引分页与缩略图按需加载（修复 + 核验套件）

本题要求实现一个**色票检索页**：索引每页 7 张、缩略图各 4 KiB；检索逐页读取索引，
在**首个命中页**停止（索引不得越过该页）；结果窗口只露出**命中项**与它**在同页的直接后继**
（命中在页末时仅一张；无命中时明确结束）。关键性能约束是：

> 自首次打开到结果可读，**缩略图的实际响应数必须正好等于这次能看见的张数**
> （公开样例为 2 份；页末命中为 1 份；无命中为 0 份）。

公开输入样例与期望：

| 输入示例 | 可观察结果 |
| --- | --- |
| 第 3 页（从 0 起）页内 2 号命中，该页两张结果是 35 和 36。 | 缩略图 2 份，索引 4 页。 |

本仓库用**纯合成数据 + 本机 localhost** 完整实现该题面，并提供可真实运行的正常/边界测试
与三层计数交叉核验（页面 Resource Timing / CDP 网络事件 / 服务端计数）。不联网安装、
不访问外部目标、不读取凭据、不上传任何数据。

## 目录结构

```
.
├── index.html                     # 工作区根入口（仅在“根目录起静态服务”时跳转到 public/index.html）
├── server.js                      # 零依赖 Node 本地 HTTP 服务：静态入口 + 索引 API + 4KiB 缩略图 + 计数
├── package.json                   # 脚本：start / test(4 文件 29 项) / test:browser / test:static / browser:check / gen:thumbs
├── public/
│   ├── index.html                 # 浏览器主入口（搜索框 + 12 个场景按钮 + 核验面板，使用相对路径）
│   ├── styles.css
│   ├── favicon.svg
│   ├── js/
│   │   ├── core.js                # 单一事实源：合成目录、分页、检索规划、场景契约、4KiB SVG 构造
│   │   └── app.js                 # 浏览器控制器：正确模式（默认）与对照模式
│   └── thumbs/                    # 45 张随附 SVG，每张严格 4096 字节（可用 npm run gen:thumbs 重建）
├── tools/
│   ├── make-thumbnails.mjs        # 生成 public/thumbs/card-*.svg（各 4096 字节）
│   ├── cdp-browser.mjs            # 零依赖 Chrome DevTools Protocol 驱动（系统 Chrome）
│   └── browser-check.mjs          # 浏览器矩阵核验 CLI（npm run browser:check）
├── test/
│   ├── core.test.js               # 纯逻辑：样例锚点 + 12 场景契约 + 45 卡穷尽 + 边界（8 项）
│   ├── http.test.js               # 真实 HTTP 集成：API/分页/4096B/服务端计数/静态入口（6 项）
│   ├── browser.test.js            # 真实 Chrome 端到端：DOM + CDP + 服务端三方计数（14 项）
│   └── static-browser.test.js     # 纯静态根服务布局：跳转/相对路径/磁盘缩略图/内置索引回退（1 项）
└── docs/
    └── verification.md             # 详细运行与核验说明、实测结果与期望计数矩阵、排障
```

## 快速开始（推荐：Node 服务，自带计数）

要求 Node.js >= 22（开发环境为 Node 24.15；核心与 HTTP 测试在 Node 20 也可运行，
真实浏览器 CDP 测试使用 Node 内置全局 `WebSocket`，需 Node 22+）。**无需 npm install**。

```bash
node server.js
# 或 npm start
```

打开 <http://127.0.0.1:8123/> （端口可用 `PORT=9000 node server.js` 覆盖）。

- 直接复现公开样例：打开 <http://127.0.0.1:8123/?scenario=sample>
  或在页面点击「公开样例｜0基第3页·页内2号命中（35，后继36）」。
- 手动验证：在搜索框输入 `35` 回车。
- 服务端计数地面真值：<http://127.0.0.1:8123/__stats> ；清零：`curl -X POST http://127.0.0.1:8123/__reset`。

样例运行后应当观察到：

- 页面最终卡号 **35、36**（35 为命中项，36 为同页直接后继）；
- 索引轨迹 chips 为 `页 0 / 页 1 / 页 2 / 页 3·命中`，共 **4 页**，没有页 4；
- 网络面板（或 `/__stats`）中 `/thumbs/card-35.svg`、`/thumbs/card-36.svg` 各 **1 次响应**，
  每个响应 `Content-Length: 4096`；**没有**任何 card-13..34、37..57 的缩略图请求；
- 页面右侧「本次运行核验」全部 ✓，横幅为绿色「核验通过」。

## 运行全部测试

```bash
npm test                 # 4 个测试文件共 29 项：core(8) + http(6) + browser(14) + static(1)
npm run test:core        # 仅核心逻辑（秒级，无网络）
npm run test:http        # 仅 HTTP 集成（启动随机端口真实服务）
npm run test:browser     # 仅真实 Chrome 端到端（需要本机 Chrome/Chromium，可用 CHROME_BIN 指定）
npm run test:static      # 仅纯静态服务布局的真实浏览器测试
npm run browser:check    # 浏览器矩阵的独立 CLI，打印逐项 ✓/✗ 与退出码
```

本仓库已在开发机（Node v24.15.0 + 系统 Google Chrome）实际运行：全量 **29/29 通过**，
其中公开样例实测为 DOM `[35,36]`、服务端/CDP/页面三方缩略图响应均为 **2**（各 4096 字节）、
索引页序列 `[0,1,2,3]` 共 **4 页**；对照模式同样例实测触发 **28** 个缩略图响应。
完整命令输出、逐场景计数矩阵与排障见 [`docs/verification.md`](docs/verification.md)。

## 也可以用任意静态 HTTP 服务打开

页面索引数据内置在 `public/js/core.js`，因此纯静态服务也能完成检索功能：

```bash
# 方式一：Python 内置静态服务，把 public 作为站点根（推荐的纯静态方式）
python3 -m http.server 8124 --directory public
# 打开 http://127.0.0.1:8124/?scenario=sample

# 方式二：直接把仓库根目录作为站点根（根 index.html 自动跳转到 public/index.html 并保留 query）
python3 -m http.server 8124
# 打开 http://127.0.0.1:8124/?scenario=sample
```

页面索引数据内置在 `public/js/core.js`，因此纯静态服务下即使没有 `/api/index`，
检索也能按同一套分页规则完成（浏览器测试 `test/static-browser.test.js` 已真实覆盖该布局）；
45 张 4096 字节缩略图已在 `public/thumbs/` 随附，也可用 `node tools/make-thumbnails.mjs` 重建。
纯静态模式没有 `/__stats` 计数端点；计数核验请使用 `node server.js` + `npm run test:browser`
（CDP + 服务端双地面真值），或在浏览器 DevTools Network 中按 `thumbs/card-` 过滤核对。

## 实现要点（为什么计数必然相等）

1. **索引与图像分离**：`/api/index?page=n` 只返回卡号、色号、色名、色值、页/槽位等元数据，
   响应里没有任何缩略图 URL；页面在检索阶段不创建任何 `<img>`。
2. **逐页顺序检索、首个命中页即停**：`retrieve()`（`public/js/core.js`）循环读取
   `page=0,1,…`，在当前页 `findIndex` 到匹配即返回；循环结构保证不会请求 `hitPage+1`。
   浏览器与测试共用这同一个函数。
3. **窗口先规划、图片后加载**：只有拿到命中页并算出 `window = [hit, successor?]`
   （后继必须满足 `slot+1 < entries.length`，即同页）后，`app.js` 才为窗口卡片设置
   `<img src="/thumbs/card-N.svg">`。页末槽位（slot 6，或末页最后一张）窗口长度为 1。
4. **无命中明确结束**：读完 `pageCount`（7）仍无匹配时渲染结束面板与文案，不创建图片。
5. **缩略图真实且定长**：每张是合法 SVG 色票（带卡号与色值），服务端路由把响应精确填充到
   4096 字节并带 `Cache-Control: no-store`；测试逐张断言 `Content-Length` 与字节数。
6. **对照模式证明测试有效**：`?mode=buggy`（或界面下拉切换）复现旧实现——每读到一个索引页
   就渲染整页 7 行并立即加载其缩略图。公开样例下会产生至少 28 个缩略图响应而可见仅 2，
   页面自检与浏览器测试都会把它判为失败；默认入口始终是 `correct`。

## 安全与边界说明

- 仅监听 `127.0.0.1`；所有数据为确定性合成数据（卡号 13–57、45 个虚构色名/色值）。
- 不包含任何漏洞利用、过滤绕过或规避内容；本任务只做前端功能与性能（请求计数）验证。
- 路径静态服务做了目录穿越校验；计数/重置端点仅本机测试用途。
