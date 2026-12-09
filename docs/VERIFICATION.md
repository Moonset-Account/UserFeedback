# 核验报告（真实运行记录）

本文件记录在当前工作区实际执行的核验命令与结果。所有数据均来自本机真实运行，原始输出保存在 [`test-run.log`](./test-run.log)，页面渲染截图为 [`walkthrough.png`](./walkthrough.png)。

## 环境

- 操作系统：macOS（Darwin 27.0.0），仅使用 `127.0.0.1` 回环地址。
- Node.js：`v24.15.0`（自带全局 `fetch`、`node:test`）。
- Python：`3.11.6`（README 提供 `python3 -m http.server` 备选，本次自动化未依赖）。
- 浏览器：本机 `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`，以 `--headless=new` 执行真实页面冒烟。
- 依赖：零第三方依赖，未执行任何联网安装。

## 1. 精确字节夹具

`wc -c` 实测五个语言包文件字节数（与清单目标、题面数字一致）：

```
     384 web/i18n/common.fr-CA.js
     768 web/i18n/supplement.fr-CA.js
     512 web/i18n/hall1.fr-CA.js
     512 web/i18n/hall2.fr-CA.js
     600 web/i18n/de/de.main.js
    2776 total
```

法语四包合计 `384 + 768 + 512 + 512 = 2176`，即题面预算上限。每个文件由 `tools/build-packages.mjs` 依据 `web/i18n-package-manifest.mjs` 确定性生成，尾部 ASCII 校准注释使总字节精确等于目标；`fixtures.test.mjs` 逐文件断言磁盘长度、UTF-8 字节长度、脚本注册内容与生成器产物一致性。

## 2. 自动化测试

执行命令（与 `npm test` 相同）：

```bash
node --test test/fixtures.test.mjs test/runtime.test.mjs \
             test/serve-script.test.mjs test/browser-smoke.test.mjs
```

最终结果（摘自 `docs/test-run.log`）：

```
ℹ tests 35
ℹ suites 4
ℹ pass 35
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 8646.383792
```

其中浏览器冒烟实际使用了本机 Chrome（日志第 3 行：`ℹ 使用浏览器：/Applications/Google Chrome.app/.../Google Chrome`），无跳过。

关键性能诊断（同次运行，本地回环 + 极小夹具）：

```
ℹ 30 张展签冷解析（含 4 个包 HTTP 装载与脚本求值）耗时 1.74 ms
ℹ 1500 次厅域分层同步查表耗时 0.74 ms
```

测试内阈值分别为 2000 ms 与 100 ms，余量充足；阈值仅用于防回归，不代表题面要求。

覆盖的断言分组：

1. `fixtures.test.mjs`（17 项）：题面字节数字、5 个包的磁盘/UTF-8 长度、脚本可求值与消息一致、生成器确定性、路由内容前提（h1 主包无 `a`、h2 主包有 `a`、补充包有 `a`、common 有 `c`）。
2. `runtime.test.mjs`（16 项）：入口资源 HTTP 200；四包 `Content-Length`/响应体逐字节相等；首厅 1664 B → 切厅 2176 B 的阶段旅程；24 张交错全路由 + 14 项共享自检；20/24/30 数量边界；在途 Promise 合并与每包一次 HTTP；切厅往返 3 轮不增长；4 种打乱/逆序顺序；2176 相等合格与 2177 超支；旧瀑布建模 3328/3928 B；未知 key/未知展厅；404 错误路径；性能阈值。
3. `serve-script.test.mjs`（1 项）：spawn 真实 `tools/serve.mjs`，验证入口页、JS MIME、384/512/600 字节响应与 404。
4. `browser-smoke.test.mjs`（1 项）：Chrome headless 打开 `http://127.0.0.1:<随机端口>/index.html`，断言渲染后 DOM：`#byte-total` 为 2176、达标徽章文案、德语状态「未请求」、六条法语译文与四个来源包 id 均存在、资源台账恰好 4 行且不含 `de.main`、24 张卡片、自检「全部 14 项检查通过」且无失败项。

## 3. 浏览器实测发现并修复的真实缺陷

首次运行浏览器冒烟时，页面在初始化阶段中断：`app.js` 的 `resetPanels()` 误用 `el(tag, className, text)` 把一个单元格元素节点当作文本参数传入，导致空表行的 `firstChild` 是文本节点，调用 `setAttribute` 抛出 `TypeError`，`runWalk()` 在渲染展签卡片前终止（静态清单与旧瀑布面板因先执行而正常，Node 纯核心测试不加载 `app.js`，因此未暴露）。

修复：改为显式构造 `<tr><td colspan="4">…</td></tr>`，并在 `init()` 为 `runWalk()` 增加兜底，把任何同步/异步异常渲染到页面自检面板。修复后浏览器冒烟通过，截图与 DOM 断言均确认完整走读。这也是保留真实浏览器测试的原因。

## 4. 页面人工核验对照

打开 `http://127.0.0.1:8123/index.html`（`npm run serve` 或 `python3 -m http.server 8123 --directory web`）后，应观察到（与 `docs/walkthrough.png` 一致）：

- 预算条 `2176 / 2176 B`，绿色徽章「✓ 恰好 2176/2176 B，满足上限」；统计 `4/4` 法语包、`24/24` 展签、`4` 次语言包请求、德语「未请求」。
- 资源瀑布台账 4 行：`fr-CA.hall1.main 512 B`、`fr-CA.supplement 768 B`、`fr-CA.common 384 B`、`fr-CA.hall2.main 512 B`，均 `HTTP 200`（顺序随并发完成）。
- 24 张卡片按 `L01 h1/a`、`L02 h2/a`、`L03 h1/b`、`L04 h2/b`、`L05 h1/c`、`L06 h2/c` 循环交错；来源标签分别为「共用补充包 / 本厅主包 / 通用包」，与题面六条路由一一对应。
- 右侧「页面自检」14 项全绿，汇总「全部 14 项检查通过 · 冷走读 2176 / 2176 B（剩余 0 B）」。
- 「旧瀑布策略对比」建模显示旧法语路径 3328 B、含德语 3928 B 均超预算，本实现 2176 B。

## 5. 复现步骤（干净环境）

```bash
cd <workspace>
node tools/build-packages.mjs --check   # 可选：校验夹具字节一致性
npm test                                # 35 项测试；无 Chrome 时浏览器项 skip
npm run serve                           # 然后打开 http://127.0.0.1:8123/index.html
bash scripts/verify.sh                   # 等价的一键核验
```

以上命令均只使用本机 Node/Python 与工作区文件，不触发任何外部网络访问。
