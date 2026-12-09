# 本地演出网页 · 分块流式首绘验证

仅监听 `127.0.0.1` 的本地演出页面。响应先带齐场次标题（head 块），浏览器对标题
**真正完成一次屏幕绘制后回执**，服务端收到回执或等满 **400ms** 才放行同一场次的
终稿与终止标记（尾块）。目标：尾块尚未放行时页面已有可读内容，不再白屏到整份
响应结束；尾块到达后终稿在原位置展开，标题不移位；每次打开“因等待整份响应而
错过首绘”的次数为零。

## 目录结构

```
server.py                  纯标准库 HTTP/1.1 分块（chunked）流式服务
public/index.html          浏览器入口（普通静态服务，列出全部场次）
tests/cdp_client.py        标准库实现的最小 Chrome DevTools 客户端（无第三方依赖）
tests/test_protocol.py     协议级测试：原始 socket 验证分块时序与边界条件
tests/test_browser.py      真实浏览器测试：headless Chrome 验证真实首绘与原位替换
scripts/run_all.sh         一键语法检查 + 全部测试
scripts/manual_check.sh    curl 手动观察流式时序
artifacts/                 浏览器截图与重复打开指标（测试运行后生成）
```

## 运行（无需联网、无需安装任何东西）

要求：Python 3.11（仅标准库）；浏览器测试需要本机 Chrome（默认路径
`/Applications/Google Chrome.app/...`，也可用环境变量 `CHROME_BIN` 指定）。

### 1. 启动本地服务

```bash
python3 server.py                 # 默认 http://127.0.0.1:8000/
python3 server.py --port 8080    # 换端口
```

浏览器打开 <http://127.0.0.1:8000/> ，点入任一场次即可观察：

1. 页面立刻显示场次标题、场次信息与“终稿尚未放行”的可读状态；
2. 标题完成一次真实屏幕绘制后，页面发出 `POST /ack/<场次id>`；
3. 服务端收到回执（最迟 400ms）后放行尾块，终稿与终止标记在标题下方的
   原占位位置出现，标题坐标保持不变。

### 2. 一键自动核验

```bash
zsh scripts/run_all.sh
# 或分别执行：
python3 tests/test_protocol.py
python3 tests/test_browser.py
```

### 3. 手动观察分块时序

```bash
# 终端 A
python3 server.py
# 终端 B（curl 不执行 JS、不发回执，可直接观察 400ms 超时放行）
zsh scripts/manual_check.sh
```

## 设计要点（如何保证尾块前已有真实首绘）

| 白屏常见成因 | 本实现的处理 |
| --- | --- |
| 服务端整份响应结束才 flush | head 块写出后立即 `flush()`，尾块由 ack/400ms 超时驱动，分块传输带 `0\r\n\r\n` 终止块 |
| head 块过小被浏览器预缓冲 | head 块附带约 1KB  HTML 注释填充，确保首个分块立即进入解析与绘制流水线 |
| 外链 CSS/字体/脚本阻塞渲染 | head 块只有内联 `<style>` 与内联 `<script>`，无 `<link>`、无 `src=`、无 `@import` |
| 回执只代表 DOM 解析、不代表上屏 | 双 `requestAnimationFrame` + 标题非零布局校验后才发 ack，并读取 `first-paint` / `first-contentful-paint` 时序留证；另设 800ms 定时器兜底后台标签页节流 |
| 尾块插入导致标题移位 | head 中预留固定 `#final-slot` 占位容器，尾块只向该容器追加内容，标题节点永不移动（测试断言其 `getBoundingClientRect()` 前后完全一致） |
| 压缩/代理缓冲 | 显式 `Content-Encoding: identity`、`X-Accel-Buffering: no`、`Cache-Control: no-store` |
| 中文被分块切断产生乱码 | 每个分块都以完整 UTF-8 字符串编码后再按字节发送；测试对每个分块单独做严格 UTF-8 解码 |
| 伪造/迟到回执放行别人的流 | 每个在途流发一次性 token，ack 必须同时匹配在途 token；伪造 token 返回 `ok:false` 且不放行；流结束即注销 |

## 测试覆盖（真实正常条件 + 边界条件，均为合成输入与 localhost）

### 协议级 `tests/test_protocol.py`（13 组）

- 正常：head 块先到且只含标题；ack 后尾块放行，含终稿、终止标记与 0 长度分块。
- 边界：不发回执时尾块静默按住，约 400ms 超时后才放行（含时序上下界断言）。
- 边界：提前 ack 时等待显著小于 400ms。
- 边界：未知场次 404；伪造 token ack 被拒绝且不放行；重复 ack 幂等。
- 边界：两场次并发，只回执其一，另一条流不受影响、独立走自己的超时。
- 边界：4 字节生僻字 `𠮷 𩽾`、emoji `🎉🎭`、全角标点、`& < > " '` 原样往返；
  每个分块单独严格 UTF-8 解码（切断多字节字符会直接抛异常）。
- 重复 10 次打开：每次都是“标题先于终稿可读”，错过首绘次数断言为 0。
- 静态入口 `/`、`/performances`、`/healthz`、`/server-log` 可用。

### 浏览器级 `tests/test_browser.py`（7 组，headless Chrome + CDP）

- 尾块尚未到达时：`first-paint`/`first-contentful-paint` 已发生、标题有非零
  布局尺寸且文本正确、终稿节点不存在，并截图存 `artifacts/01-head-painted-before-tail.png`。
- 尾块到达后：完整终稿与终止标记出现，标题四边坐标与尾块前完全一致；
  `first-contentful-paint < tailArrivedAt`。
- 服务端 `/server-log` 中该流实际等待 ≤400ms 且 `acked=true`。
- 多场次标题/内容互不串场。
- 生僻字、emoji、转义后的 `<script>` 以文本显示且不会成为真实脚本节点。
- 连续打开 5 次，逐次记录 paint 与 tail 时序到
  `artifacts/repeated-open-metrics.json`，错过首绘次数断言为 0。
- 屏蔽 ack 请求的超时路径：约 400ms 后页面仍能自动拿到完整终稿，不卡死。

## 核验端点

| 端点 | 说明 |
| --- | --- |
| `GET /` | 静态入口页 |
| `GET /performances` | 合成场次列表 |
| `GET /performance/<id>` | 分块流式场次页 |
| `POST /ack/<id>` | 标题首绘回执（body 带一次性 token） |
| `GET /server-log` | 服务端记录的 head-sent / wait-end / tail-sent 时序 |
| `GET /healthz` | 健康检查 |

所有数据均为 `server.py` 内置合成数据，服务只绑定 `127.0.0.1`，不读取凭据、
不访问外部目标、不上传任何信息。
