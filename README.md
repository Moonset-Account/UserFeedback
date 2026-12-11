# 密封批注审稿台 · 飞书前端题面本地静态实现

在一个独立空工作区中实现题面要求的浏览器功能：内部审稿页显示**密封批注的作者编号和摘要**，
公开页**仅显示编号**；两代正文使用不同的 16 字节 AES-128-GCM 密钥，信封携带版本、唯一 12 字节 IV
与 16 字节认证标签；同一页交替收到旧版（v1）/新版（v2）记录，且每 7 条有 1 条标签末位被翻转。
合法正文按原序号一一归位，标签损坏记录只显示「不可读」标记；整次访问中每个实际出现的密钥版本
只从原始密钥字节导入一次，拒绝项不会引发重复导入。

> 全部输入都是随题合成的固定样例（`data/`），全部计算在浏览器本地完成；
> 应用代码不发起任何网络请求，不安装依赖，不读取任何凭据，不访问外部站点。

## 快速开始（本地 HTTP 静态服务）

页面使用 ES 模块与 `fetch` 读取 JSON，**不要用 `file://` 直接双击打开**。在本目录执行：

```bash
bash serve.sh
# 等价于：python3 -m http.server 8123 --bind 127.0.0.1
# 自定义端口：PORT=9000 bash serve.sh   或   bash serve.sh 9000
```

然后用浏览器打开：

| 入口 | 地址 | 内容 |
| --- | --- | --- |
| 浏览器入口（导航） | <http://127.0.0.1:8123/> | 两个页面与自检的导航、运行说明 |
| 内部审稿页 | <http://127.0.0.1:8123/review.html> | 每条记录的作者编号 + 摘要、版本芯片、解密状态、密钥导入台账 |
| 公开页 | <http://127.0.0.1:8123/public.html> | 白名单投影，仅显示编号；损坏条仅「不可读」 |
| 浏览器自检 | <http://127.0.0.1:8123/tests.html> | 16 组正常/边界/集成断言，页面内实时渲染通过情况 |

也可以用任意静态服务器，例如 `python3 -m http.server 8123`、`php -S 127.0.0.1:8123` 等。
浏览器需支持 WebCrypto（Chrome/Edge/Firefox/Safari 现代版本均可；`127.0.0.1` 是安全上下文）。

## 题面要求与实现对照

| 题面要点 | 实现位置 | 核验方式 |
| --- | --- | --- |
| 内部页显示作者编号 + 摘要 | `review.html`、`src/review-page.js`、`src/ui.js` 的 `renderReviewRow` | 浏览器自检第 15 组；Node 端到端比对 `data/expected.json` |
| 公开页仅显示编号（数据最小化） | `public.html`、`src/public-page.js`、`src/core.js` 的 `publicRow` 白名单投影 | Node/浏览器断言公开行键集合与摘要片段零泄漏；CDP 检查公开 DOM |
| 两代不同 16 字节 AES-GCM 密钥 | `data/keys.json`（合成固定密钥）、`src/core.js` `KeyStore.configure`（校验 16 字节） | 测试断言 hex 长度 32、密钥长度 16 |
| 信封携带版本 / 12B 唯一 IV / 16B 标签 | `data/annotations.json`、`parseEnvelope`（`src/core.js`） | 测试校验长度、IV 全局唯一、字段解析 |
| 同页交替收到旧新版 | 生成器按序号奇偶分配 v1/v2；页面用单一 `KeyStore` 处理全部记录 | 截图可见 v1/v2 芯片交替；测试覆盖仅 v1 子集导入 1 次 |
| 每 7 条翻转标签末位 | `scripts/generate-fixtures.mjs`（seq 7/14/21，`tag[15] ^= 0x01`） | 3 条 `unreadable` 且位置恰为 7/14/21；重复解密仍失败 |
| 合法正文一一归位 | `processRecords` 用 `Promise.all` 保序，行以 `seq` 定位渲染 | 21 行顺序与 seq 一致；18 条明文与 expected 逐字段一致 |
| 损坏记录只给不可读标记 | `decryptRecord` 把 GCM `OperationError` 归为 `unreadable`；`ui.unreadableMarker` | 标签/密文/IV 篡改三类边界用例；两页 DOM 断言 |
| 导入次数 ≤ 实际不同版本数 | `KeyStore.getKey` 缓存 `CryptoKey` + 合并在途 Promise，计数紧贴 `importKey` | 间谍包装 `subtle.importKey`：混合集恰好 2 次；仅 v1 集 1 次；并发同版本 1 次 |
| 拒绝项不引发重复导入 | 导入成功与解密失败分离；损坏记录走 `decrypt` 阶段，不触碰导入缓存 | 损坏记录重复 4 轮 + 整轮重跑后 `importKey` 仍为 2 |
| 畸形/缺钥等边界不炸页 | 信封校验抛 `EnvelopeError`，`decryptRecord` 统一降级为 `malformed`/`missing-key` | 畸形 Base64、IV/标签长度、非法版本、未知版本、空集用例 |
| 浏览器入口与运行核验说明 | `index.html`、`serve.sh`、`verify.sh`、`tests.html` | `bash verify.sh` 一键核验；`scripts/browser-check.mjs` 真实 Chrome CDP 核验 |

