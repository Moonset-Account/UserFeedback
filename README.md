# 发布台 · 可见文件 SHA-256 清单

本地浏览器发布台：把两份网页构建的全部可见文件用 WebCrypto 的 SHA-256 表示，
并演示一次增量发布——只改一个文件、允许调换其余条目顺序，重新送入摘要计算的
字节总数不超过变更文件的长度。

全部数据为随题合成样例，只通过 `127.0.0.1` 读取，不联网、不上传、不读取任何凭据。

## 快速开始

```sh
node tools/make-fixtures.mjs   # 生成合成样例（已随仓库提供，可重复执行）
node tools/serve.mjs           # 启动静态服务，默认 http://127.0.0.1:8787/
node tools/verify.mjs          # 不开浏览器，直接在终端打印题面要求的可观察结果
```

打开浏览器访问 **http://127.0.0.1:8787/**，点击「载入并求摘要」。
换端口：`node tools/serve.mjs 9000`。

> 必须通过 HTTP 打开，不要用 `file://`：ES 模块与 `crypto.subtle` 在 `file://` 下不可用。
> 服务只绑定回环地址；设置 `HOST=0.0.0.0` 会被拒绝启动。

## 页面上能看到什么

| 区域 | 作用 |
| --- | --- |
| ① 载入发布批次 | 读取 `fixtures/index.json`，按构建目录取回每个可见文件，逐份求 SHA-256 |
| ② 清单 | 显示名、公开相对路径、字节数、SHA-256、稳定资产 ID、修订号；每行可单独「复核」 |
| ③ 增量发布 | 应用修订文件（长度与显示名都不变）、调换条目顺序、逐条复核；下方实时显示本轮内容字节 / 元数据字节 / 摘要次数 |
| ④ 对外清单 | 只含 `path` / `bytes` / `sha256` 的 JSON，可复制或下载 |
| ⑤ 独立复核 | 选任意本地文件在本页内存里算摘要，用于和清单逐字节对账 |

## 实现如何满足题面

- **每份可见文件一个 SHA-256**：`digestContent()` 对文件原始字节做 `crypto.subtle.digest('SHA-256', …)`，与 `node:crypto` 结果逐字节一致（有测试对照）。
- **外部只拿相对路径、长度、摘要**：`externalView()` 只输出这三个字段，且按相对路径排序；资产 ID、修订号、构建根目录、盐都不出现。
- **同名不同目录**：公开路径是 `构建ID/构建内相对路径`，`build-a/assets/ui.js` 与 `build-b/assets/ui.js` 并存，各自回到自己的路径。
- **同名不同目录但字节相同**：摘要相同（因为摘要只认内容），资产 ID 不同（由 `构建ID + 相对路径` 派生）。
- **仅一字节差异**：两份 `ui.js` 都是 128 字节、只差一个字节，摘要与资产 ID 都不同。
- **一次增量只改一个文件**：增量路径只对变更文件的原始字节求一次内容摘要；其余条目复用上一轮的摘要，不重新读、不重新算。
- **允许调换其余条目顺序**：清单指纹是各条目 `SHA-256(内容) XOR SHA-256(资产ID 盐值)` 的按字节异或，天然与顺序无关；调换后指纹不变。
- **字节总数 ≤ 变更文件长度**：增量轮次的内容字节计数在页面上直接可见，等于 128；元数据摘要次数为 0。初始轮次才需要为资产 ID 派生与盐值计算元数据摘要。
- **长度与显示名都不变时识别新修订**：判定只看内容摘要；摘要变化即修订号 +1，与长度、显示名无关。
- **稳定资产 ID 与单调修订号**：资产 ID 由路径派生、跨轮不变；修订号在该资产内容摘要变化时 +1，内容相同重复写入不改号、不改指纹。

## 测试

```sh
npm test              # 全部：核心 + 边界 + 服务 + 浏览器端到端
npm run test:core     # 核心逻辑、边界、静态服务（无需浏览器）
npm run test:browser  # 无头 Chrome 端到端（需要本机 Chrome/Chromium）
```

浏览器测试通过 Chrome DevTools Protocol 真实打开 localhost 页面，走完两轮发布，
读取页面自身的观察面 (`window.__publishDesk`)，并与磁盘文件的 `node:crypto` 摘要对照。
找不到 Chrome 时可设置 `CHROME_PATH=/path/to/chrome`。

覆盖的真实边界：

- 空文件（0 字节，摘要为 `e3b0c442…`）、1 字节、1 MiB；
- 128 字节文件只在首字节 / 末字节差一个字节；
- 同路径并发写入串行落地，不重复建条目、不重复异或，失败写入不卡队列；
- 删除条目后指纹精确回退；
- 路径穿越、绝对路径、盘符、反斜杠、`..`、空段、控制字符、超长输入全部拒绝；
- 静态服务拒绝越界路径、非法百分号编码、`NUL`，`POST` 返回 405，`HEAD` 无 body；
- 服务拒绝绑定非回环地址；页面只请求同源资源；CSP 限定 `script-src 'self'`、无内联事件处理器。

## 合成样例

```
fixtures/
  index.json                     # 发布批次与修订描述
  build-a/  index.html  assets/ui.js  assets/ui.js.map  assets/empty.txt
  build-b/  index.html  assets/ui.js  assets/ui.js.map
  revisions/build-b/assets/ui.js  # 第二轮：128 字节，与旧版仅内容不同、长度相同
```

`ui.js` 固定 128 字节；`build-a` 与 `build-b` 的 `ui.js` 只差 1 个字节；
两份 `ui.js.map` 同名、不同目录、字节完全相同。全部由 `tools/make-fixtures.mjs` 生成。

## 目录

```
index.html  styles.css  app.js      页面
src/core.js                          清单、摘要、指纹、资产 ID、修订号（浏览器与 Node 共用）
src/server.js                        静态服务与路径解析
tools/serve.mjs                      本地服务器入口
tools/make-fixtures.mjs              合成样例生成器
tools/verify.mjs                     终端核验：不用浏览器复算全部可观察结果
tests/                               核心 / 边界 / 服务 / 浏览器端到端
```

## 一次可复现的核验

```sh
$ node tools/verify.mjs
第一轮： 7 个可见文件
  内容字节合计： 794 （含空文件 0 字节）
两个 ui.js：
  长度： 128 / 128 ；字节差异数： 1
  各自公开路径： build-a/assets/ui.js | build-b/assets/ui.js
两个 ui.js.map（同名不同目录）：
  摘要相同： true
  资产 ID 不同： true
第二轮：
  长度不变： 128 → 128
  摘要更新： true
  资产 ID 稳定： true
  修订号： 1 → 2
  本轮内容字节： 128 （变更文件长度： 128 ）
  本轮元数据字节： 0 ；本轮摘要次数： 1
对外视图字段： bytes, path, sha256
```

（指纹与具体摘要值由合成内容决定，每次生成样例都相同。）

## 安全与隐私边界

- 只绑定 `127.0.0.1` / `localhost`，拒绝其它 `HOST`；
- 静态服务把所有请求解析到仓库根目录内，越界一律拒绝；
- 页面 CSP：`default-src 'none'; script-src 'self'; connect-src 'self'; form-action 'none'`；
- 事实上的文件处理只发生在本地内存：控件读到的字节用于求摘要后即丢弃，不上传；
- 不含任何漏洞利用、扫描、外部目标探测代码。
