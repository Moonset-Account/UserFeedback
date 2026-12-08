# 八段音量曲线调度器 · 前端核验台

把 **8 段** 等斜率（`linear`）或恒定（`hold`）音量曲线连成一段包络，相邻段之间允许
瞬间跳变。目标是在满足听感正确的前提下，把每声道的 AudioParam 调度事件压到
**单声道每轮 ≤ 24 个**，并用恒幅输入离线渲染、逐采样点核验，最大幅值误差 **0.0001**。

纯原生 HTML/CSS/ES Modules + Web Audio，无构建步骤、无第三方依赖、无网络请求，
全部输入为仓库内合成数据，仅监听 `127.0.0.1` / `localhost`。

## 目录

```
index.html                 浏览器入口：场景/采样率/声道选择、包络绘图、试听、离线核验
app.js
styles.css
src/segments.js            段模型与逐采样参考模型（纯函数，Node 可直接测）
src/scheduler.js           compact / naive 两套调度计划 + 应用到 AudioParam
src/renderer.js            OfflineAudioContext 离线渲染 + 在线试听
src/scenarios.js           5 个合成场景（182 帧 / 195 帧 / 全恒定 / 全线性 / 边界）
tests/index.html           测试页，打开即自动断言
tests/browser-tests.js     真实 Web Audio 渲染断言（逐采样、双声道一致性、边界命中、事件预算）
tests/node-tests.mjs       Node 纯逻辑测试（段模型、调度计划结构、事件数）
tools/headless-check.sh    本机 Chrome 无头一键核验
```

## 运行

### 1. 启动本地静态服务（任选其一）

```bash
python3 -m http.server 8731 --bind 127.0.0.1
# 或
npx --no-install http-server -p 8731 -a 127.0.0.1 .   # 若本机已装 http-server
```

浏览器打开：

- 核验台：<http://127.0.0.1:8731/index.html>
- 自动测试页：<http://127.0.0.1:8731/tests/index.html>

> 必须经 http(s) 提供：ES Module 与 OfflineAudioContext 在 `file://` 下会被浏览器策略拦截。

### 2. Node 纯逻辑测试

```bash
node tests/node-tests.mjs
```

### 3. 无头 Chrome 一键核验（macOS）

```bash
bash tools/headless-check.sh
# 自定义端口： PORT=9000 bash tools/headless-check.sh
```

脚本只访问 `http://127.0.0.1`，退出码 0 表示测试页 `#summary` 为
`ALL TESTS PASSED`，同时 `<title>` 形如 `PASS n/n`。

## 题面要点与实现对照

| 题面条件 | 实现 / 核验位置 |
| --- | --- |
| 8 段等斜率或恒定曲线连成一段，段间允许瞬间跳变 | `src/segments.js` 段模型；跳变 = 相邻段首值不同，段首 `setValueAtTime` |
| 32 点长段双声道样本听感正确，但每声道 182 个事件 | 场景 A（182 帧）；`naive` 模式逐点提交，实测 182 事件/声道 |
| 恒幅输入离线试听，逐采样比较两条声道 | `renderOffline` 用 `ConstantSourceNode(=1)`；测试页双声道逐采样 `===` |
| 跨段首尾、只占 2 个采样点的短段命中原标记 | `assertBoundaries`：段首、2 点段尾帧、跳变两侧显式断言 |
| 最大幅值误差 0.0001 | `MAX_AMPLITUDE_ERROR = 0.0001`，全帧扫描取最大绝对误差 |
| 44.1 kHz 与 48 kHz | 每个场景对两个采样率分别渲染断言 |
| 单声道每轮音量事件 ≤ 24 | compact 计划每段 1 个锚点 + 线性段 1 个尾锚点，8 段最坏 16 ≤ 24 |
| 长段从 32 延长到 45 仍达标 | 场景 B（195 帧，首段 45 帧），同样双采样率/双声道断言 |

### 为什么事件数能从 182 降到 16

- naive（症状）：每个采样点一次 `setValueAtTime`，182 帧 → 182 事件/声道；
  数值其实正确，所以“听起来正确”，但调度记录爆炸。
- compact（达标）：
  - 每个段首一次 `setValueAtTime(value0, start/sr)` —— 恒定段靠它保持，
    与上段值不同即瞬间跳变；
  - 线性且长度 > 1 的段，段尾再一次 `linearRampToValueAtTime(value1, end/sr)`，
    中间帧由 AudioParam 线性插值完成，无需逐点事件。
  - 8 段事件数 = `8 + 线性段数`，最大 16，恒在 24 预算内。

## 测试场景（全部合成、可复现）

- **A**：182 帧，32 点长段 + 两个 2 点短段，linear/hold 混合，多处跳变
- **B**：195 帧，长段延长到 45 点，其余结构与 A 相同
- **C**：182 帧全 hold，段段跳变，含 3 个 2 点短段
- **D**：182 帧全 linear，段间刻意连续，含 2 点斜坡
- **E**：边界场景，首/末 2 点短段、45 点长段、负增益（验证无裁剪假设）

测试页每个场景 × {44100, 48000} × {单声道, 双声道} 均执行：
事件预算、逐采样误差、双声道全等、跨段首尾与短段命中；另含 naive 症状复现
及 compact/naive 渲染等价性比对。

## 边界与限制说明

- 段以**采样帧**而非浮点时间描述，规避 44.1k 下的时间取整歧义；
  AudioParam 时间由 `frame / sampleRate` 推导。
- 误差口径：渲染值与参考模型在同一帧时间点的绝对误差，全帧取 max，阈值 1e-4。
- 在线试听使用峰值 1.0 的 440Hz 正弦作恒幅载波（DC 在声卡上不可闻）；
  离线核验使用严格恒为 1.0 的 `ConstantSourceNode`。
- 本项目只做前端功能与性能（事件数、渲染耗时）验证，不包含任何安全利用、
  过滤绕过或规避类内容。
