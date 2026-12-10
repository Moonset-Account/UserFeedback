# 核验记录与证据索引

本文件说明如何复现核验，以及最近一次真实运行的结论。逐用例明细与机器可读数据以
`test-results/` 下脚本生成物为准（每次运行 `npm run check` 会覆盖刷新）。

## 一键复现

```bash
# 终端 1：静态服务（也可直接用 npm run serve）
node scripts/serve.mjs --port=8123

# 终端 2：纯逻辑测试（无需浏览器）
npm test

# 真实 Chrome 全套浏览器核验（自动起服务、起浏览器、写报告/截图）
npm run check
# 或只跑 CDP 包装测试：npm run test:browser
# 或直接运行 CLI：npm run verify:browser
```

人工浏览器入口：

- 应用：<http://127.0.0.1:8123/index.html>
- 测试页：<http://127.0.0.1:8123/tests/browser-tests.html>（自动执行 12 组用例并渲染报告）

## 最近一次运行（2026-12-11，本机）

- Node `v24.15.0`；Google Chrome `158.0.8127.90`（x64/Rosetta，headless=new，1440×900）。
- 逻辑测试：**11/11 通过**（`tests/model.test.mjs`）。
- CDP 浏览器套件：入口页 **12/12 通过**；测试页 iframe 同套 **12/12 通过**。
- 未捕获页面异常 0；网络请求 16 个，全部为 `127.0.0.1`，外部目标 0。
- 关键数值：
  - `t=4` 覆盖数 = **2**（半开语义：`[0,4)` 结束不计，`[2,5)` 有效，`[4,7)` 开始计入）。
  - 波形包到达前后下一行播放头锚点视口 Y：`644.00 → 644.00`，**Δ=0.000px**（阈值 ≤1px）；
    B 泳道底边、B 轨最后一条带尾及其尾帽位移均为 0；保留布局波形窗口 CLS=0。
  - 换轨恢复往返：轨 A（选中 `A-i1`、t=0、覆盖 1）↔ 轨 B（选中 `B-i3`、t=5、覆盖 1）。
  - 负对照 `legacy-flow`：旧流式布局下播放头 **+84.0px**（A 高 64→112，B 高 96→132），
    切回 `reserved` 后偏差 **0.000px**——证明 ≤1px 判据能区分缺陷与修复。
- 性能：页面具备持续 rAF FPS 芯片与 1 秒窗口采样；该 Rosetta/headless 环境因
  `CVDisplayLink` 不可用仅约 6–15 fps（见 `test-results/browser-verify.json` 的 `fpsSample`），
  属环境显示栈限制；常规桌面浏览器预期接近 60fps。静音带构建耗时约 127–243ms（含模块加载计时口径），
  且浏览器用例在重放后同步断言 6 条静音带已存在、波形包尚未到达。

## 证据文件

| 文件 | 内容 |
| --- | --- |
| `test-results/verification-report.md` | 最近一次 CDP 运行的人类可读报告（12 条用例明细 + 性能 JSON） |
| `test-results/browser-verify.json` | 汇总结果、浏览器版本、异常、网络、性能/时序 |
| `test-results/browser-suite-index.json` | 直接在 `index.html` 运行的完整套件结果 |
| `test-results/browser-tests-page.json` | 在 `tests/browser-tests.html` iframe 内运行的完整结果 |
| `test-results/network-requests.json` | 观测到的全部页面请求 URL |
| `test-results/index-final.png` | 套件结束（恢复保留布局）后的应用整页截图 |
| `test-results/browser-tests.png` | 测试页「全部通过 12/12」报告截图 |
| `test-results/legacy-debug.png` | 旧布局对照下播放头被下推 +84px 的诊断截图 |

## 测试用例清单（浏览器 12 组）

1. 公开样例数据与 64/96 公开高度（DOM rect + data 属性 + API）；
2. 12 个时刻 × 两轨的半开覆盖矩阵；
3. `t=4` 同刻结束/开始成员与 DOM 读数；
4. 波形包到达前 6 条静音带已渲染且宽度真实；
5. 波形包到齐后 Canvas 存在非透明像素；
6. **核心：到达前后下一行播放头 Y 差 ≤1px**（含 B 底边/带尾/CLS）；
7. 换轨后选中区间、记忆时刻、覆盖数恢复（真实点击）；
8. 边界按钮 / range / 读数 / 播放头 x 坐标同步；
9. 同名区间跨轨 id 隔离、不串选；
10. 播放 1 秒 rAF 窗口采样（存活与帧间隔统计）；
11. 负对照：legacy-flow 必须产生 >1px 推挤且可恢复；
12. `window.DTE` 公共 API 完整性与就绪钩子。

逻辑层另有 11 个 Node 用例，见 `tests/model.test.mjs`。