## 目录结构

```
.
├── index.html                 # 浏览器入口/导航（静态服务根路径）
├── review.html                # 内部审稿页（作者编号 + 摘要）
├── public.html                # 公开页（仅编号）
├── tests.html                 # 浏览器自检页（在真实浏览器内跑断言 + iframe 集成）
├── assets/styles.css          # 全部样式（无外部字体/图片）
├── src/
│   ├── core.js                # 同构核心：编解码、信封解析、KeyStore、解密、页面投影
│   ├── data-client.js         # 加载 data/*.json 与装配 KeyStore
│   ├── page-kit.js            # 两页共用编排（单次访问一个会话、重跑语义、状态暴露）
│   ├── ui.js                  # 纯 DOM 渲染（全部 textContent，无 innerHTML 拼接）
│   ├── review-page.js         # 内部审稿页入口
│   └── public-page.js         # 公开页入口
├── data/                      # 随题合成样例（生成器产物，已随工作区提供）
│   ├── keys.json              # 两代 16 字节合成密钥（明确标注非真实凭据）
│   ├── annotations.json       # 21 条信封（7/14/21 标签末位翻转）
│   └── expected.json          # 生成期已知明文与期望状态（测试 oracle）
├── scripts/
│   ├── generate-fixtures.mjs  # 确定性样例生成器（可导出 buildDataset，--check 校验）
│   └── browser-check.mjs      # 可选：无头 Chrome + CDP 真实浏览器核验与截图
├── test/
│   ├── core.test.mjs          # Node 测试套件（16 组：正常/边界/导入预算/最小化/性能）
│   ├── bootstrap-generate.test.mjs  # 测试通道内落盘样例的引导用例
│   └── browser-tests.js       # tests.html 使用的浏览器断言运行器
├── verification/              # 真实浏览器核验截图（证据）
│   ├── browser-tests.png
│   ├── review.html.png
│   └── public.html.png
├── serve.sh                   # 启动 127.0.0.1 静态服务
├── verify.sh                  # 一键：生成校验 + Node 测试 + 起服务 + 12 项资源检查
├── package.json               # 脚本入口（无任何依赖）
└── VERIFICATION.md            # 本次实际执行的核验记录与结果
```

## 测试与核验

### 1. Node 命令行测试（不需要浏览器、不需要联网）

```bash
node --test test/core.test.mjs
# 期望：tests 16 / pass 16 / fail 0
```

覆盖：落盘样例结构与 IV 唯一性、真实 WebCrypto 端到端解密、与 `expected.json` 逐字段比对、
`importKey` 间谍计数（混合两代=2、仅 v1=1、并发去重=1）、损坏项反复重跑不重复导入、
标签/密文/IV 篡改、畸形信封族、未知版本、空集、公开投影白名单、生成器确定性，
以及 600 条规模性能与导入预算（本机实测解密约 17–18 ms）。

