# 校准脚本版本约束与发布预算（本地合成验证）

本目录是一个**完全本地、仅使用合成输入与 127.0.0.1** 的最小复现工程，用于验证：

1. 同一版校准脚本在 `identity` 与两种 gzip 压缩级别（level 1、level 9）之间轮换传输时，
   浏览器始终正常执行，页面恰好出现一次本版校准标记；
2. 节点若仍返回上一版脚本，浏览器依据子资源完整性（SRI）元数据拒绝执行，
   页面不会出现上版标记；
3. 公开页面上的完整性元数据**只有一条、恰好 51 个 ASCII 字节**的
   `sha256-<base64>` 标记，满足发布预算。

## 为什么一条 51 字节元数据就能覆盖三种传输

SRI 的摘要是浏览器在**传输解码之后**、对最终实体体计算的：

```
wire bytes  --(Content-Encoding 解码)-->  entity bytes  --(SHA-256 + base64)-->  SRI 摘要
```

三种传输（`identity`、gzip level 1、gzip level 9）解码后的实体体逐字节相同，
因此摘要相同，一条 token 即可同时覆盖，切换压缩级别不会误挡当前版。
上一版脚本实体体不同 → 摘要不同 → SRI 校验失败，浏览器拒绝执行且不产生任何标记。

token 形如 `sha256-`（7 字节）+ 43 字节 base64（32 字节 SHA-256 摘要），
合计 **51 个 ASCII 字节**。

## 目录结构

```
src/
  calibration.current.js    当前版校准脚本（合成，无网络/存储行为）
  calibration.previous.js   上一版脚本夹具（内容刻意不同）
  index.template.html       页面模板，含 __INTEGRITY__ 占位
tools/
  build.py                  计算 SRI、生成 dist/ 与 stale-fixture/
  server.py                 仅绑定 127.0.0.1 的静态服务，三种传输轮换
tests/
  protocol_tests.py         协议层：真实 HTTP/1.1 请求、gzip 解码、SRI 判定镜像
  browser_tests.py          真浏览器：无头 Chrome 独立冷 profile 冷加载
  script_guard_test.mjs     Node 纯逻辑：标记恰好一次的幂等守卫
run_tests.py                一键构建 + 全部测试
```

`dist/` 与 `stale-fixture/` 是构建产物，不纳入版本控制（见 `.gitignore`）。

## 构建

```bash
python3 -I tools/build.py
```

输出：

- `dist/calibration.js`：当前版脚本，实体体与 `src/calibration.current.js` 完全一致；
- `dist/index.html`：把占位替换为真实 51 字节 token 的公开页面；
- `dist/SHA256SUMS`：两个版本**解码后实体体**的 SHA-256 清单；
- `stale-fixture/calibration.js`：上一版夹具，独立于公开目录，仅供模拟残留节点。

## 启动本地静态服务（浏览器入口）

```bash
python3 -I tools/server.py --port 8000
# 打开 http://127.0.0.1:8000/
```

每次请求 `/calibration.js`，传输按 `identity -> gzip(level 1) -> gzip(level 9)`
轮换并循环；响应带 `Cache-Control: no-store` 与 `Vary: Accept-Encoding`。
连续刷新页面可在服务端日志里看到三种 `Content-Encoding`（无 / `gzip` / `gzip`），
页面每次都只出现一个本版标记。

测试专用的“残留上一版”路由默认关闭，需显式开启：

```bash
python3 -I tools/server.py --port 8000 --serve-stale
# 访问 http://127.0.0.1:8000/calibration.js?fixture=stale 可取得上一版实体
```

另有不推进轮换计数器的强制传输参数，仅用于核验：
`/calibration.js?encoding=identity|gzip1|gzip9`。

## 运行全部核验

```bash
python3 -I run_tests.py
```

或分步执行：

```bash
python3 -I tools/build.py
python3 -I tests/protocol_tests.py
node tests/script_guard_test.mjs
python3 -I tests/browser_tests.py          # 可用 CAL_CHROME 覆盖浏览器路径
```

### 协议层覆盖（11 项，stdlib 真实 HTTP）

- 页面恰好一条 token、长度 51、全 ASCII、正则形态合法，且匹配当前版解码实体；
- 当前版与上一版摘要不同；
- 连续 9 次自然请求覆盖三轮轮换，gzip 解码后与 identity 实体**逐字节相同**；
- 轮换顺序与回绕正确；强制传输参数不推进计数器；
- 两个 gzip 级别均为合法 gzip、同级别输出确定（`mtime=0`）、与 identity 线字节不同；
- 上一版夹具在 SRI 判定镜像下必然失败，当前版在三种传输下全部通过；
- 未开启开关时残留路由返回 404；
- 页面与脚本均带 `no-store`；未知路径 404、无目录列举；
- 公开页面与当前版脚本中不包含上一版版本字符串（防御性数据最小化）。

### 真浏览器覆盖（无头 Chrome，每次全新临时 profile 的冷加载）

- 对三种传输分别预热轮换计数器后冷加载：页面恰好一个本版标记、
  仅一条 SRI 元数据、`onerror` 状态位不被置起、DOM 中无任何上版字符串；
- 对上一版在三种传输下分别冷加载：标记数量为 0、`data-script-status="blocked"`
  置起、渲染 DOM 中两个版本字符串都不出现、Chrome stderr 含 SRI 拦截信息；
- 两次相互独立的冷加载各自只挂载一个标记（冷加载 + 恰好一次）。

### 纯逻辑覆盖（Node，无依赖）

- DOM 就绪时立即挂载、loading 时等 `DOMContentLoaded`；
- 同一 DOM 内重复求值不会产生第二个标记或第二个监听器；
- 上一版夹具若被直接执行确实会挂上版标记——印证拦截必须由 SRI 完成。

## 边界与范围声明

- 全部流量仅限 `127.0.0.1` 临时端口，无外网请求、无凭据读取、无上传；
- 不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避行为；
- 仅验证本地前端功能、传输一致性与防御性数据最小化；
- gzip 压缩级别对这种小文件的体积差可能不单调，因此测试不断言
  “level 9 一定更小”，只断言合法 gzip、解码一致与线字节不同。
