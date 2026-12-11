# 同源展箱 · 离线缓存命名空间退场核验台

本题（飞书原始题面）的本地实现：同一源（`localhost`）下用浏览器 **Cache Storage** 保存
两届公开资料、本场评议包，以及名字相近的另一个活动；执行一次退场后，
**仅** 当前评议包命名空间 `ex-staff` 的全部 URL 离线不可读，
`ex-public`、`ex-public-2025`（旧届公开包）与近名活动 `ex-stafford` 的每个 URL
仍逐个返回**原字节**。一次退场只执行 **一次** `caches.delete("ex-staff")`，
不按 URL 逐条删除，不整域清空，不删除/重建其他命名空间。

> 全部输入均为随题合成的确定性数据（中文文本、JSON、SVG、覆盖 0x00–0xff 的二进制样本），
> 仅使用本机 `127.0.0.1` / `localhost`；不联网安装、不访问外部站点、不读取凭据、不上传任何数据。

## 1. 题面 ↔ 实现映射

| 题面要素 | 本实现 |
| --- | --- |
| 三个独立缓存命名空间 `ex-public`、`ex-staff`、`ex-stafford`，各含相同相对 URL 但正文不同（随题公开样例） | `src/fixtures.js` 的 `SAMPLE_NAMESPACE_IDS` 与共享路径 `/hall/notice.txt`（另有 3 个共享路径）；三命名空间同路径字节两两不同 |
| 两届公开资料 | `ex-public`（本届）与 `ex-public-2025`（2025 旧届包）两个独立命名空间 |
| 本场评议包 | `ex-staff`：7 个 URL（4 个共享大厅资源 + 简报/评分/名单） |
| 名字相近的另一个活动 | `ex-stafford`（Stafford），与 `ex-staff` 仅前缀相近，删除按完整 id 精确匹配 |
| 退场后评议包每个 URL 都离线查不到 | 退场调用 `caches.delete('ex-staff')` 删除整个命名空间；核验先查 `caches.has`，目标全部为 `namespace-absent` |
| 公开展览、旧届公开包、近名活动逐个返回原字节 | 退场后 `verifyExitOutcome()` 对其余 15 个 URL 逐个 `match` + ArrayBuffer + SHA-256 比对 |
| 一个活动一个独立缓存命名空间 | 每个活动一个 `Cache`（`caches.open(id)`），同 URL 跨命名空间各自存储、按命名空间作用域读取 |
| 一次退场最多一次缓存删除操作 | `src/cache-box.js` 的 `exitReviewPackage()` 只调用一次 `caches.delete`；会话内重复调用合并/跳过；浏览器测试用 `CacheStorage.prototype.delete` 探针断言调用序列恰为 `["ex-staff"]` |
| 不能把整域抹掉再重建 | 退场流程不枚举/删除其他缓存、不做任何 put 重建；“重新装载演示数据”是独立按钮，只 `put` 不 `delete` |
| 提供本地 HTTP 静态服务入口 | `scripts/serve.py`（Python 标准库，零依赖，仅监听 127.0.0.1，正确 MIME，`no-store`） |
| 真实正常与边界测试、运行与核验说明 | `tests/core.test.mjs`（11 项 Node 逻辑/假缓存编排）、`tests/browser-tests.html`（13 项真实 Chrome 断言 + UI 场景）、`scripts/run-browser-check.mjs`（CDP 自动跑真实浏览器） |

## 2. 目录结构

```
.
├── index.html                  # 浏览器入口：展箱控制台（操作/卡片/样例对照表/审计）
├── styles.css                  # 零外部资源样式
├── src/
│   ├── fixtures.js             # 合成清单：4 个命名空间、22 个 URL、确定性字节与退场计划
│   ├── cache-box.js            # 核心编排：seed / verify / exit（单次删除）/ 审计 / 持久退场标记
│   └── app.js                  # 入口页 UI 装配，暴露 window.CacheBox
├── tests/
│   ├── browser-tests.html      # 可人工打开的真实浏览器测试页（自动运行，展示 PASS/FAIL 与 JSON 报告）
│   ├── browser-tests.js        # 13 项浏览器断言（真实 Cache API + 原生 delete 探针）
│   ├── browser-cdp.test.mjs    # node:test 包装：用系统 Chrome 跑测试页 + 主入口 UI 场景
│   ├── core.test.mjs           # Node 内置测试：清单契约 + FakeCacheStorage 全编排（11 项）
│   └── fake-cache.js           # 内存 CacheStorage/Cache 测试替身（字节快照，可重复 match）
├── scripts/
│   ├── serve.py                # 零依赖本地静态服务器：python3 scripts/serve.py [port] [root]
│   ├── run-browser-check.mjs   # CDP 核验器：起服务 → 启 Chrome → 跑测试页 → 驱动 index.html
│   └── verify.sh               # 一键跑全部自动化核验（core + 真实浏览器）
├── docs/screenshots/           # 最近一次 CDP 核验生成的截图（测试页/退场前/退场后）
├── package.json                # 脚本入口，无任何第三方依赖
└── README.md
```

## 3. 快速开始（人工核验）

