# 放映页：基础图 + 两段切片注释

本地可运行的浏览器放映页，演示「翻片时旧注释尚未结束」的读取隔离：

- 基础图按片切换（旧片 / 新片）。
- 选读注释以**两段**推送：首段固定 **512 字节**，尾段 **32 KiB** 由单独事件放行。
- 旧片首段可读、尾段尚未放行时翻到新片：新片有独立的完整注释，必须在旧尾段被允许发送**之前**可用。
- 画面只接受**当前片**的首尾句；旧片已送出的字节最多 **512**。
- 快翻后回到原片，它仍可**独立重开**（新的请求、新的会话），而不是复用被中止的那条读取。

只用合成输入与 `localhost`，不联网安装、不访问外部目标、不读取凭据、不上传。

## 运行

需要一个 Node.js（≥ 20；已在 Node 24 验证）。无需安装任何依赖。

```sh
cd <workspace>
node server.mjs 4173        # 等价 npm start
```

然后打开浏览器：

- 放映页：<http://127.0.0.1:4173/>
- 浏览器自检页：<http://127.0.0.1:4173/tests.html>

服务只绑定 `127.0.0.1`，数据全部由本地进程合成。

## 页面怎么操作

1. 点「翻到旧片」：旧片请求建立，源立即送出 512 字节首段，尾段保持挂起。
2. 在旧片仍挂着尾段时点「翻到新片」：浏览器中止旧读取；新片请求独立建立并完整到达。
3. 点「放行旧尾段」：源尝试把旧尾段写回旧连接。画面不得改变，首尾句仍来自新片。
4. 「服务端观测」面板列出每个请求实际写出的首段/尾段字节、是否完成、连接是否已断。
5. 点「重置源」把两片的放行状态和统计清回初始值；随后可重跑同样的流程。

## 协议

| 端点 | 方法 | 作用 |
| --- | --- | --- |
| `/api/commentary/{old-slide\|new-slide}` | GET | 单条分块响应：先 512 字节，再按放行事件追加 32 KiB |
| `/api/annotations` | GET | 两片的注释与各自首段/尾段/全长字节数 |
| `/api/gate/{slide}/release` | POST | 放行该片尾段的独立事件 |
| `/api/gate` | GET | 查看两片当前放行状态 |
| `/api/stats` | GET | 每个请求实际写出的字节、完成/断开标记、放行事件 |
| `/api/reset` | POST | 恢复初始放行状态并清空统计 |

初始状态：`new-slide` 尾段已放行（独立完整），`old-slide` 尾段挂起（等待放行事件）。

注释内容是合成的 ASCII 文本，两片都带有唯一标记：

- 首段第一句：`OLD-FIRST-SENTENCE.` / `NEW-FIRST-SENTENCE.`
- 尾段最后一句：`OLD-LAST-SENTENCE.` / `NEW-LAST-SENTENCE.`

因此「画面是否串片」可以直接用字符串断言。

## 实现要点

`public/projector.js` 里有两个约束：

1. **导航即中止**：`goTo()` 先对上一会话调用 `AbortController.abort()`，浏览器随即断开旧连接，服务端无法再把旧尾段推给这个页面。
2. **世代校验**：每个请求带一个单调递增的 `epoch`。任何到达的块在**计入字节、渲染**之前都先比对 `epoch`；不匹配就整块丢弃并 `reader.cancel()`。渲染只读当前会话。

服务端在 `server.mjs` 里记录「实际写到 socket 的字节」而不是「希望写出的字节」：连接断开后 `res.write()` 的尾段被抑制，并标记 `tailSuppressed`，所以 `/api/stats` 能证明旧读取端确实只收到 512 字节。

## 测试与核验

三组测试全部可离线重复运行：

```sh
node --test --test-timeout=120000 tests/projector.test.mjs tests/server.test.mjs tests/browser.test.mjs
# 或 npm test
```

> 注意：`node --test tests/` 会把目录当模块解析而失败；请像上面那样列出文件，或给目录加引号的 glob。

| 文件 | 覆盖 |
| --- | --- |
| `tests/projector.test.mjs` | 纯前端会话逻辑：正常路径、翻片中止、迟到块丢弃、快翻回原片、放行后不串片（用可控 `ReadableStream` 桩） |
| `tests/server.test.mjs` | 真实分块 HTTP：512 字节先到 / 尾段挂起、断连后尾段被抑制、新片独立完整、reset 丢弃挂起尾段、静态页 |
| `tests/browser.test.mjs` | 真实 headless Chrome（CDP）：跑 `/tests.html` 自检页 + 直接驱动放映页 UI，断言画面首尾句与 `/api/stats` 的字节数 |

当前共 14 条：前端单测 6、服务端集成 7、浏览器端到端 1（内部驱动 4 条自检用例 + 放映页 UI 全流程）。

浏览器测试在找不到 Chrome 时会自动跳过，不影响前两组。Chrome 路径按 macOS 常见位置查找：

- `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`
- `/Applications/Chromium.app/Contents/MacOS/Chromium`
- `/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge`

### 边界与失败路径

- 旧片只收到首段：尾段挂起时 `/api/stats` 中该请求 `tailBytes = 0`。
- 翻片后放行旧尾段：服务端 `released = 0`、`tailSuppressed = true`，前端旧会话 `deliveredBytes = 512`。
- 放行前先断连再放行：尾段不会写入已断开的连接。
- 快翻两次（旧→新→旧）：中间新片请求也被中止，只有最后一个会话存活。
- 回到原片：产生第二个 `old-slide` 请求，独立完成并显示原片自己的首尾句。
- 未知片名或错误路径返回 404 / 403，不会越出 `public/` 目录。

### 性能观察

浏览器测试最后一条断言：从导航到画面可用（首段就绪）耗时存在且 `< 2000ms`。放映页每秒 4 次拉取 `/api/stats` 仅用于展示，不影响注释流；注释本身是单次分块响应，首段到达即为可用点，无需等待 32 KiB 尾段。

## 目录

```
server.mjs            本地静态服务 + 注释分块端点 + 放行事件 + 统计
public/index.html     放映页
public/main.js        放映页接线与观测面板
public/projector.js   切片会话、世代校验、中止、渲染
public/tests.html     浏览器自检页壳
public/browser-tests.js  自检页的用例
public/styles.css
tests/*.test.mjs      node:test 用例
```
