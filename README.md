# 双版本 shell.js 繁忙格导出与内网源稿定位（本地合成验证）

纯本地、零外部依赖的前端验证工程。所有数据均为随题合成样例，服务只绑定
`127.0.0.1`，不联网、不读取凭据、不上传、不访问任何外部目标，也不包含任何
漏洞利用 / 过滤绕过 / 入侵规避代码。

## 1. 题目约束与实现对应

| 题面要求 | 实现位置 |
| --- | --- |
| 两版生产脚本都叫 `shell.js`，热点都在生成文件第 1 行 | `public-site/evening/shell.js`、`public-site/morning/shell.js`（均为单行、无 `sourceMappingURL`） |
| 公开只公布每个 10ms 格是否繁忙，采样次数属内部资料 | `shared/buckets.js` 的白名单导出 `busy-buckets/v1`，只有 `schema / bucketSizeMs / busyBuckets` |
| 忙区 `[10,30)` 可整段上报也可拆成很多小区间，公开字节相同 | `canonicalPublicBytes()` 先聚合为格集合再规范化；测试见 `tests/analyzer.test.js` |
| 乱序到达公开字节仍相同 | 格集合 + 排序规范化，乱序摄入测试覆盖 |
| 外网从两个生产入口取得的源码映射数均为零 | 公开站根目录无任何 `.map`；常见 map 路径全部 404；磁盘扫描 + HTTP 探测双重测试 |
| 关掉映射后，旧版采样不得落到新版源稿 | `ReportAnalyzer.setMappingEnabled()` 关闭后只回 `mapping-disabled`，绝不借用其他版本 map |
| 内网把各版采样定位回各自源稿行 | 自研 Source Map VLQ 解码（`shared/vlq.js`、`shared/sourcemap.js`），每版独立注册 map |
| 晚刊命中第 3 行 `foldInside`、晨刊第 9 行 `paintInside` | 题面 map/源稿原样保存在 `internal-site/data/`，测试断言行号与函数名 |
| 含重复采样报告重放，每版定位资料至多一份 | 报告按 `reportId` 幂等；`internalLocations()` 每版只产出一个响应对象 |

### 期望结果对照（题面）
- 公开只见占用格 1 和 2；
- 公开源映射份数：0；
- 内网：晚刊 `reader.ts` 第 3 行 `foldInside`（内部采样数 624），
  晨刊 `reader.ts` 第 9 行 `paintInside`（内部采样数 622）。

## 2. 目录结构

```
shared/                 纯逻辑（浏览器与 Node 共用）
  vlq.js                Base64-VLQ 解码（Source Map Rev3）
  sourcemap.js          mappings 解析 + 生成坐标 -> 源稿行定位
  buckets.js            10ms 时间格、半开区间、规范化公开字节
  analyzer.js           版本隔离 / 报告幂等 / 公开聚合 / 内网定位
public-site/            公开站根目录（无任何 map，只托管生产脚本与公开页）
  evening/shell.js      晚刊单行生产脚本
  morning/shell.js      晨刊单行生产脚本
  vendor/buckets.js     公开页唯一依赖（刻意不含映射解析能力）
  index.html, app.js    浏览器公开入口
internal-site/          内网站根目录（map/源稿/合成报告，与公开站进程隔离）
  data/                 题面两份 source map、两份源稿、合成报告
  vendor/               完整分析逻辑
  index.html, app.js    浏览器内网入口（含页面内自检）
server/                 127.0.0.1 静态服务器（路径穿越防护）
tests/                  node --test 测试（36 个，正常/边界/HTTP/页面冒烟）
```

## 3. 运行方式

要求 Node.js >= 20（开发使用 Node 24），无需 `npm install`。

### 一键启动两台本地服务

```bash
npm start
# 等价于 node server/start-all.js
```

然后浏览器打开：

- 公开火焰图入口：<http://127.0.0.1:8080/>
- 内网分析入口：<http://127.0.0.1:8081/>

也可分别启动（端口可用 `PORT` / `PUBLIC_PORT` / `INTERNAL_PORT` 覆盖）：

```bash
node server/serve-public.js     # 默认 8080
node server/serve-internal.js   # 默认 8081
```

### 运行全部测试

```bash
npm test
# 等价于 node --test 'tests/**/*.test.js'
```

## 4. 浏览器核验步骤

1. 打开公开页 <http://127.0.0.1:8080/>：
   - 繁忙格可视化中只有格 1、2 为繁忙（忙区 `[10,30)`）；
   - 表格显示“整段区间 / 细拆区间 / 点采样”三种上报的公开 JSON 与字节长度完全一致；
   - 映射探测表中两个 `shell.js.map` 均为 404，结论为“源码映射数均为 0”，
     且脚本内 `sourceMappingURL` 显示“无”。
2. 打开内网页 <http://127.0.0.1:8081/>：
   - 定位表：晚刊 `(1,19) -> reader.ts 第 3 行 foldInside（624）`，
     晨刊 `(1,20) -> reader.ts 第 9 行 paintInside（622）`；
   - 自检清单全部为绿色对勾，包括：
     重放幂等（accepted=5 / replayed=5）、乱序与细拆字节一致、
     公开导出无内部资料、关闭晚刊映射后 `mapping-disabled` 且不借用晨刊 map、
     10 类非法报告全部拒收、跨端口探测公开站映射数为 0；
   - 页面顶部输入框可改公开站基址后点“重新自检”。

## 5. 测试覆盖（真实正常与边界条件，无虚构断言）

- `tests/analyzer.test.js`：VLQ 解码、源稿行定位、时间格边界
  （`10→格1`、`29.999→格2`、`30→格3`、半开 `[10,30)→[1,2]`）、
  字节一致性、乱序、幂等重放、关映射不串版、未知版本拒绝、
  10 类非法输入拒收、10 万采样性能基线（< 500ms）。
- `tests/http.test.js`：真实启动两台服务器，验证公开站零 map、
  map 路径 404、`../` 与编码穿越被 403/404 拦截、内网资料公开站拿不到。
- `tests/browser-modules.test.js`：浏览器模块图可加载、公开站不含映射模块。
- `tests/page-render.test.js`：用最小 DOM/fetch 模拟实际执行两个页面 `app.js`，
  验证渲染结果与页面内自检判定。

## 6. 防御性与数据最小化说明

- 公开导出是固定键顺序的白名单结构，采样数、版本名、源稿、函数名永不进入；
- 公开站物理上不持有 map，且其 `vendor` 目录刻意移除了 VLQ/映射解析模块；
- 静态服务器对每个请求做 `realpath` 前缀校验，阻断路径穿越与符号链接越界；
- 所有报告先完整校验再一次性提交，非法输入不改变任何已有状态；
- 仅监听回环地址，响应带 `X-Content-Type-Options: nosniff` 与 `Cache-Control: no-store`。
