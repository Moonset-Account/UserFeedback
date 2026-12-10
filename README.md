# 浏览器装订台 · 三种预览（明文 / gzip / 另一种封装 ZBE）

纯前端 + 本地静态 HTTP 服务，无外部依赖、无网络安装、无外部目标。
所有数据均为本地合成，服务只监听 `127.0.0.1`。

## 题面要点如何落地

| 题面要求 | 实现 |
| --- | --- |
| 冷页只收到明文目录 | `index.html` 只加载 `js/core.js` 与 `data/catalog.json`；gzip / ZBE 解码脚本首次打开对应视图时才动态 `fetch` 并执行，之后只取一次 |
| 公共读页脚本 3 KiB | `js/core.js` 正文 **≤ 3072 字节**（实测见测试页），目录可操作时没有任何解码器脚本 |
| gzip 视图另需 11 KiB | `js/gzip-view.js` **≤ 11264 字节**：RFC1952 头解析（含 FEXTRA/FNAME/FCOMMENT）、CRC32 与 ISIZE 校验，原生 `DecompressionStream` 优先，内置纯 JS RFC1951 inflate 回退 |
| 另一格式另需 13 KiB | `js/zbe-view.js` **≤ 13312 字节**，解析本地 ZBE v1 容器（见下） |
| 整次未打开第三种格式 ≤ 14 KiB | 不点击 ZBE 时 `zbe-view.js` 永不发起请求；会话累计 = `core.js + gzip-view.js`，断言 **≤ 14336 字节** |
| 两个面板交错打开同一 gzip 稿，一个退回明文，另一个仍显示真实解开的首尾 | 解码结果按稿件 ID 做共享 Promise 缓存（`Binding.cache`）；回退只改当前面板状态，不清空共享缓存；首尾用 `Array.from` 按码点计算，emoji 代理对不被切断 |
| 弱网时标题一直不响应 | 面板标题在发起请求前立即渲染“加载中”，解码为异步不阻塞另一面板；服务器支持 `?delay=<毫秒>` 模拟弱网，测试覆盖慢请求期间标题可见、另一面板可操作 |

## 目录结构

```
web/
  index.html            浏览器入口（两个面板 + 明文目录）
  styles.css
  js/core.js            冷页核心（预算 3072 B）
  js/gzip-view.js       gzip 解码（预算 11264 B，懒加载）
  js/zbe-view.js        ZBE v1 解码（预算 13312 B，懒加载）
  data/                 合成数据（由生成器产出，勿手改）
    catalog.json plain/ gzip/ zbe/
  tests/
    run-tests.html      浏览器测试入口
    common.js suite.js test.css
tools/
  server.py             本地静态服务（可选 ?delay= 弱网）
  make_data.py          Python 标准库数据生成器
  make_data_node.js     Node 标准库等价生成器（二选一）
  node-check.js         Node 侧独立交叉核验（无需浏览器）
```

## ZBE v1 容器格式（本地自定义封装，非安全边界）

全部小端整数：

```
魔数 "ZBE1" | u16 version(=1) | u16 frame_count | u32 decoded_len
重复 frame_count 次: u32 frame_len | 逐字节 (+13 mod 256) 的载荷
u32 xor_checksum | 结束魔数 "ZEND"
```

- 多帧长度前缀，解码器对截断、帧溢出、空帧、魔数、版本、校验和逐一报错；
- 变换是文档化的可逆字节旋转，仅用于演示“另一种封装”，不声称保密性；
- `zbe-view.js` 同时暴露 `encode()`，测试可做真实往返。

## 运行

```bash
# 1) 生成合成数据（Python 或 Node 任选其一）
python3 -I tools/make_data.py
#   或
node tools/make_data_node.js

# 2) 启动本地静态服务
python3 -I tools/server.py 8123
```

浏览器打开：

- 应用入口：<http://127.0.0.1:8123/index.html>
- 测试入口：<http://127.0.0.1:8123/tests/run-tests.html>

弱网手动验证：在应用里正常使用；测试第 15 项自动请求
`/data/gzip/m1.gz?delay=400`，期间观察左面板标题已显示、右面板仍可操作。
也可手工把任意请求改为带 `?delay=<毫秒>`，服务器对每个请求先等待再返回。

> 路径约定：模块与数据统一使用根相对 URL（`/js/...`、`/data/...`），
> 因此入口页与 `/tests/` 下的测试页都能正确解析；`Binding.start()` 幂等，
> 测试页与脚本自动启动复用同一个目录请求，不会重复拉取。

## 核验

### 浏览器（真实行为 + 边界条件，共 20+ 断言）

打开测试页后自动串行执行，页面顶部显示 `通过/失败`，标题同步汇总。覆盖：

1. 三个脚本字节预算 + 未开 ZBE 的会话预算
2. 冷页无 gzip/zbe 请求、目录可操作
3. 明文 / gzip / ZBE 正常预览的真实首尾字符
4. 纯 JS inflate 回退路径对全部 gzip 稿与明文逐字节一致
5. emoji 码点、空稿、单字符、大稿（长匹配回溯）
6. 带自定义 gzip 头的稿件、损坏 gzip 的 CRC/ISIZE 拒绝
7. 两面板交错 + 单面板退回明文；真实损坏自动回退且不污染共享缓存
8. 脚本与数据只获取一次（`Binding.fetches` 计数）
9. ZBE 往返、截断/坏魔数/校验和失败
10. 弱网慢请求下标题立即可见、另一面板不阻塞

### Node 侧独立核验（不启动浏览器、不联网）

```bash
node tools/node-check.js
```

用 Node 内置 `zlib` 对每个合成 `.gz` 做独立 ground-truth 比对，
用独立的最小 ZBE 解码器验证容器，并直接从磁盘断言四个字节预算；
退出码 0 表示全部通过。

## 边界与安全说明

- 仅 localhost 与合成输入；不实现、不测试任何漏洞利用、过滤绕过、入侵或规避。
- `.gz` / `.zbe` 以 `application/octet-stream` 原始字节返回，浏览器不会自动解压，
  确保走的是本项目解码器。
- `Cache-Control: no-store` 保证“只获取一次”的计数测试稳定可复现。
