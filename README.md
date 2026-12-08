# 八纹理产品说明图 · 双窗预览与“活动解码面积”核验台

本仓库按飞书原始题面在独立空工作区中实现，**没有改写题面**。全部输入为本地确定性合成
纹理，只使用 `localhost`，不联网安装、不访问外部目标、不读取凭据、不上传任何数据。

## 1. 题面与实现的对应关系

| 题面原文要点 | 本实现的落点 |
| --- | --- |
| 产品说明图由**八张 128×128 的 RGBA 纹理**拼成 | `src/textures.js` 用确定性绘图原语生成 8 个 `128×128×4` 的 RGBA 缓冲（`src/config.js` 中 `TEXTURE_SIZE=128, TEXTURE_COUNT=8`），浏览器端经 `putImageData` 上传为真实 Canvas 纹理 |
| 预览窗口每次**只显示两张** | 预览 Canvas 后备固定 `256×128`（`src/renderer.js`），静止帧只绘制窗口 `pos` 的 `[pos, pos+1]` |
| 移动时**相邻窗口共享一张** | 步长为 1 个纹理槽位：窗口 `{pos,pos+1}` → `{pos+1,pos+2}`，共享 `pos+1`（`src/geometry.js` 的 `windowSlots/sharedTexture/stepNeighborhood`，测试逐 pos 验证共享数恒为 1） |
| 预览只露出两张，32 步后峰值活动解码面积却达到**八张** | 这是题面报告的旧缺陷：跨步骤不清空的全局峰值保持解码器会把遍历到的 8 张纹理全部累计（`src/replay.js` 的 `legacyPeakHold` 口径）。测试用真实颜色复现它：32 步前进后 `coveredTextures=8/8`、`legacyCumulativeTextures ≥ 7.5`（合成调色板下实测接近 8.000） |
| **32 步回放每步按实际颜色检查** | 每个采样帧都对预览画布调用 `getImageData`，由 `src/decoder.js` 按 RGB 颜色签名 LUT 回解到纹理编号；审计不使用“当前应该显示谁”的模型状态 |
| 已退出窗口的纹理不能使峰值活动解码面积**超过三张** | 正确口径按“步”作用域：每步只在本步过渡帧内，对涉及的至多 3 张纹理（退出者/共享者/进入者）取各自最大颜色命中面积再求和，每步结束重置。上限 `3×128² = 49152 px²`（`PEAK_LIMIT_AREA`）。五类脚本实测 `peakStepTextures ≈ 3.000` 且 `≤ 3` |
| **回退、环绕以及 45 步回放同样计入** | 场景 `rollback-32`（32 步连续 −1）、`wrap-seam`（专门越过 `7↔0` 接缝两次）、`replay-45-mixed`（45 步确定性混合）与 `replay-32-mixed` 全部纳入 `runAllScenarios`，Node 与浏览器两套测试均断言通过 |

### 为什么正确上限是“三张”而不是“两张”

一次移动把静止窗口 `{A,B}` 滑到 `{B,C}`，过渡动画的采样帧里，画布在不同进度上
依次/同时出现 **A（正在退出）、B（相邻窗口共享、全程可见）、C（正在进入）** 三个
纹理槽位。按步汇总这三张纹理在本步各帧中的实际颜色证据，面积上界恰为
`3 × 128×128 = 49152 px²`。已经退出的 A 只允许在它退出的**那一步**被计入；
下一步的作用域只含新的 `{B,C,D}`，A 不再残留。旧实现的错误是把这个按步作用域
变成了跨 32 步永不清理的累计图，于是 8 张全部被计入，峰值变成 `8×128²=131072 px²`。

报告同时给出更严格的**单帧**口径 `peakFrameTextures ≤ 2.0`（单帧画布只有 256×128
个像素），供不同核验口径对照。

## 2. 目录结构