需要：Python 3（macOS 自带或 `python3` 可用）；浏览器建议 Chrome/Edge（Cache Storage 与 WebCrypto 在 localhost 可用）。

```bash
# 在本工作区根目录
python3 scripts/serve.py 8123
# 看到：
# [serve] 入口:   http://localhost:8123/
```

浏览器打开 **http://localhost:8123/** （也可用 `http://127.0.0.1:8123/`）。

页面启动时会自动装载全部合成缓存并完成首轮核验（顶部状态显示
“就绪：4 个命名空间 / 22 个合成 URL”）。然后按页面顺序操作：

1. **① 装载 / 修复合成缓存**：幂等写入 4 个命名空间的 22 个合成 URL。
2. **② 逐字节核验全部 URL**：每个响应读取 ArrayBuffer 并计算 SHA-256，与清单期望字节比对；应显示 `22/22 原字节一致`。
3. **③ 执行退场（仅删除 ex-staff 一次）**：
   - 绿色通过横幅说明：`caches.delete("ex-staff")` 执行一次（返回 `true`），`ex-staff` 的 **7 个 URL 全部不可读**；
   - 样例对照表中 `ex-public`、`ex-stafford` 行显示“退场后仍原字节可读”，`ex-staff` 行显示“退场后不可读”；
   - 四张卡片中 `ex-staff` 标记“命名空间已删除”，其 7 条 URL 均为 `✗ 不可读（命名空间已删除）`；
   - 审计面板出现且仅出现一条 `cache-delete [ex-staff] result=true`，顶部计数为 **原生 delete 1 次**；
   - 退场按钮自动禁用，防止同会话重复点击。
4. 可打开 **http://localhost:8123/tests/browser-tests.html** 查看 13 项真实浏览器断言的逐项结果与 `window.__TEST_REPORT__` JSON。
5. 点击 **↺ 重新装载演示数据** 可只通过 `cache.put` 恢复全部样例（不调用任何 delete），再次演练退场。

> 不要直接双击 `index.html`（`file://` 下 ES Module 与安全上下文受限）；必须经 HTTP 静态服务打开。

### 另一种人工核验：DevTools 控制台

在入口页或测试页打开 DevTools Console，可直接调用稳定 API：

```js
await window.CacheBox.ready;                 // 启动完成
await window.CacheBox.snapshot();            // { keys: ['ex-public','ex-public-2025','ex-stafford','ex-staff'], ... }
await window.CacheBox.verifyAll();            // 全量字节核验报告
await window.CacheBox.exitReviewPackage();   // 唯一一次 caches.delete('ex-staff')
await window.CacheBox.verifyExitOutcome();    // { ok:true, targetAllUnreadable:true, survivorsAllExact:true }
window.CacheBox.getAudit();                  // deleteOperations === 1, nativeDeleteTargets === ['ex-staff']
```

也可在 Application → Cache Storage 中观察：退场前有 4 个缓存；退场后只剩
`ex-public`、`ex-public-2025`、`ex-stafford`。

## 4. 自动化测试

### 4.1 Node 核心测试（无需浏览器、无需安装依赖）

```bash
node --test tests/core.test.mjs
# 或：npm run test:core
```

覆盖 11 项：清单/样例契约、三命名空间同 URL 异正文、全值域二进制往返、
数据最小化（相对路径、体积上限、无凭据字段）、退场计划唯一性、
FakeCacheStorage 上的完整编排、原生 delete 探针恰好一次 `["ex-staff"]`、
退场后逐条不可读且不被 `open` 复活、重复调用零新增删除、
持久退场标记下刷新启动不复活目标、重置只 put 不 delete、环境缺失报错。

本次实现环境实跑结果：**11/11 通过**（Node v24.15.0）。

### 4.2 真实浏览器测试页（任何现代浏览器）

启动静态服务后打开：

```
http://localhost:8123/tests/browser-tests.html
```

页面自动运行 13 项断言（真实平台 Cache API，非替身），包括：
安全上下文检测、样例 id 逐字一致、中文/二进制原字节、零 fetch 零跨源资源、
在 `CacheStorage.prototype.delete` 上装探针核对调用次数与参数、
退场后 `ex-staff` 全部 URL `namespace-absent`、幸存者哈希与退场前基线一致、
`ex-stafford` 与前缀诱饵 `ex-staff-boundary-decoy` 均不被误删、重复退场无新删除、性能阈值。
报告同时写入页面 JSON 区与 `window.__TEST_REPORT__`。

### 4.3 一键 CDP 真实 Chrome 核验（本仓库已实跑通过）

```bash
node scripts/run-browser-check.mjs
# 或：npm run test:browser
# 或经 node:test 包装：node --test tests/browser-cdp.test.mjs
# 一键全部：bash scripts/verify.sh   （或 npm test）
```

