# 直播字幕台（本地合成数据 · 纯前端）

共用网址按角色区分：只读观众打开 `/`，制作席打开 `/?mode=studio`。全部输入为本地
合成数据，服务仅监听 `127.0.0.1`，无外部网络请求、无第三方依赖、无凭据读写。

## 题目约束与实现对照

| 约束 | 实现 |
| --- | --- |
| 只读冷开首句可见、暂停可响应，脚本响应正文合计 ≤ 4 KiB | 入口只加载 `src/player.mjs`（实测 3055 B）；首句在 `track.json` 返回后同步渲染，暂停按钮为普通同步事件 |
| 64 KiB 双语校对脚本不挡只读首屏 | 校对代码（`proof-panel.mjs` / `proof-worker.mjs` / `proof-core.mjs`）仅在制作席点击“展开校对”后动态 `import()`，只读页网络面板无任何 `proof-*` 请求 |
| 制作席同时收到两次修订，面板只显示最新修订逐句命中的词条编号 | 修订状态机（`proof-core.mjs` 的 `applyRevision`/`completeRevision`）：忙碌时新修订覆盖待处理槽，旧版结果 `superseded` 不渲染；面板最终只出现最新 seq 的 2048 个编号 |
| 等价组合字符与预组字符命中同一词条 | 词库同时收录 NFC（`é` U+00E9）与 NFD（`e`+U+0301）两形态，匹配键统一 `normalize('NFC')`，两形态归一到同一编号 |
| 8192 词、每轮 2048 条冷负载，展开到结果可见主线程无满 50 ms 长任务 | 8192 词建表与 2048 条匹配全部在 **module Worker** 内完成；主线程仅收编号数组，并按 128 条/批、批间 `setTimeout(0)` 分片渲染 |
| 整次会话脚本正文 ≤ 68 KiB | 四个 `.mjs` 合计实测 13,665 B（≤ 64 KiB，距 68 KiB 硬上限有余量）；数据走 `track.json`，不计脚本正文 |

### 合成数据规则（与题面一致）

- 词库第 i 项：`词` + 十进制 i + 重音；重音同时生成预组 `é` 与组合 `é` 两种形态，共 8192 个逻辑词条。
- 每轮 2048 条，字幕词尾用预组字符 `é`；索引 = `(7937 + j×17 + 轮次偏移) mod 8192`。
- 边界示例：偏移 237 时 j=1 恰好命中最大编号 8191，j=2 回绕到 16。

## 目录结构

```
index.html                 共用入口（内联 CSS，仅引用 player.mjs）
track.json                 合成字幕轨（首句词尾预组 é）
server.mjs                 零依赖 localhost 静态服务（.mjs 正确 MIME、no-store）
src/player.mjs             基础播放器（只读席唯一脚本，3055 B ≤ 4 KiB）
src/proof-core.mjs         词库/索引/归一化/匹配/修订状态机（纯函数，单测与 Worker 共用）
src/proof-worker.mjs       模块 Worker：冷词库构建与逐句匹配离主线程执行
src/proof-panel.mjs        制作席面板：按需加载、背压丢弃、分片渲染
tests/unit/                node:test 单测与同进程冒烟（18 个用例，含 worker_threads 离主线程验证）
tests/browser/             零依赖 CDP 驱动的真实 Chrome 端到端测试（4 个场景）
```

## 运行

要求 Node ≥ 22（用到内置 `WebSocket`、`node:test`），无需 `npm install`。

```bash
npm start                  # 或 node server.mjs，默认 http://127.0.0.1:8123/
```

- 只读观众：浏览器打开 `http://127.0.0.1:8123/`
- 制作席：浏览器打开 `http://127.0.0.1:8123/?mode=studio`，点“展开校对”，
  再点两个修订按钮（A=预组 é/偏移 0，B=组合重音/偏移 337）；也可在控制台用
  `window.subtitleProof.sendRevision(偏移, 'nfc' | 'nfd')` 注入修订。

## 核验

### 1) Node 单测 + 冒烟（无浏览器、无端口监听、无子进程）

```bash
npm test
```

覆盖：词条双形态、索引公式已知值、8191/回绕边界、2048 索引互不重复、四个偏移下
NFC/NFD 命中逐条一致、未命中不塌陷、修订背压状态机、脚本字节预算、静态服务
MIME/`Content-Length`/no-store/404/路径穿越。

### 2) 真实 Chrome 端到端（需要本机 Chrome，自动起一次性 headless 实例）

```bash
npm run test:browser
```

脚本内部把静态应用挂到 `127.0.0.1` 随机端口，通过 CDP 零依赖驱动 Chrome，断言：

1. 只读席首句文本含 `词7937é`、暂停即时生效、脚本合计 ≤ 4096 B 且无 `proof-*` 请求；
2. 制作席同帧连推两次修订后，面板 `renderedSeq` 为最新版、恰好 2048 个编号、
   中间版 dropped=1，编号与公式一致（含 NFD 形态），`PerformanceObserver` 记录的
   ≥50 ms 长任务数为 0，整会话脚本 ≤ 68 KiB，且存在 worker 脚本加载；
3. 偏移 237 边界轮前三条编号为 `[8174, 8191, 16]`；
4. HTTP 层四个脚本的 MIME、`Content-Length` 与实际字节一致，缺失路径返回 404。

> 说明：该命令需要权限放行 Chrome 进程派生；沙箱拦截时可在本机终端直接执行同一命令。

### 3) 手动核验长任务

打开 `/?mode=studio` → DevTools → Performance 录制 → 点“展开校对”并连推两次修订，
主线程不应出现红色长任务（≥50 ms）；Console 可查
`performance.getEntriesByName('proof:open-to-mount')`。