重新生成并校验样例（确定性，重复运行字节一致）：

```bash
node scripts/generate-fixtures.mjs            # 写 data/*.json
node scripts/generate-fixtures.mjs --check     # 只比对，不一致则退出码 1
```

### 2. 浏览器内自检

启动静态服务后打开 <http://127.0.0.1:8123/tests.html>，页面会显示
「16 通过 · 0 失败 / 全部通过（16/16）」。其中最后两组用隐藏 iframe 真实加载
`review.html` 与 `public.html`，检查 DOM 行数、损坏位置、摘要泄漏、损坏条编号不公开、
导入计数以及按钮重跑语义；结果同时写入 `window.__BROWSER_TEST_SUMMARY__`。

### 3. 一键核验脚本

```bash
bash verify.sh          # 默认端口 8123，可传参：bash verify.sh 8200
```

依次执行：样例重新生成 + `--check`、Node 16 组测试、启动仅绑定 `127.0.0.1` 的静态服务、
对 12 个入口/模块/数据资源做 HTTP 200 与关键内容检查，最后自动关闭服务。

### 4. 真实无头 Chrome 核验（可选，本机有 Chrome 时）

```bash
node --test scripts/browser-check.mjs
# 自动查找 Chrome/Chromium/Edge（可用 CHROME_BIN 指定）；找不到则 skip，不算失败。
```

该脚本用 Node 内置 `http` + 全局 `WebSocket` 经 CDP 驱动本机无头 Chrome 158：
运行 `tests.html` 收集 16/16、直接采集审稿页/公开页 DOM 指标、检查未捕获异常，
并把整页截图写入 `verification/`。本次运行结果见 `VERIFICATION.md`。

若安装了 npm（本项目无依赖，无需 `npm install`）：

```bash
npm test                # = node --test test/core.test.mjs
npm run test:browser    # = node --test scripts/browser-check.mjs
npm run verify          # = bash verify.sh
npm run serve           # = python3 -m http.server 8123 --bind 127.0.0.1
```

## 关键实现约定

- **导入一次的边界**：`KeyStore` 以版本字符串为键缓存 `CryptoKey` 与在途 Promise；
  `importCount` 只在调用 `subtle.importKey('raw', ...)` 前递增。一次页面访问只创建一个
  `KeyStore`（见 `src/page-kit.js`）；「同一会话重新校验」复用它，
  「新建密钥会话」才重建（模拟一次新访问，计数重新开始）。页面统计卡与台账实时显示该计数。
- **失败默认拒绝**：任何解析/解密异常都被收敛为行级状态（`unreadable` / `malformed` /
  `missing-key` / `error`），单条坏记录不会中断整批渲染；损坏行仍占据原序号位置，保证一一归位。
- **数据最小化**：公开页渲染模型由 `publicRow` 白名单构造，合法行只有
  `page / seq / status / authorNo` 四个键；渲染层不读取摘要。`tests.html` 与
  `browser-check.mjs` 都断言公开 DOM 中不存在任何摘要片段，且损坏三条的编号
  （AUTH-007/014/021）不出现。
- **防御性渲染**：所有明文文本经 `textContent`/`createTextNode` 写入，不拼接 HTML；
  静态服务器限制路径不得逃逸工作区；脚本与样式均为本地文件。

## 安全与范围声明

- 仅使用随题合成输入与 `127.0.0.1` localhost 服务；合成密钥是固定的公开样例字节，
  文件中已标注「不是任何真实凭据」。
- 不联网安装依赖、不访问外部目标、不读取凭据、不上传任何数据。
- 测试只验证本功能的正常路径、健壮性与数据最小化（含对**自己生成的**篡改样例的拒绝行为），
  不包含漏洞利用、过滤绕过、入侵或规避类用例。