运行器会自动：选取空闲端口启动 `scripts/serve.py` → 用独立临时 profile 启动本机
Chrome/Chromium（headless，CDP）→ 跑测试页并读取报告 → 打开 `index.html`
模拟点击退场按钮并断言 DOM、`caches.keys()`、样例表状态、审计计数与横幅 →
保存三张截图到 `docs/screenshots/` → 清理进程与临时 profile。
找不到 Chrome 时打印 SKIP 并以 0 退出（测试页仍可人工运行）；
可用 `CHROME_BIN=/path/to/chrome node scripts/run-browser-check.mjs` 指定浏览器，
`SKIP_BROWSER_CHECK=1` 跳过。

本次实现环境（macOS + Google Chrome + Node v24.15.0）实跑结果：

- 浏览器断言页：**13/13 PASS**（整套 13 用例约 2.0–2.1s；首次装载约 215–229ms，
  性能用例中“重新装载 + 全量 SHA-256 核验”约 282–288ms，22 个 URL、清单 10,912 字节）；
- 主入口 UI 场景：全部断言通过；退场后键为
  `["ex-public","ex-public-2025","ex-stafford"]`，`ex-staff` 7 个 URL 全部不可读，
  其余 15 个 URL 原字节一致，审计 `deleteOperations=1`；
- `node --test tests/core.test.mjs tests/browser-cdp.test.mjs`：**12/12 用例通过**
  （11 核心 + 1 CDP 聚合用例）。

截图证据（由核验器生成）：

- `docs/screenshots/index-initial.png`：退场前控制台（4 命名空间 / 22 URL）；
- `docs/screenshots/index-after-exit.png`：退场后结果横幅、样例表与卡片状态；
- `docs/screenshots/browser-tests.png`：13 项浏览器断言全绿页面。

## 5. 关键正确性与防御性设计

1. **命名空间作用域读取**：所有读写都先 `caches.open(nsId)` 或经 `caches.has(nsId)` 门控；
   同一绝对 URL 在不同 Cache 中是不同条目，因此不会把 `ex-public` 的字节误当成 `ex-staff`。
2. **删除即命名空间级、且仅一次**：退场唯一的平台删除操作是
   `await caches.delete('ex-staff')`（`src/cache-box.js`）。没有任何
   `cache.delete(url)` 循环，也没有 `caches.keys()` 后批量删除。
3. **防止“核验时复活”**：`caches.open(name)` 对不存在的名字会创建空缓存；
   因此退场后的读取路径先检查 `caches.has`，目标缺失时直接返回 `namespace-absent`，
   绝不 `open('ex-staff')`；测试额外断言核验后 `caches.keys()` 仍不含 `ex-staff`。
4. **重复点击/重复调用**：退场流程有 in-flight 合并与完成态短路；UI 在成功后禁用按钮；
   第二次调用返回 `alreadyExited/deleteCalls:0`，原生探针计数不增加。
5. **刷新后的持久性**：退场标记保存在 `localStorage`（仅一个布尔状态键
   `cache-box.state.v1`，非个人数据）。刷新页面启动时跳过 `ex-staff` 装载，
   只补装幸存命名空间；再次点退场为零删除跳过。“重新装载演示数据”清除标记并只做 put。
6. **精确名匹配边界**：`ex-staff` 与 `ex-stafford` 是完整字符串区分；
   浏览器测试另建前缀诱饵 `ex-staff-boundary-decoy`，证明删除不会前缀误伤。
7. **原字节核验**：以 `Response` 保存 `Uint8Array` 合成体，读取 `arrayBuffer()` 后
   用 SHA-256（WebCrypto）比对期望字节；包含中文 UTF-8 与全值域二进制边界样本。
8. **数据最小化与离线**：清单全部为相对同源路径与确定性合成正文，总体积 < 200KB；
   装载/核验路径不调用 `fetch`（测试用 `fetch` 探针断言零网络调用），
   页面无任何外部字体/脚本/图片/统计；静态服务器仅绑定回环地址。
9. **环境防御**：缺少 Cache Storage / `crypto.subtle`（如 `file://` 或非安全上下文）时
   给出明确中文错误与启动指引，而不是静默失败。

## 6. 故障排查

- **页面提示“缺少 Cache Storage 或 crypto.subtle”**：改用 `python3 scripts/serve.py`
  并通过 `http://localhost:8123/` 或 `http://127.0.0.1:8123/` 打开；不要用 `file://`。
- **8123 端口被占用**：`python3 scripts/serve.py 8124`，然后访问对应端口；
  CDP 核验器使用随机空闲端口，不受影响。
- **CDP 运行器报找不到 Chrome**：安装 Chrome/Chromium，或设置 `CHROME_BIN`；
  也可直接打开 `tests/browser-tests.html` 人工核验。
- **想在干净状态重跑**：测试页自带“重新运行全部测试”（会先清理四个已知命名空间与诱饵）；
  主入口可用“↺ 重新装载演示数据”恢复；CDP 每次使用全新临时 profile。
- **查看 CDP 排障日志**：核验失败时运行器会在工作区生成 `.browser-check-debug.log`
  （含静态服务器与 Chrome 日志）。

## 7. 范围声明

本仓库只实现题面要求的本地前端缓存命名空间行为与本地核验，不包含、也未测试任何
漏洞利用、过滤绕过、入侵或规避内容；所有“测试”均针对随题合成样例在本机 localhost 上的
功能、性能与数据最小化属性。
