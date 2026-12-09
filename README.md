# 工单台 · 三入口懒加载与本地凭据核对样例

纯本地前端样例：三个独立入口、首屏零面板、面板脚本按需懒加载、HMAC-SHA256 本地凭据签发与双向核对。
**零第三方依赖、零外部请求、合成数据、仅监听 127.0.0.1**；不读取 Cookie/凭据，不使用任何持久化存储。

## 一、目录结构

```
index.html                  壳层（冷启动唯一响应，内联引导脚本，无任何外链 <script src>）
app/
  core/cred.js              共享凭据核（HMAC 签发/核对、最小声明集、内存保管箱、面板工厂）
  panels/ticket-a.js        入口 A 专属脚本（懒加载，仅注册）
  panels/ticket-b.js        入口 B 专属脚本（懒加载，仅注册）
  panels/audit.js           入口 C 专属脚本（壳层永不引用；仅存在于磁盘，HTTP 传输恒为 0）
server/
  app.mjs                   静态服务工厂（记录每次请求路径与响应字节，供测试核验）
  static-server.mjs         本地静态服务器（Node 内置模块，127.0.0.1）
tests/
  run-tests.mjs             Node 核验套件（真实 HTTP 传输计数 + VM 沙箱跑真实壳层/面板脚本）
  sandbox-stub.cjs          最小 DOM 桩（刻意不提供 cookie/storage，触碰即失败）
  budget.sh                 纯 shell 字节预算核验（wc/awk，无需解释器执行产品代码）
  browser/index.html        浏览器内核验台（真实 iframe + 同源 fetch，可视化 pass/fail）
```

## 二、运行（本地 HTTP 静态服务）

要求 Node.js ≥ 18（用到内置 `fetch` 与 Web Crypto，无需 `npm install`）。

```sh
node server/static-server.mjs          # 默认 http://127.0.0.1:8123/
# 或指定端口：
node server/static-server.mjs 9000
```

浏览器打开：

- 应用入口：`http://127.0.0.1:8123/`
- 浏览器内核验台：`http://127.0.0.1:8123/tests/browser/`（自动运行全部核验并渲染报告）

## 三、自动化核验

```sh
node tests/run-tests.mjs       # 全量核验，退出码 0 表示全部通过
sh tests/budget.sh             # 只核字节预算（不启动服务）
```

当前环境若禁止解释器执行，可用浏览器核验台作为真实运行证据；字节预算也可手工核对：

```sh
wc -c index.html app/core/cred.js app/panels/ticket-a.js app/panels/ticket-b.js
```

## 四、题面约束 → 实现与核验映射

| 题面约束 | 实现方式 | 核验点 |
| --- | --- | --- |
| 三个独立入口，首次打开一个面板也没有 | 壳层只渲染三个按钮与空控制台提示；面板容器在首次点击时才创建 | T1.5/T1.6/T1.7 |
| 冷启动壳脚本响应最多 4 KiB | `index.html` 单文件 4031 B，引导逻辑全部内联且无外链脚本 | T1.2、budget.sh |
| 两面板首次开启新增脚本响应体合计最多 15 KiB | 共享核 9593 B 只下载一次；A/B 专属脚本各 375 B；合计 10343 B | T2.1–T2.3 |
| 第三个面板专属脚本传输为零 | 入口 C 是无脚本占位（仅切换一个说明节点），SRC 映射不含 audit.js | T2.4–T2.7、T5.2 |
| A 签发的对象 B 按原身份核对，反向亦然 | 同一共享核内 HMAC-SHA256 对称签名；核对通过回传 `{issuer, subject, issuedAt, expiresAt}` 白名单视图 | T3.1–T3.4 |
| 切换 32 次 / 45 次后旧对象仍有效 | 面板只隐藏不销毁；模块 Promise 缓存；凭据与保管箱纯内存 | T4 两组场景 |
| 回访不得再下载脚本 | `loadScript` 命中缓存直接返回，不创建 script 元素、不产生请求 | T5.1、T4 下载增量断言 |

## 五、凭据设计（防御性数据最小化）

- 令牌形状：`base64url(payload).base64url(HMAC-SHA256(key, payload))`，无头部段。
- 声明白名单固定为 `v / iss / sub / jti / iat / exp`，出现任何额外声明一律拒绝（`unknown-claim`）。
- 身份标识：必须为字符串，去首尾空白后长度 1–64，拒绝 ASCII/C1 控制字符；非字符串、空串、超长均拒绝。
- 结构防御：非对象声明、原型污染对象、错误版本、非法签发者、非有限时间戳、过期（`now >= exp`）、签名编码错误、签名不匹配均有独立原因码。
- 展示层只经 `redact()` 白名单取字段；所有用户数据走 `textContent`，不拼接 HTML。
- 密钥为 32 字节**纯合成固定字节**（仅本地样例），不来自任何凭据系统；样例不访问网络、Cookie、localStorage、sessionStorage、indexedDB、caches。

## 六、测试覆盖（正常 + 边界）

正常路径：冷启动零面板 → 开 A（核+A 两次请求）→ 开 B（仅 B 一次请求）→ A/B 双向签发核对 → 32/45 次切换 → 回访零下载。

边界路径：`null`/空串/无点/多点/坏编码输入、签名篡改、载荷替换、数组/字符串/数字型声明、未知/缺失声明、版本错误、非法签发者、过期与临界时间、空身份/超长身份/控制字符/非字符串身份、白名单剥离、持久化 API 与外部主机扫描。

## 七、边界与禁止事项说明

- 本样例只包含功能、传输预算与数据最小化的防御性验证；不包含、也不用于任何漏洞利用、过滤绕过、入侵或规避测试。
- 全部流量限定在 `127.0.0.1`；不联网安装依赖，不访问外部目标，不上传任何数据。
- `Cache-Control: no-store` 由静态服务统一设置；“回访不下载”的断言以应用内模块缓存与真实请求计数为准（不依赖浏览器磁盘缓存语义）。
