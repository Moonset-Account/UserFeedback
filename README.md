# 公开活动日程（合成数据）

本地前端小页：从两个合成的「发行批次」取公开场次，生成一份可下载的日历文件。所有数据都是随题合成的，
不访问任何外部目标，不读取任何凭据，也不做联网安装。

## 运行

```sh
node server.mjs          # 或 PORT=xxxx node server.mjs
```

然后打开：

- 活动页：<http://127.0.0.1:8080/>
- 浏览器内自检：<http://127.0.0.1:8080/test.html>

服务只绑定 `127.0.0.1`。`PORT` 默认 8080，可覆盖。

页面用法：在「发行批次」下拉框里选批次 → 点「导出公开日历」下载 `.ics`；「导出检查」区域会同时给出
物理行字节数报表、折行示意图与导出预览，下载前已在页内自检过一遍。

## 题目要点的落地位置

| 要点 | 实现 | 对应代码 |
| --- | --- | --- |
| 每物理行 ≤ 75 UTF-8 字节，续行前导空格也计入 | `foldLine()` 按 75 字节预算折行，续行先放一个空格再从预算里扣 | `public/lib/ics.mjs` |
| 中文 + 补充平面字符（🙂）长标题 | 按 grapheme 簇折行，不切开代理对；集群本身超限时退回按码点折 | `public/lib/ics.mjs` `atoms()` |
| 展开后无损 | `unfold()` 严格按单一前导空格合并 | `public/lib/ics.mjs` |
| 跨日时刻逐字保留 | 不经过 `Date`，直接取 ISO 串里的日期时间数字；带 `+08:00` 的写 `TZID=Asia/Shanghai` | `toIcsDateTime` / `dateTimeParts` |
| 后到响应覆盖新批次 | 单调递增 token，只有当前 token 的响应才提交 | `public/lib/batch-controller.mjs` |
| 只保留最近批次 | `committedEvents()` 是导出唯一数据源；未就绪时抛错 | `public/lib/batch-controller.mjs` |
| 筹备人私有标记/续行不入公开字节 | 白名单 `toPublicEvent()` + 序列化前后泄漏检查 | `public/lib/ics.mjs`、`public/app.mjs` |
| 内审稿里像场次标题的行 | 只出现在 `organizerDossier` 里，永不进入公开视图 | `public/data/batches.mjs` |

## 测试

```sh
npm test            # 26 个核心单元测试（折行/解析/时刻/隐私/竞态）
npm run test:server # 8 个本地 HTTP 集成测试
npm run test:all    # 全部 34 个（不含浏览器）
npm run test:e2e    # 2 个真实浏览器测试（需要本机已装 Chrome/Chromium）
```

`npm run test:e2e` 用本机已安装的 Chrome（headless）打开：
- `/test.html` —— 页内 12 条断言全过才 `PASS 12/12`；
- `/?batch=batch-2026-12-11&autotest=1` —— 真实活动页选中最新批次后跑同一套导出前检查，
  把预览写回 DOM 供测试读取（`data-autotest="pass"`）。

未装 Chrome 时该测试会直接报“找不到本地 Chrome/Chromium”，不会联网安装；可用 `CHROME_PATH` 指定路径。

## 合成数据

`public/data/batches.mjs` 两个批次：

- A（2026-12-05，修订 1）：2 场，其中 1 场跨日（22:30 → 次日 01:10）。
- B（2026-12-11，修订 2）：2 场，其中 1 场跨日（23:30 → 次日 02:15），标题是
  `冬季公开夜谈🙂MidnightEchoSessionWithGuestsAndLongTitlesAcrossTheClock`（128 字节），
  用来复现“一行超限”。

每个事件都额外挂了 `organizerDossier`（`privateMarker` / `author` / 多行 `note`），其中 B 的第一条 note
里有一行 `SUMMARY:场次标题（内部占位，不得外发）`，故意长成场次标题的样子，用来验证“不会出现在任何公开字节”。

竞态复现：`/api/batch` 支持 `delay=`（上限 2s）；活动页对 A 固定加 900ms 延迟、B 只加 10ms，
真实点击「A → B」时能看到 A 的慢响应后到但被丢弃。

## 边界与防御

- 路径穿越 `../`、`%2e%2e/`、NUL 字节 → 403/404；非 GET/HEAD → 405。
- `foldLine` 拒绝含 CR/LF 的内容行（防注入）。
- `dateTimeParts` 遇到 `+hh:mm` 但没给 `TZID` 时抛错，宁可不导出也不悄悄改时间。
- `delay` 参数被钳到 0–2000ms，NaN/负数归零。
- 所有浏览器测试只访问 `127.0.0.1` 的临时端口，Chrome 用一次性 profile，结束后删除。

## 目录

```
public/
  index.html  app.mjs  style.css  test.html
  lib/ics.mjs              折行/展开/序列化/解析（Node 与浏览器共用）
  lib/batch-controller.mjs 竞态守卫
  data/batches.mjs         合成批次数据
server.mjs                 本地静态服务 + 合成 API
tests/
  core.test.mjs            单元测试
  server.test.mjs          HTTP 集成测试
  e2e.test.mjs             真实浏览器测试
```
