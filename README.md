# 仪表连续读数回放台（飞书题面实现）

按 `PROBLEM.md` 中逐字保留的原始题面实现的纯前端页面 + 真实测试。零第三方依赖、零联网安装；
所有数据都是本地确定性合成输入，只使用 `localhost` / `127.0.0.1`。

## 题面要求与实现对照

| 题面要求 | 实现位置 / 核验方式 |
| --- | --- |
| 每次只接受上一序号之后的连续读数 | `src/tracker.js` 的 `IngestTracker`：同代内仅接受 `seq === lastSeq + 1`；重复 / 回退 / 跳号分别拒绝且不推进游标 |
| 32 次更新各带刚出现的读数 | `src/scenario.js` `generateScenario(PRESET_32)`：32 个更新，每帧恰 1 条 16 B 新读数 |
| 半程设备重新编号，旧一代尾数不能混入新一代 | 第 17 个更新为 `G2 seq=1`，触发换号：G1（1–16）封存为独立档案，当前代切到 G2（1–16）；换号后迟到的 G1 帧按 `stale-generation` 拒绝 |
| 每个更新点显示当前代的完整序列 | `index.html` 主表 + `src/ui.js` `renderCurrentSequence`：每个更新点用当前代全部已接受读数整体重绘（播放 / 单步均如此） |
| 每条读数 16 字节 | `src/codec.js`：固定 16 B 帧（gen u16 + seq u32 + tick u32 + value f32 + CRC16 u16，小端），`encodeReading` 恒返回 16 字节 |
| 无丢包回放总传输 = 新增读数总量 | `WireMeter` 统计实际帧字节；32 场景终态 `wireBytes === acceptedBytes === 512`，测试 `ACCOUNT-32` / `SCENARIO-32` 断言 |
| 45 次更新不随历史长度放大 | 45 场景（22+23 切分）增量总量 `45×16 = 720 B`，且每个增量帧恒为 16 B；参数化测试覆盖 N=1…1000 |
| 32 次回放页面共收到 4352 B，新增仅 512 B | 内置“全序列快照”旧传输模型 `buildSnapshotFrames` 精确复现 `4352 = 16×[(1+…+16)+(1+…+16)] = 16×272`；页面对比卡与 SVG 曲线图同时展示 512 / 4352；回归测试把 4352 B 快照帧灌入严格接收核心，断言仅 32 条新读数被接受、240 条重发记录被拒 |

## 快速开始（本地 HTTP 静态服务）

在本目录下任选一种方式启动静态服务（ES 模块需要 HTTP，不要直接用 `file://` 打开）：

```bash
# 方式 A：Python 3（本机已有 Python 3.11）
python3 -m http.server 8000 --bind 127.0.0.1

# 方式 B：Node（本仓库 package.json 已配好脚本）
npm run serve
```

然后用浏览器打开：

- **仪表页面（主入口）**：<http://localhost:8000/index.html>（或 <http://localhost:8000/>）
- **浏览器测试页**：<http://localhost:8000/tests.html>

页面功能：

- 场景下拉：**题面 32 次（16+16 换号）**、**扩展 45 次（22+23）**、**边界条件演练（18 步脚本）**、自定义 N（1–200）。
- 控制：播放 / 暂停 / 继续、单步、重置、0.5×–8× 速度；支持 `?autoplay=1` 打开即自动播放。
- 实时指标：实际接收字节、接受读数条数与折合字节、拒绝记录数与原因分布。
- 主表：当前代完整序列（序号 / 代际 / tick / 测量值 / 16 字节十六进制帧 / 连续校验），最新行高亮。
- 代际档案：G1、G2 各一张独立完整序列表，直观证明两代不混。
- 更新事件日志（含换号标记、边界脚本“预期一致”标记）与拒绝明细表。
- 不变量核验条：序号连续、代内代号一致、主表仅含当前代、字节守恒 / 口径差额。
- 传输核验图：累计字节与单更新载荷两张 SVG 折线图，叠加增量（绿）与全序列快照（橙虚线），标注换号点。

## 测试与核验

### 1. 命令行测试（Node ≥ 16，零依赖）

```bash
npm test
# 等价于：node tests/run-tests.js
```

退出码为 0 表示全部通过；非 0 表示有失败并打印错误栈。套件共 **30 条**（`cases.js` 21 条核心 + `dom-cases.js` 9 条 DOM，浏览器页一次跑完），分组：

- `CODEC-*`：16 字节帧往返、CRC-16 篡改识别、短帧处理。
- `SCENARIO-32` / `GENERATION-01` / `DISPLAY-01`：题面 32 次正常回放、换号结构、**逐更新点**当前代前缀断言。
- `ACCOUNT-32` / `ACCOUNT-45` / `SCALE` / `METER`：512 / 4352、720 / 8464、N=1…1000 线性不变量、计量器。
- `BOUNDARY` + `RULE-*`：18 步边界脚本全量预期比对，以及重复、跳号、补齐、回退、旧代迟到、坏长度、批量帧、坏起点等单规则。
- `REGRESSION`：4352 B 快照洪泛灌入严格页面后的拒绝分布（重复 30 + 回退 210 = 240）。
- `INVARIANT` / `SCALE-CORE`：结构不变量与 20,000 条规模正确性。

### 2. 性能 / 规模自检

```bash
npm run perf
# 等价于：node scripts/perf.js
```

对 1,000 / 10,000 / 100,000 条读数测量接收路径吞吐与每条微秒数，并断言 100,000 更新增量总传输恰为 1,600,000 B、每帧 16 B（传输 O(新增)，与历史长度无关）。脚本只打印本机实测值，不做跨机器阈值承诺。

