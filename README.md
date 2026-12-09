# 排印纸样 · 公开节选本地工作台

把含**内部审样纹理变量**的合成排印源稿，转换为可独立分发的公开 HTML：

- 三种获准公开的底色（米白 `#f4ead5`、沙色 `#ead9bd`、雾青 `#dfe7e2`）与原文字、原顺序完全保留；
- 一切背景图（内部纹理 URL、内联 `data:` URI）一律丢弃，成品中 `background-image` 严格为空；
- 序列化文档中不留下任何内部纹理地址（无 `url()`、无内部主机名、无相关注释/类名/变量）；
- 浏览器打开成品时，对内部纹理地址的网络请求数为 **零**；
- 第 24–37 段交错三色，浏览器为公开纸样**实际匹配**的底色规则合计最多 3 条（本实现固定只生成 3 条）。

全部输入均为随题合成数据，所有运行与验证只发生在 `127.0.0.1` 本地静态服务上；不联网安装、不访问外部目标、不读取凭据、不上传任何内容。

## 目录结构

```
source/manuscript.html                  合成源稿（37 段；三种公开底色 + 内部纹理变量 + 边界样例）
src/engine.js                           脱敏引擎（纯 JS、无 DOM 依赖，Node/浏览器共用同一份实现）
tools/build.mjs                         命令行构建：source → dist/paper-public-excerpt.html
tools/serve.mjs                         零依赖本地静态服务（仅绑定 127.0.0.1，打印全部请求路径）
index.html                              浏览器工作台入口（并排预览、下载、核验摘要）
dist/paper-public-excerpt.html          构建产物（运行 build 后生成；独立可分发）
tests/browser/runner.html               浏览器真实测试（渲染断言 + Resource Timing 网络断言）
tests/browser/fixtures/positive-control.html   阳性对照页（本地探针，证明检测机制本身有效）
tests/browser/fixtures/internal/probe.js       阳性对照探针（仅对照测试引用，成品绝不引用）
tests/node/*.test.mjs                   Node 测试：单元 / 转换 / 真实 localhost HTTP / 性能
```

## 运行方式

需要 Node.js 18+（开发环境为 Node 24），无需安装任何第三方依赖。

```bash
# 1. 命令行构建（生成 dist/paper-public-excerpt.html）
node tools/build.mjs

# 2. 启动本地静态服务（默认端口 8123，仅 127.0.0.1）
node tools/serve.mjs 8123

# 3. Node 自动化测试（单元 + 转换 + 真实 HTTP + 性能 + 语法 + 源稿覆盖，共 50 个用例）
node --test "tests/node/*.test.mjs"
# 注：05-build 测试会真实执行构建并写出 dist/paper-public-excerpt.html；
#     独立的 node tools/build.mjs 输出内容与其逐字节一致。
```

浏览器打开（必须经本地 HTTP 服务，ES Module 不支持 `file://`）：

| 页面 | 地址 | 说明 |
| --- | --- | --- |
| 工作台 | http://127.0.0.1:8123/index.html | 源稿/成品并排预览、下载成品、核验摘要 |
| 浏览器测试 | http://127.0.0.1:8123/tests/browser/runner.html | 真实渲染与真实网络行为断言 |
| 成品直开 | http://127.0.0.1:8123/dist/paper-public-excerpt.html | 独立成品本身 |

## 核验点与测试映射

| 题面要求 | 验证方式 |
| --- | --- |
| 底色与原纸张相同、文字与顺序相同 | Node `02-transform` 逐段深比较；浏览器 B2/B4 用 `getComputedStyle` 与 DOM 文本断言 |
| 背景图为空 | 浏览器 B3 断言每个块 `getComputedStyle(...).backgroundImage === 'none'`；静态扫描无 `url()`/`background-image` |
| 内部纹理请求为零 | 浏览器 C2/C3 用 Performance Resource Timing 统计 iframe 内全部资源条目（含阳性对照 C1 证明检测有效）；Node `03-network` 起真实 localhost 服务断言 |
| 序列化文档不留内部地址 | Node/浏览器静态扫描：无 `/internal/`、`internal.example`、`intra.sample`、`--texture-*`、`proof-*`、注释残留 |
| 24–37 段交错三色且匹配规则 ≤ 3 | A5/A6、B5：surface 类周期断言 + 样式表中带 `background-color` 的规则恰好 3 条 |

### 手工网络核验（可选，与自动测试互补）

1. `node tools/serve.mjs 8123`，终端会逐条打印请求路径；
2. 打开 http://127.0.0.1:8123/dist/paper-public-excerpt.html ；
3. 终端中除该 HTML 本身外**不会出现任何 `/internal/...` 请求**；
4. 对照打开 http://127.0.0.1:8123/tests/browser/fixtures/positive-control.html ，
   终端会出现一次 `/tests/browser/fixtures/internal/probe.js` —— 证明“零请求”结论不是检测失效造成的假阴性。

## 边界条件覆盖

- 内联 `data:image/gif` 背景图（第 37 段）：按“背景图为空”清除，底色仍保留；
- `@media print` 内的纹理变量（gamma.jpg）：同样解析并清除；
- 三种内部地址形态：根相对 `/internal/...`、绝对 `http://internal.example/...`、协议相对 `//intra.sample/...`；
- 注释中的内部地址：随注释整体删除；
- 非公开底色：不冒充公开规则，以内联颜色显式保留并在报告中标记；
- 未支持的复杂选择器：保守不匹配，防止误标；
- 空输入、无样式输入、2000 块大文档（性能阈值 200ms）、转换幂等性。

## 安全边界

本项目仅做本地前端功能、性能与防御性数据最小化验证。不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避技术；源稿中的“内部地址”全部是合成字符串，工作区内不存在对应资源，本地服务对这些路径返回 404。
