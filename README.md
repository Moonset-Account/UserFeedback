# 发布预检合成样例（本地、零依赖、仅 localhost）

同一业务组件嵌在两个子站（`site-a` / `site-b`），资源入口均为相对目录路径，链接带查询串
（版本）与页内标记（`#sec-N`）。本项目提供本地静态服务、浏览器预检入口与命令行预检，
核对“引用的内容与本站和所选版本一致”，并验证公开目录中同名内部定位包、未启用试验件
均不可下载。

> 全部输入为合成数据，服务只监听 `127.0.0.1`，不联网、不访问外部目标、不读取凭据。

## 目录结构

```
src/
  build-fixtures.mjs    生成两套发布夹具（清理前 / 清理后）
  server.mjs            本地静态服务器（查询串→版本文件映射、统计、no-store、防穿越）
  precheck-engine.mjs   预检引擎（浏览器与 Node 共用同一份）
  run-precheck.mjs      命令行预检（两种子站顺序各跑一轮）
  tests/                node:test 真实本地 HTTP 端到端 + 纯函数边界测试
publish-before-clean/   清理前样例：每站各含 2 个本应缺席的资源（合计 4 个，可下载）
publish/                清理后的公开目录：只保留可达静态资源（服务器默认根目录）
```

## 夹具规格（与题面逐项对应）

| 项 | 规格 |
| --- | --- |
| 子站 | `site-a`、`site-b`，各一个入口页 `index.html` |
| 引用数 | 每站 **32** 个可见 `<a class="entry">`，两站合计 **64** |
| 资源地址 | 每站 **4** 个：`assets/widget.js`、`assets/theme.css` 各带 `?v=v1` / `?v=v2` |
| 页内标记 | 每个地址被 `#sec-1 … #sec-8` 共 8 个标记引用（4 × 8 = 32） |
| 版本区分 | 同一路径的两个版本仅靠查询串区分，磁盘文件为 `widget.v1.js` / `widget.v2.js` |
| 正文标记 | 每个资源正文含 `SITE:<站点>` 与 `VERSION:<版本>`，供一致性核对 |
| 缺席资源 | 每站 `internal/widget.js`（同名内部定位包）、`experiments/widget.experimental.js`（未启用试验件） |

## 运行步骤

需要 Node.js 18+（开发环境为 Node 24，无任何第三方依赖）。

```bash
node src/build-fixtures.mjs          # 1. 生成 publish/ 与 publish-before-clean/（测试也会在缺失时自动生成）
node src/server.mjs                  # 2. 启动本地服务，默认 http://127.0.0.1:8120
node src/run-precheck.mjs            # 3. 另开终端，跑两种顺序的完整预检
npm test                             # 4. 运行全部正常与边界测试
```

可选参数：`node src/server.mjs --port 9000 --root publish-before-clean`
（把根目录切到清理前样例，可手动复现缺席资源 200→404 的差异）。

## 浏览器入口

1. 打开 `http://127.0.0.1:8120/__console/`；
2. DevTools → Network → 勾选 **Disable cache**（关闭缓存、空缓存前提）；
3. 点击“预检：site-a → site-b”或“预检：site-b → site-a（交换顺序）”；
4. 页面展示 64 个引用的通过/失败数、每站唯一地址数、**源站返回资源正文请求合计**
   与 4 个缺席资源的探测状态。

## 8 次回源上限是怎么达到的（无缓存依赖）

- 所有响应带 `Cache-Control: no-store`，所有预检请求带 `cache: 'no-store'`，
  即浏览器缓存被关闭、每轮从空缓存开始；
- 预检引擎在**单次运行内**按归一化键去重：键 = `origin + pathname + 排序后的查询串`，
  **丢弃 hash**。于是同一地址的 8 个 `#sec-N` 引用、查询参数顺序不同的等价 URL，
  都只回源一次并复用首次核对结论（64 个引用仍逐个出结论，一个不跳过）；
- 全局唯一地址 = 2 站 × 2 路径 × 2 版本 = **8**，因此源站实际返回资源正文的请求
  合计恰好 8 次；去重表跨两个子站共享，故交换检查顺序后上限不变；
- 服务端 `/__stats` 独立旁证：`originBodyResponses` 只统计真正返回映射资源正文的
  200 响应（入口 HTML、`resource-map.json` 等单独计入 `status200Count`）。

## 测试覆盖（真实本地 HTTP，非 mock 网络，共 21 个测试）

- 正常：64 引用全部核对正确；两种子站顺序下回源均恰好 8 次；服务端旁证一致；
- 边界：8 个不同 hash 在引擎运行期仅 1 次回源（服务器视角每次返回同一正文）；
  查询参数顺序归一；裸路径与未知版本 404；清理前 4 个缺席资源 200、清理后全部 404；
- 防御/数据最小化：篡改版本正文后 8 个引用被判失败；跨站引用 SITE 标记不匹配；
  路径穿越（含 `%2e%2e` 编码）被限制在根目录外；全部响应 `no-store`；
- 浏览器入口：`/__console/` 与共享引擎虚拟路由 `/precheck-engine.mjs` 可加载、统计接口可重置。

若不便常驻服务器，`node src/verify-cli.mjs` 会临时起服、跑完两种顺序核验后自动退出；
`npm test` 已包含等价的 `verify.test.mjs`。