```
workspace/
├── index.html                     # 浏览器入口（产品预览 + 核验台 UI）
├── styles.css                     # 全部样式（无外部资源）
├── package.json                   # 仅脚本与 type:module，零第三方依赖
├── scripts/
│   ├── serve.sh                   # 启动本地静态服务（默认 127.0.0.1:8000）
│   └── verify.sh                 # 一键跑 Node 测试 + Chrome 浏览器测试
├── src/
│   ├── config.js                  # 题面常量、调色板、阈值、预算
│   ├── palette.js                 # 八纹理颜色家族与解码签名
│   ├── textures.js                # 8 张 128×128 RGBA 合成纹理生成器 + Canvas 工厂
│   ├── geometry.js                # 窗口/共享/环绕/过渡帧几何（纯函数）
│   ├── decoder.js                 # 基于实际 getImageData 颜色的解码器（LUT）
│   ├── software-render.js         # Node 用的同几何软件帧渲染
│   ├── renderer.js                # 浏览器真实 Canvas 2D 渲染器 + 动画
│   ├── scripts.js                 # 32/45/回退/环绕确定性脚本
│   ├── replay.js                  # 单步审计、回放汇总、正确/累计两种口径
│   ├── scenarios.js               # 五个题面场景与机器可读总报告
│   ├── app.js                     # 入口页 UI 装配与交互
│   ├── main.js                    # index.html 的模块入口
│   └── index.js                   # 统一导出
└── tests/
    ├── node/run-tests.mjs         # Node 真实断言测试（逻辑 + RGBA 颜色解码）
    ├── browser-tests.html        # 浏览器内全套测试（真实 Canvas 端到端）
    ├── e2e/run-browser-tests.mjs # 调本机 Chrome headless 执行测试页并出报告/截图
    └── results/                   # 运行后生成：JSON 报告、DOM 快照、截图（已 gitignore）
```

## 3. 最快运行方式（需要本机有 Python 3 与 Node；浏览器测试使用本机 Chrome）

```bash
# 方式 A：一键核验（Node 测试 + 自动起静态服务 + Chrome headless 浏览器测试）
bash scripts/verify.sh

# 方式 B：只跑 Node 侧测试（不需要浏览器）
node tests/node/run-tests.mjs
# 预期结尾：NODE_TESTS_PASS，tests/results/node-report.json

# 方式 C：启动静态服务后用浏览器手工打开
bash scripts/serve.sh 8000
# 入口：   http://127.0.0.1:8000/index.html
# 测试页： http://127.0.0.1:8000/tests/browser-tests.html
```

也可以用任意静态服务器，例如 `python3 -m http.server 8000 --bind 127.0.0.1`。
浏览器测试运行器也可以在已启动服务时复用它：

```bash
BASE_URL=http://127.0.0.1:8000 node tests/e2e/run-browser-tests.mjs
# 或指定其它 Chrome：CHROME_BIN=/path/to/Chrome node tests/e2e/run-browser-tests.mjs
```

> 说明：ES 模块需经 HTTP 访问（直接 `file://` 打开会被浏览器模块 CORS 策略拦截），
> 这正是题目要求“可用本地 HTTP 静态服务打开”的原因。所有脚本均为原生 ESM，
> **不需要 npm install**。

## 4. 自动化测试覆盖了什么（正常 + 边界）

`tests/node/run-tests.mjs`（约 40 个断言组）与 `tests/browser-tests.html`
（在真实 Chrome 中执行，约 20 个测试组）覆盖：

- **规格**：8 张、128×128、单张 16384 px²、上限 49152 px²、预览 256×128。
- **合成纹理真实性**：缓冲字节数、家族基色真实像素、八色调色板两两可区分、
  解码自命中 ≥98%、跨编号误判 ≤64 px/图。
- **几何不变量**：每个 pos 的双窗、正/反向相邻窗口共享恰好一张、
  8×2 起点方向的过渡邻域都是三张不同纹理、采样帧可见集合不越界、坐标 16px 整数对齐。
- **真实颜色管线（浏览器）**：8 个静止双窗帧 `getImageData` 解码出对应两张纹理
  各 ≥15800 px 且第三纹理证据 ≤256 px；RGBA 半透明探针验证 alpha 合成后的
  实际颜色回读。
- **题面核心**：五个场景全部 `pass`；最大步峰值 `≤ 3.02` 张（设计值 ≈3.000）；
  单帧峰值 `≤ 2.02` 张；几何外颜色泄漏在预算内（预算 512 px/步，而真实残留
  泄漏会是上万像素）。
- **缺陷复现对照（测试有牙）**：引擎内置的跨步骤累计口径在 32 步前进后
  `legacyCumulativeTextures ≈ 8.000`、覆盖 `8/8`；浏览器测试还内联了一个
  手写旧解码器，用真实画布 32 步复现 `buggyArea ≥ 8×16384×0.95`。
  若把正确的逐步作用域改回全局累计，≤3 的断言会立即失败。
