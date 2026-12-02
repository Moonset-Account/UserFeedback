# Referrer-Policy 逐跳求值器

受控浏览器导航器的来源（`Referrer`）策略求值实现。纯 Node.js，零依赖，基于
WHATWG URL 与 Fetch 标准中 Referrer-Policy 的语义，外加题面规定的两条强化不变量。

## 规则与题面对应关系

| 题面规则 | 策略名 | 行为 |
| --- | --- | --- |
| 完整地址 | `unsafe-url` | 同源/跨源都发送完整 URL（剥去 userinfo、fragment） |
| 仅源 | `origin` | 始终只发 `scheme://host[:port]/` |
| 同源时完整 | `same-origin` | 同源发完整 URL，跨源不发送 |
| 同源完整、跨源仅源 | `strict-origin-when-cross-origin` | 浏览器默认策略 |
| 完全关闭 | `no-referrer` | 始终不发送 |

### 强制不变量

1. **起始地址预处理**：导航起点先剥掉账户信息（username/password）与 fragment，
   以 `协议 + 规范化主机（小写、punycode）+ 有效端口（默认端口折叠）` 判断同源。
2. **加密降级清空**：`https/wss → http/ws` 时无论当前策略是什么，本跳一律清空，
   原因记为 `tls-downgrade-cleared`（比标准更严格，标准仅对 strict 类策略清空，
   本实现按题面统一处理）。
3. **粘性上限（sticky cap）**：每条导航维护一个只降不升的细节上限
   `full → origin → none`。某跳只剩源或已清空后，后续响应把策略换成更宽松的规则
   也无法恢复路径/查询；上限真正拦截时原因记为 `sticky-cap-reduced-to-origin`
   或 `sticky-cap-cleared`。
4. **响应可变更下一跳策略**：每跳响应通过 `nextPolicy` 指定下一跳生效的策略，
   本跳仍用进入本跳时的策略求值。
5. **重定向链 vs 新导航**：同一导航内的服务端重定向共享起点 URL 与同一个 cap；
   从中间页面真正发起的新导航（用户点击等）以新页为起点、cap 重置为 `full`，
   并通过独立 `navigationId` 与 `parentId` 关联，两类记录可明确区分。

> 说明：与浏览器实现一致，重定向链中每一跳的来源**源头始终是原始文档 URL**
> （而非上一跳地址），同源/降级判断均针对该起点。

## 公开 API

入口：`src/index.mjs`

### `evaluateReferrer({ startUrl, targetUrl, policy, cap })`

单跳纯函数求值。返回：

```js
{
  value,            // 实际发出的 Referrer 值，或 null
  level,            // 'full' | 'origin' | 'none'
  reason,           // 最终生效原因（REASONS 常量）
  reasonTrail,      // 完整原因链：策略原因 → 降级原因 → cap 原因
  policyReason,     // 仅看策略时的原因
  downgrade,        // 是否发生加密→明文降级
  capApplied,       // 粘性上限是否实际拦截
  sameOrigin,
  nextCap,          // 本跳之后导航应持有的 cap
}
```

### `class Navigation`

- `new Navigation(startUrl, initialPolicy, { trigger?, parentId? })`
- `nav.start(targetUrl, { nextPolicy? })` — 发首跳，返回跳记录
- `nav.followRedirect(location, { nextPolicy? })` — 跟随重定向；`location` 可为
  相对地址，按上一跳目标解析
- `nav.hops` / `nav.redirects()` / `nav.hopsBackToStartOrigin()`
- `nav.currentCap`、`nav.startUrl`、`nav.id`、`nav.policy`

### `class ReferrerNavigator`

- `new ReferrerNavigator(defaultPolicy = 'strict-origin-when-cross-origin')`
- `beginNavigation(startUrl, policy?, opts?)` → `Navigation`
- `navigate(startUrl, targetUrl, opts?)` — 建链并发首跳的便捷方法
- `beginFromPage(parentNavigation, startUrl, policy?, { trigger? })` —
  从已交付页面发起的**新导航**（自动记录 `parentId`，cap 重置）
- `allRecords()` / `redirectRecords()` / `userInitiatedRecords()`

### 每条跳记录包含

`navigationId, hop, kind('initial-request'|'redirect'), trigger, parentId,
startUrl, targetUrl, policyAtHop, nextPolicy, emittedReferrer, level, reason,
reasonTrail, policyReason, capApplied, sameOrigin, tlsDowngrade,
capBeforeHop, capAfterHop, backToStartOrigin`

### 工具函数（`src/url.mjs`）

`normalizeStartUrl`、`parseUrl`、`isSameOrigin`、`isTlsDowngrade`、
`effectivePort`、`serializeForEmission`；常量 `POLICIES`、`REASONS`。

## 运行方法

```bash
node --version            # 需要 v24（开发验证于 v24.15.0）
node --test tests/*.test.mjs
# 或
npm test
```

无外部依赖，无需安装。

## 验证范围

全部为本地合成数据，共 27 个测试用例（`tests/policy.test.mjs` 15 个、
`tests/session.test.mjs` 12 个），覆盖：

- 五种策略的同源/跨源发送值与原因
- 起点清洗：userinfo、fragment 剥离，query/path 保留
- 规范化：主机小写、IDN→punycode、默认端口折叠、有效端口同源判断
- `https/wss → http/ws` 降级清空（含 `unsafe-url` 下也清空）与升级不触发
- 粘性 cap：origin/none 上限对后续宽松策略的拦截、cap 只降不升
- 响应逐跳切换策略，本跳与下一跳策略归属正确
- 重定向链内降级后再升回加密源也无法恢复；相对/绝对 `Location` 解析
- 重定向链跳回原站（同一 `navigationId`、`backToStartOrigin`）与
  用户在新页点击链接（新 `navigationId` + `parentId`、cap 重置）的记录区分
- 非法策略、非法 cap、非法/不支持 scheme URL、生命周期误用均抛出明确异常

## 目录结构

```
src/
  url.mjs       # URL 规范化、同源、降级、序列化
  policy.mjs    # 单跳策略求值与原因链
  session.mjs   # Navigation / ReferrerNavigator（重定向链与新导航）
  index.mjs     # 统一导出
tests/
  policy.test.mjs
  session.test.mjs
```