### 3. 浏览器内真实测试（含 DOM 集成）

打开 <http://localhost:8000/tests.html>，页面会运行与 Node 完全相同的 `tests/cases.js`，
并额外运行 `tests/dom-cases.js`（在真实文档中渲染表格 / 日志 / 图表并断言行数、文本、SVG、标记）。
顶部徽章显示 `全部通过 · N/N`；无头核验时该元素带 `data-all-pass="true"`。

### 4. 一键核验脚本

```bash
bash scripts/verify.sh
```

依次执行：Node 测试 → 性能自检 → 启动 `127.0.0.1:8123` 静态服务并对全部 18 个入口/模块做 HTTP 200 冒烟与内容标记检查
→ 若本机存在 Chrome/Edge/Chromium，则用 `--headless --dump-dom` 运行 `tests.html` 并检查 `data-all-pass="true"`。
脚本结束自动关闭静态服务；可用 `VERIFY_PORT=xxxx bash scripts/verify.sh` 改端口。

## 预期核验数字（合成场景，确定性）

| 场景 | 正确增量传输 | 全序列快照（旧做法，仅对照） | 说明 |
| --- | ---: | ---: | --- |
| 题面 32 次（16 + 16） | **512 B** = 32×16 | **4352 B** = 16×(136+136) = 16×272 | 题面给出的异常接收量；多传 3840 B |
| 扩展 45 次（22 + 23） | **720 B** = 45×16 | **8464 B** = 16×(253+276) = 16×529 | 单更新载荷恒 16 B，不随历史放大 |
| 边界脚本 18 步 | 接受 11 条 = 176 B 新读数 | 链路实发 **303 B** | 含 32 B 批量帧与 15 B 非法帧；8 条拒绝覆盖 7 类原因码 |
| 20,000 条规模用例 | 320,000 B | — | 全部连续接受，不变量成立 |
| 100,000 更新性能脚本 | 1,600,000 B | — | 50,000+50,000 换号；吞吐见本机输出 |

边界脚本 18 步的预期轨迹：G1 seq1→2 接受；seq2 重复拒绝；seq4 跳号拒绝；seq3 补齐；seq5 接受
（G1=1–5）；G2 seq1 换号；迟到 G1 seq6 拒绝（stale-generation）；G2 seq2 接受；seq4 跳号拒绝；seq3 补齐；
CRC 损坏帧拒绝；批量 [seq4, seq5] 双接受；seq6 接受；15 B 坏长度整帧拒绝；G3 seq2 坏起点拒绝；
G2 seq7 接受；G2 seq5 回退拒绝。终态当前代 G2 = 1–7，旧代 G1 = 1–5 封存。

## 目录结构

```
.
├── index.html            # 仪表页面入口（HTTP 静态服务打开）
├── tests.html             # 浏览器测试页入口
├── styles.css             # 全部样式（含测试页）
├── PROBLEM.md             # 飞书原始题面逐字留存 + 数字拆解
├── README.md              # 本文件
├── package.json           # npm scripts（test / perf / serve / verify）
├── src/
│   ├── codec.js           # 16 B 读数帧 + CRC-16/CCITT-FALSE（同构）
│   ├── meter.js           # 实际接收字节计量 + 格式化
│   ├── scenario.js        # 确定性 32/45/自定义场景 + 增量/快照帧 + 曲线
│   ├── tracker.js         # 严格连续序号 + 代际换号隔离 + 不变量检查
│   ├── boundary.js        # 18 步边界脚本（UI 与测试共用）
│   ├── replay.js          # 回放控制器（步进/播放/暂停/倍速）
│   ├── ui.js              # DOM 渲染与 SVG 对比图
│   └── app.js             # 页面启动与控件绑定；暴露 window.InstrumentDashboard
├── tests/
│   ├── harness.js        # 零依赖微型测试框架
│   ├── cases.js          # 核心用例（Node 与浏览器共用）
│   ├── dom-cases.js      # 浏览器 DOM 集成用例
│   ├── run-tests.js      # Node 入口（退出码语义）
│   └── browser-entry.js  # tests.html 入口
└── scripts/
    ├── perf.js           # 性能/规模自检
    └── verify.sh          # 一键核验（测试 + 性能 + HTTP 冒烟 + 可选无头浏览器）
```

## 供自动化核验的页面 API

页面加载后在控制台或无头脚本中可使用（仅本页）：

```js
window.InstrumentDashboard.load('preset-32'); // 或 'preset-45' | 'boundary' | 'custom'
window.InstrumentDashboard.step();            // 前进一个更新点（同步渲染）
window.InstrumentDashboard.play();            // 播放
window.InstrumentDashboard.pause();
window.InstrumentDashboard.reset();
window.InstrumentDashboard.getState();        // 代际/序列/拒绝的可序列化快照
window.InstrumentDashboard.getMetrics();      // { cursor, total, wireBytes, accepted, acceptedBytes, rejections, finished, entries }
```

## 范围与安全说明

- 仅实现前端功能与性能验证：输入为内置合成数据，传输模型在本地函数间进行，不连接任何外部目标、不安装依赖、不读取凭据、不上传数据。
- 对异常输入只做**接收侧校验与拒绝留痕**（长度、CRC、序号连续性、代际归属），不包含也不测试任何漏洞利用、过滤绕过、入侵或规避内容。
- 页面不使用任何外部 CDN / 字体 / 脚本，离线可运行（通过本地静态服务）。