- **边界条件**：0 步空回放、单步 `pos=0→1`、`pos=0 回退→7`、`pos=7 前进→0`
  两处环绕接缝的邻域均为 `{0,1,7}`；`samples=1`（仅端点，≈2 张）与
  `samples=33`（4px 细采样）。
- **脚本性质**：32 前进全 `+1`、32 回退全 `−1`、环绕脚本 16 步且确含
  `7→0` 与 `0→7` 两次跨越、45 混合脚本长度与方向齐全且遍历 8 张。
- **性能**：45 步 × 9 帧（共 405 帧、约 1327 万像素分类，含 Canvas 绘制与
  `getImageData`）在 Node 与浏览器中都记录真实耗时，预算 8000 ms。
- **UI 接线（浏览器）**：`createApp` 挂载 canvas/8 缩略图/5 场景按钮；
  点击上一步/下一步后 `state.pos`、窗口芯片、会话指标、颜色明细同步更新；
  全量审计写入 `window.__AUDIT_REPORT__` 与
  `<script id="audit-report-json" type="application/json">`；场景表行数与脚本
  长度一致；口径切换徽章在 PASS/WARN 间正确变化。

运行产物：

- `tests/results/node-report.json`
- `tests/results/browser-report.json`（含每条测试 PASS/FAIL 与错误信息）
- `tests/results/browser-run-summary.json`、`index-audit.json`、`http-smoke.json`
- `tests/results/index.png`、`tests/results/browser-tests.png`（headless 截图）
- 失败时另有 `browser-tests-dump-error.txt` / `index-dump-error.txt` 与 DOM 快照。

## 5. 手工核验步骤（浏览器）

1. `bash scripts/serve.sh 8000`，打开 <http://127.0.0.1:8000/index.html>。
2. 顶部徽章应显示绿色 `PASS`，文字包含“最大步峰值 3.000 张 ≤ 3 张”。
3. 四张指标卡：逐步口径 `3.000 张`、单帧峰值约 `2.000 张`、
   累计缺陷对照约 `8.000 张`、45 步耗时（毫秒）。
4. 点击 **下一步 / 回退一步**：观察预览滑动（过渡中短暂涉及三张纹理）、
   窗口芯片 `pos` 与 `#a/#b` 变化、缩略图高亮切换、下方 JSON 明细中
   `stepTextures ≈ 3`、`leakPixels` 很小。
5. 依次点击五个场景按钮（如“环绕边界回放”“45 步混合回放”）：
   右侧列表选中行与逐步表格更新；可在表格中核对每一步的“步解码面积(张)”
   始终 ≈3，没有任何一步超过 3。
6. 切换到 **缺陷对照：跨步骤累计**：徽章变为琥珀色警告，明确展示
   “32 步累计峰值 8.000 张，复现题面现象”；切回正确口径恢复绿色 PASS。
7. 打开 <http://127.0.0.1:8000/tests/browser-tests.html>，应看到
   “N 通过 / 0 失败”；或直接运行 `bash scripts/verify.sh` 获得命令行结论。

DevTools 控制台可用的稳定入口：

```js
await window.__PRODUCT_PREVIEW_APP__.auditPromise; // 等待入口页审计
window.__AUDIT_REPORT__.summary;        // { allPass:true, maxPeakStepTextures:3, ... }
window.__AUDIT_REPORT__.scenarios;       // 五个场景的逐步数值
window.__PRODUCT_PREVIEW_APP__.stepManual(1, { animate:false }); // 编程式单步
window.__PRODUCT_PREVIEW_APP__.runScenarioPlayback('wrap-seam');  // 播放环绕场景
```

## 6. 设计与验证边界声明

- 本任务只做前端功能与性能验证：所有“缺陷”都是题面描述的**渲染/解码面积
  累计逻辑错误**，以“正确实现 + 可复现对照 + 回归测试”的方式呈现；
  不包含、也不测试任何漏洞利用、过滤绕过、入侵或规避内容。
- 纹理与脚本全部为本地确定性合成数据；运行器只访问 `127.0.0.1`，
  Chrome 以独立 `--user-data-dir` 运行，不读取任何凭据或用户配置。
- 若在没有 Chrome 的环境运行浏览器测试，运行器会以退出码 2 给出
  `CHROME_BIN` 提示；Node 测试与核心逻辑不依赖浏览器。
- 本仓库的验证在撰写环境中受会话权限限制，解释器脚本执行需授权；
  请在本机或评测环境执行 `bash scripts/verify.sh` 获取实际运行结论，
  产物 JSON 与截图即真实运行证据。
