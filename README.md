# 本地 HMAC-SHA-256 审签席

两席各自持一把 **本机、不可导出** 的 HMAC-SHA-256 钥匙。同一串 UTF-8 正文由两席分别签名，**本席可验、跨席不通过**；即便两席使用相同的便笺编号，也不能互相验过。关闭页面/浏览器或关闭数据库连接后重新打开，同席仍验过原便笺；任何席位都无法从本机记录中导出裸密钥字节。

## 快速开始

```bash
# 在 workspace 根目录
npm run serve
# → serving ... at http://127.0.0.1:8787/
```

浏览器打开 <http://127.0.0.1:8787/>。页面**不发起任何外部请求**，CSP 为 `default-src 'none'`（仅允许同源脚本/样式）。可用 `PORT=9000 npm run serve` 换端口。

## 测试

```bash
npm test             # 纯逻辑 + 本地服务：14 项模型测试 + 4 项服务防御测试
npm run test:browser # 真实 Chrome（headless，CDP 驱动）端到端 8 项
npm run test:all     # 以上全部
```

- 需要本机 Chrome。路径默认 `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`，可用 `CHROME_BIN=/path/to/chrome npm run test:browser` 覆盖。
- 测试全程只访问 `127.0.0.1` 的临时端口；不联网、不安装依赖、不读取凭据。
- 测试使用临时 profile 目录，结束自动清理。

## 设计要点（对照题面）

| 题面要求 | 实现 |
| --- | --- |
| 两席各持一把本地 HMAC-SHA-256 钥匙 | `js/crypto.js`：`crypto.subtle.generateKey({name:'HMAC',hash:'SHA-256'}, extractable=false, ['sign','verify'])` |
| 对同一 UTF-8 正文签名 | 正文经 `TextEncoder` 编码；签名上下文 `` `${len}:${seatId}\0${len}:${noteId}\0${len}:${text}` `` 防拼接歧义 |
| 关闭后分别重新打开仍可验 | CryptoKey 以结构化克隆存入 IndexedDB（`js/db.js`），重开页面/进程后指纹与旧便笺均保留 |
| 本席签名可验 | `verifyNote(本席, 本席记录)` → `ok:true` |
| 跨席不通过（编号一致也不行） | 席位标识纳入签名上下文；异席用不同钥匙，HMAC 不通过；测试覆盖同编号同正文的四种组合 |
| 读回钥匙均不能导出裸字节 | `extractable:false` 在创建时锁定；`raw`/`pkcs8`/`jwk` 导出都被 `InvalidAccessError` 拒绝；测试断言记录对象不含任何密钥字段 |
| 允许清除公共页面缓存，密钥仅留在本机 | “清空公共页面缓存”只清 `localStorage`/`sessionStorage`/`Cache Storage`，不触碰 IndexedDB；钥匙从不保存到 Web Storage |
| 关闭数据库连接后重新打开记录 | `closeDB()`/`reopenDB()`；重开后原钥匙可签可验，记录仍不可导出密钥 |

### 安全与防御性数据最小化

- **钥匙不可导出**：生成时 `extractable:false`，之后无法翻转；页面从不把钥匙写入 Web Storage、日志或 DOM。
- **指纹而非字节**：席位仅显示「钥匙指纹」= `SHA-256(HMAC(key, "fingerprint:v1"))` 前 24 位十六进制，单向、不可还原钥匙。
- **记录最小化**：便笺记录只存 `id`、`seatId`、`text`、`signature`、`algo`、`createdAt`，无任何密钥材料。
- **输入校验**：编号 1–64 字符、正文 1–8192 字符，超限/空值/非字符串一律拒绝。
- **防御式验签**：畸形签名（空串、非十六进制、长度≠32 字节、`null`、数字）一律返回“不通过”，不抛错、不崩溃。
- **本地服务加固**：仅监听 `127.0.0.1`；只暴露 `/`、`/js`、`/css`；拒绝目录穿越、编码穿越、NUL、非 GET/HEAD；带 `nosniff`、`no-referrer`、`no-store`、严格 CSP。

## 在浏览器里手动核验

1. 两席各输入相同「便笺编号」与相同正文，分别点「本席签名并保存」。
2. 各席点「本席验签（表单内容）」→ 绿色「通过」。
3. 甲席在「从本机记录读回便笺」中选择 **乙席** 那条同编号记录，点「验签所选记录」→ 红色「未通过」。
4. 任一席点「尝试导出裸钥匙」→ 显示 `raw/pkcs8/jwk` 均被拒，未取得裸字节。
5. 点「清空公共页面缓存」，再验签 → 仍通过。
6. 关掉标签页/浏览器，重新打开同一页面 → 指纹不变、旧便笺仍可验、跨席仍不通过。
7. 点「运行本页自检」→ 操作记录显示全部通过（含关闭数据库连接/重开后签验）。

> 说明：清空「公共页面缓存」只作用于同源的 Web Storage 与 Cache Storage。若要彻底重置席位（含 IndexedDB 中的钥匙），在浏览器站点设置里清除该源的 IndexedDB，或在 DevTools 中执行 `indexedDB.deleteDatabase('hmac-seat-desk')`。

## 文件结构

```
index.html              页面（CSP、席位面板容器）
css/styles.css          样式
js/crypto.js            HMAC 原语、不可导出钥匙、指纹、导出探针
js/model.js             席位/便笺纯逻辑（校验、签名、验证）
js/db.js                IndexedDB 存取、关闭/重开连接
js/app.js               UI 装配、公共缓存清理、本页自检、测试 API（window.__desk）
scripts/serve.mjs       本地静态服务器（127.0.0.1，白名单）
tests/model.test.mjs    纯逻辑 14 项
tests/serve.test.mjs    服务防御 4 项
tests/browser.e2e.mjs   真实浏览器端到端 8 项
tests/cdp.mjs           零依赖 CDP 客户端
```

`window.__desk` 是仅供本页自检与端到端测试调用的脚本化接口，不接收外部输入、不联网。

## 已知边界

- 钥匙绑定到浏览器 profile + 源（origin）。换浏览器/无痕窗口/清除站点数据后，席位会生成新钥匙，旧便笺不会用新钥匙验过——这是“跨席不通过”同一机制的延伸，属预期行为。
- 本项目只做本地前端功能、性能与防御性数据最小化验证；不包含任何网络、外部目标或漏洞利用相关代码。
