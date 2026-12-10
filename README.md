# 双窗口印样登记 · 前端功能与性能核验

纯前端实现，无第三方依赖、无构建步骤、不联网。所有“印厂”语义均在浏览器
`localStorage` + `BroadcastChannel` + `navigator.locks` 内本地模拟，输入全部为
本地合成数据，仅监听 `127.0.0.1`。

## 1. 题面约束与实现对照

| 题面要求 | 实现位置 | 行为 |
| --- | --- | --- |
| 同一印样有试印、正式印两个入口，两窗可同时操作 | `index.html` + `src/app.js` | 每个窗口两个按钮；两个独立 iframe / 浏览器标签各自加载独立应用上下文 |
| 同一印次标记的正式印只能在印厂登记一份 | `src/mock-factory.js` `formal()` | 按 `runId` 幂等：重复请求返回同一张回执并计入 `formalDuplicateRejects`，不产生第二份登记 |
| 不同印次标记可使用相同正文 | `verifyPayload()` 按 `bodyHash` 内容寻址 | 相同哈希可被新印次以引用方式登记，服务端正文接收 0 字节 |
| 迟到旧回执不得把正式印按钮恢复成未发送 | `src/store.js` 单调版别守卫 | 比较键 `(版别, 全局序号)`：正式印版别 2 恒高于试印版别 1，与到达时间无关；旧回执留档但不改当前版别 |
| 网络短断后重新取得同一回执 | `src/control.js` + `app.js` | 离线请求抛 `NetworkError` 且不登记；恢复在线后自动 `receipts` 重取，同 ID 回执幂等合并不回退 |
| 两窗回执各自保留版别、有效印章顺序、原提交窗 | 回执字段 `version / stamps / windowId` | 每窗独立 `ReceiptStore` 持久化，跨窗经 `BroadcastChannel` 同步，列表展示三要素 |
| 每份正文 16 KiB，同印次两次查看与重连合计只传一次完整正文 | `src/body.js` | 正文精确 16×1024 字节；按 SHA-256 去重，成功登记后只发哈希引用；客户端与服务端双侧统计正文字节 |

## 2. 启动本地静态服务

```bash
cd <本目录>
python3 -m http.server 8123 --bind 127.0.0.1
# 或：./serve.sh 8123
```

> 必须通过 http://localhost 打开（安全上下文），页面使用 `crypto.subtle` 计算正文哈希；
> 直接以 `file://` 打开时该 API 在部分浏览器不可用。

## 3. 浏览器入口

- 自动化核验台（推荐）：<http://localhost:8123/test.html>
  页面内含两个真实独立窗口（iframe），点击“运行全部测试”即可看到 7 组正常 / 边界 / 性能用例结果。
- 手动双窗口：
  - 窗口 A：<http://localhost:8123/index.html?win=win-A&run=RUN-001>
  - 窗口 B：<http://localhost:8123/index.html?win=win-B&run=RUN-001>

### 手动复现题面场景（可用浏览器控制台操作共享控制台）

```js
// 在任一窗口 DevTools 控制台
import('/src/control.js').then(({ Control }) => {
  // 1) 让试印请求滞留（回执迟到）
  Control.hold('trial');
  //    → 在 A 窗点“试印入口”，在 B 窗点“正式印入口”
  // 2) 放行迟到的试印
  Control.release('trial');
  // 3) 模拟网络短断 / 恢复
  Control.setMode('offline');
  Control.setMode('online');
});
```

## 4. 自动化测试清单（test.html，真实双窗口）

0. **公开输入样例（题面随附）**：两窗独立印次、一窗重复正式印；各自查回原单，重复印次最多 16 KiB 正文
1. **正常路径**：两窗分别试印 / 正式印，回执版别、印章顺序、原提交窗完整，查看不重复登记
2. **幂等**：同一印次重复正式印全厂一份，重复请求仅发哈希引用（0 正文）
3. **迟到回执竞态（题面核心缺陷回归）**：试印滞留、正式印先成功、放行后按钮不得恢复未发送
4. **网络短断**：离线不登记，恢复后自动重新取得同一回执、不回退、不产生第二份
5. **正文预算**：同印次重复提交 + 两次查看合计恰好 16 KiB；不同印次相同正文引用提交零字节
6. **边界**：空印次安全返回空数组、正文精确 16 KiB、同回执反复重取幂等不回退
7. **性能**：1000 张迟到旧回执冲击，版别零回退，守卫处理 < 1s

## 5. Node 侧逻辑核验（可选，无浏览器时）

Node 24 内置 Web Crypto / BroadcastChannel / Locks API，配合内存 localStorage 垫片运行同一套核心逻辑：

```bash
node tools/node-test.mjs
```

覆盖 13 个断言用例（含题面公开样例、正文构造、哈希去重、单调守卫、印厂幂等、短断、滞留迟到、跨窗同步、预算、性能）。
该命令只做本地计算，不发起任何网络请求。

## 6. 目录结构

```
index.html            单窗口应用入口（?win=win-A&run=RUN-001）
test.html             双窗口自动化核验台
styles.css
serve.sh              localhost 静态服务脚本
src/
  control.js          网络模式 / 延迟 / 请求滞留控制台（跨窗共享）
  body.js             16 KiB 正文构造、SHA-256 内容寻址、传输预算统计
  mock-factory.js     模拟印厂：幂等登记、回执查询、服务端正文字节统计
  store.js            单窗回执仓储 + 单调版别守卫 + 跨窗同步
  app.js              应用 UI 逻辑、重连重取、去重上传
  test-runner.js      浏览器端 7 组用例
tools/
  node-test.mjs       Node 24 逻辑核验（12 个断言用例）
```

## 7. 边界与限制说明

- 模拟层只验证前端功能与传输预算，不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避行为。
- `navigator.locks` 保证两个窗口并发登记时服务端写操作串行化；不支持该 API 的环境会退化为单上下文执行。
- 滞留端点有 20 秒安全超时，仅用于测试，避免异常情况下请求永久挂起。
