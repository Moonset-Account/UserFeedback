# 打印窗校签 · 改版事件

一个零依赖的前端演示与验证工程，实现题面约定：

> 页面给每一枚正在使用的校签发改版事件。关闭一批校签后换入同名的新签，留下的旧对象也会收到设备延迟补送的一次通知。应答只来自当前活签，每个事件恰好一次。旧签从页面摘除后即使暂时被打印窗口引用，它们的监听器也不能再进入回调；两轮关闭和重开都沿用此约定。

## 快速开始

```bash
node server.mjs          # 默认 http://127.0.0.1:8123/
# 或指定端口
node server.mjs 9000
```

打开的地址：

- 演示页：<http://127.0.0.1:8123/>（根路径 302 跳到 `/public/index.html`）
- 浏览器自检页：<http://127.0.0.1:8123/public/selftest.html>

服务器只绑定 `127.0.0.1`，无外网依赖，不做任何安装。

## 演示页怎么点

按面板上的按钮即可复现题面场景：

1. **发一次改版事件**：17 枚活签各应答一次，卡片高亮，事件汇总表新增一行。
2. **重复投递同一事件**：复用同一 `eventId`，应答数不增加（“每个事件恰好一次”）。
3. **关闭本批校签**：17 枚签撤签、摘除改版监听；右侧“打印窗口仍持有的引用”出现 17 个已摘除对象。
4. **换入新一轮（17 枚同名）**：新对象、新 id、同名；旧引用仍留在打印窗口。
5. **设备延迟补送**：把通知补送给打印窗口里的旧引用，日志显示送达 17 次、**应答 0 次**。
6. 再重复 3–5 步进入第三轮，约定保持一致。

页面下方的“计数”和“按事件汇总”表格给出可核对的数字：

| 阶段 | 活签 | 已撤签 | 应答总数 |
| --- | --- | --- | --- |
| 第一轮发事件 | 17 | 0 | 17 |
| 关闭 + 换第二轮 | 17 | 17 | 17 |
| 第二轮发事件 | 17 | 17 | 34 |
| 设备补送旧引用 | 17 | 17 | 34（不变） |
| 关闭 + 换第三轮 + 发事件 | 17 | 34 | 51 |

## 结构

```
src/badge-hub.js        协议核心：Badge（单签）与 BadgeHub（批次/投递）
public/index.html       演示页
public/app.js           页面交互（真实 DOM 事件、渲染、日志）
public/styles.css       样式
public/selftest.html    浏览器内自检页（协议 + 页面集成 + 性能断言）
public/selftest.js      自检断言
server.mjs              零依赖 localhost 静态服务器
tools/cdp.mjs           极简 Chrome DevTools Protocol 驱动（无第三方依赖）
tools/capture.test.mjs  重新生成截图（人工视觉核验用，不参与断言）
test/badge-hub.test.mjs 协议单元测试（Node 内置 test runner）
test/server.test.mjs    静态服务器测试
test/browser.test.mjs   真实无头浏览器测试（CDP）
```

## 协议要点

- `BadgeHub.installBatch(names)` 装入一批活签；必须先在无活签时调用（未关闭会抛错）。
- `BadgeHub.dispatchRevision({ eventId })` 只发给当前活签；同一 `eventId` 重复投递不产生第二次应答。
- `BadgeHub.closeBatch()` 对整批调用 `Badge#retire()`：`state = 'retired'`、`removeEventListener`、`listenerAttached = false`。
- `BadgeHub.deliverDelayed(recipients, detail)` 模拟设备补送，可指向任意对象（含旧签）。旧签的回调首行即检查 `state`，因此即使监听器因外部引用被再次触发也不会进入回调；仍在册活签已应答过同一 `eventId` 时同样跳过。
- 应答有两个观察路径：构造时传入的 `onRevision` 钩子，以及对象上的 `answer` 事件。内部记账挂在 `answer` 事件上，用户覆盖 `onRevision` 不会破坏记账，也不会中断整批投递（异常记录在 `badge.errors`）。

## 运行测试

```bash
# 协议单元测试 + 静态服务器测试（无需浏览器）
node --test test/badge-hub.test.mjs test/server.test.mjs

# 真实浏览器测试（需本机装有 Chrome/Chromium/Edge/Brave）
node --test test/browser.test.mjs

# 全量
node --test "test/*.test.mjs"

# 重新生成截图（可选，人工核验用）
node --test tools/capture.test.mjs
```

离线环境下全部使用本机浏览器与 `127.0.0.1`，测试会自动挑选已安装的 Chromium 系浏览器，找不到时浏览器用例标记为跳过而非失败。

### 覆盖的断言

**协议（`test/badge-hub.test.mjs`，11 项）**

- 两轮各 17 枚：第一轮应答、换签后第二轮各应答一次、第一轮不再进入回调
- 旧签被打印窗口引用并收到设备延迟补送：应答 0
- 同一 `eventId` 重复投递 / 补送：每个事件恰好一次
- 三轮关闭重开：每轮仅当轮应答，跨轮补送不回调
- 边界：换签前必须关闭、撤签幂等、重复关闭安全、缺 `eventId` 不应答、已撤签对象被直接派发也不回调、监听器抛错不中断整批（错误留痕）、空批次/空补送安全、同名新签是新对象新 id

**浏览器自检页（`public/selftest.html`，真实浏览器内运行）**

- 协议断言（含上述全部边界）
- 真实 DOM 集成：17 枚 chip 渲染、按钮点击后的计数、关闭/换签/补送的界面状态
- 性能：8 轮 × 300 枚换签+投递耗时上限、200 次重复投递不放大回调

**真实无头浏览器（`test/browser.test.mjs`，CDP 驱动）**

- 自检页全部断言通过且无未捕获异常、无控制台错误
- 首页按钮交互全流程（含第三轮累计 34 个旧引用、51 次应答、旧签监听器剩余 0）
- 页面内性能断言：10 轮 × 200 枚、500 次重复投递

## 说明

- 仅用于前端功能与性能验证，所有输入为合成数据，服务只监听 `localhost`。
- 无构建步骤、无第三方依赖、无网络访问。
