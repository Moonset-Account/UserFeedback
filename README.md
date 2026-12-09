# 校对标记确认：主校样页 / 副页（原始题面实现）

两页共享同一份 `localStorage`（同源、同浏览器）：

- **主校样页** `index.html`：编辑标记 A、B，点“确认本轮”才发布。
- **副页** `side.html`：只读观察者，只展示**每次确认后 A、B 的最终值**。
- **自动校验页** `tests/browser-check.html`：在真实浏览器里并排驱动上面两页做端到端检查。

全部为静态文件，无第三方依赖、无网络请求，只用合成输入与本机 `127.0.0.1`。

## 题面要点如何落地

| 题面要求 | 实现 |
| --- | --- |
| 一轮里两个标记可能交错改动二三十次 | 编辑只写**内存草稿**，`localStorage` 一次都不写，副页因此收不到任何存储事件 |
| 每次确认后副页只关心 A、B 最终值 | 确认时先按“与上次已确认值的差异”写标记，**最后**写确认结束标记 `proof:confirm`；副页只在确认标记到达时读取存储里的 A、B 并归档 |
| 三轮连续确认、第二轮撤掉 B | 撤掉的值用 `removeItem` 表达，副页收到 `newValue === null`，归档为“缺席” |
| 第三轮从空状态重新录入两项 | 两标记都从缺席变有值，正常写两条 |
| 三轮实际更改事件最多 6 个 | 每轮只写有变化的标记（2 / 1 / 2 = 5 个 ≤ 6），无变化则不写 |
| 确认结束标记不计入 | `proof:confirm` 单独计数，副页表格里“本轮值事件”列只统计 A/B 事件 |

协议细节（键名、归一化、差异计算）在 `assets/core.mjs`；两个页面的逻辑在 `assets/editor-core.mjs` 与 `assets/side-core.mjs`，均不依赖 DOM，可直接在 Node 里测。

## 运行

```bash
# 1) 启动本机静态服务（仅监听 127.0.0.1，无外网）
node tools/serve.mjs 8787
```

然后浏览器打开：

- 主校样页 <http://127.0.0.1:8787/index.html>
- 副页 <http://127.0.0.1:8787/side.html>（与主校样页并排或另开窗口/标签）
- 自动校验 <http://127.0.0.1:8787/tests/browser-check.html>

> 必须通过 HTTP 访问（不要用 `file://`）：ES module 与同源 `localStorage`/`storage` 事件都要求 http 源。两个页面必须同源（同一协议、主机、端口），存储事件才会互达。

## 手工复现题面三轮

1. 主校样页点“填入示例内容”，再反复用“模拟交错改动 2 次”或直接编辑 A/B 二三十次 —— 副页的“已收到值变更事件”计数应保持 0。
2. 点“确认本轮”：副页新增一行，A、B 为当前最终值；值事件 +2，确认标记 +1。
3. 把 B 清空后点“确认本轮”：副页新增一行，B 显示“缺席”；值事件仅 +1。
4. 点“清空草稿”，重新输入 A、B 各一项，再点“确认本轮”：副页新增一行，B 恢复为有值；值事件 +2。
5. 三轮合计值事件 5 个（≤ 6），确认标记单独 3 个。

## 测试

```bash
# 协议层 + 静态服务测试（Node 内置 test runner，无需安装依赖）
node --test tests/unit.test.mjs tests/serve.test.mjs

# 真实浏览器端到端校验（本机 Chrome 无头模式 + 随机端口本机服务）
node --test tests/e2e.mjs
# 或直接运行： node tests/e2e.mjs
```

（`package.json` 里也定义了等价的 `npm test` / `npm run test:unit` / `npm run test:e2e`，但上面列出的 `node --test` 命令是本次实际执行并验证过的入口。）

测试实跑结果（本环境）：

- `tests/unit.test.mjs`：9 项通过
- `tests/serve.test.mjs`：1 项通过（HTTP 提供各页面、404、越界路径 403）
- `tests/e2e.mjs`：17 项检查全部通过（真实 `localStorage`、真实 `StorageEvent`、真实输入框与按钮）

端到端校验覆盖：编辑期零事件、三轮最终值（含第二轮 B 缺席）、值事件合计 ≤ 6、确认标记单独计数、无改动确认零值事件、纯空白按缺席、连续重复确认、特殊字符/换行原样归档（副页按文本渲染）、副页刷新不伪造历史轮次。单元测试另覆盖并发情形：另一窗口已改存储时，确认仍以存储现值为基准算差异。

`node tests/e2e.mjs` 退出码：0 全通过 / 1 有失败 / 2 未找到本机浏览器（此时单元测试仍可跑）。

## 文件

```
index.html              主校样页
side.html               副页
package.json            仅测试脚本，无依赖
assets/core.mjs         存储协议：键名、归一化、差异、确认写入、事件分类
assets/editor-core.mjs  主校样页编辑模型（内存草稿 + 确认）
assets/side-core.mjs    副页归档模型（值事件计数 + 确认时取最终值）
assets/main-page.mjs    主校样页 DOM 接线
assets/side-page.mjs    副页 DOM 接线
assets/browser-check.mjs  浏览器端到端自检脚本
assets/style.css        样式
tests/unit.test.mjs     协议层单元测试
tests/memory-storage.mjs  测试用双窗口共享存储（模拟 storage 事件语义）
tests/serve.test.mjs    静态服务测试
tests/e2e.mjs           无头浏览器端到端校验
tests/browser-check.html  端到端校验页
tools/serve.mjs         本机静态服务
```

## 设计取舍

- **存储事件不等于编辑事件**：副页的“值事件”计数只认 A/B 键；确认标记事件单独统计。因此即使在编辑期频繁改动，副页也只看到每轮最多两条值事件。
- **最后写确认标记**：保证副页在确认事件到达时读到的就是本轮最终状态，不依赖事件到达顺序；即使个别值事件缺失，确认时仍以存储现状归档。
- **缺席用 `removeItem`**：`newValue === null` 明确区分“值为空串”与“键不存在”，副页据此显示“缺席”。
- **副页只读**：不写任何存储；“清空本页列表”只改本页视图，不动共享数据。
