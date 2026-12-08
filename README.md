# 草稿分段投递 · 本地预览端（飞书题面前端实现）

浏览器把草稿正文按 **每段 48 字节** 分段发送给本地预览端的纯前端实现，覆盖题面全部硬约束：

- 32 段样本（32 × 48 = **1536 B**）逐段拼回原文，字节级一致；
- 复现事故线路朴素重传的 **1824 B** 额外正文（= 38 × 48；70 帧 vs 32 帧）；
- 接收端确认若干段后断连，恢复时按 ACK/检查点**逐段补齐**，不重发已确认段；
- 段以 `(versionId, index)` 命名空间隔离，**上一版同序段不会用于新版**；
- 两版各 32 段、各中断一次：成功传输正文合计 **3072 B = 2 份原文**（断言取等号）；
- **45 段回放**（2160 B，含中断标记、乱序/重复/损坏对抗）仍完整还原。

零依赖、零构建、零网络请求；仅用人工合成输入与 `localhost`。Node ≥ 16 即可跑命令行测试；浏览器用任意现代浏览器 + 任意静态服务器打开。

---

## 一、浏览器入口（本地 HTTP 静态服务）

在本目录（`workspace/`）下任选一种：

```bash
# 方式 A：Python 标准库（本机已有 Python 3.11）
python3 -m http.server 8123

# 方式 B：仓库自带脚本（用 bash 显式执行，不依赖可执行位）
bash serve.sh 8123
```

然后打开：

- **工作台入口**：<http://localhost:8123/>
- **浏览器内验收测试页**：<http://localhost:8123/tests/browser-tests.html>

> 不要直接双击 `index.html` 用 `file://` 打开：页面使用 ES 模块，浏览器会因本地文件 CORS 限制拒绝加载；经 HTTP 静态服务打开即可。

工作台操作：

1. 左列选择样本 A（32 段题面样本）/ 样本 B（第二版不同正文）/ 45 段样本，或直接编辑正文。
2. 设置“中断点”（默认确认 12 段后断开），点击「发送并在中断点断开」：中段图实时变色，中断后出现红色横幅，点击「恢复 · 检查点逐段续传」观察只补缺失段。
3. 点击「回放事故线路（朴素重传 +1824 B）」观看 70 帧朴素重传（其中 38 帧为重复）与精确的 1824 B 多传核算，并给出检查点策略的 32 帧对照。
4. 点击「两版本各中断一次验收」自动跑完 v1（中断@12）与 v2（中断@27），右栏可切换两个版本的拼回正文，左下“验收核算”给出 3072 B 预算结论。
5. 「45 段回放」播放录制事件流（20 帧 → 中断标记 → 25 帧）；「1 MiB 性能自测」给出本机耗时与吞吐。

## 二、真实测试

### 1. 命令行全套验收（21 个用例，含正常 / 边界 / 反例 / 性能）

```bash
node tests/run-tests.mjs
# 或
npm test
```

退出码 `0` 表示全部通过；失败时退出码 `1` 并打印失败用例与断言详情。末尾打印 `ALL_TESTS_PASSED` 与性能记录。

样本宽度自检（可选）：

```bash
node scripts/check-samples.mjs      # 或 npm run check:samples
```

### 2. 浏览器内同一套测试 + 入口冒烟

打开 <http://localhost:8123/tests/browser-tests.html>：

- 页面运行与 Node 完全相同的 `tests/suite.js`（21 组断言）；
- 随后在隐藏 iframe 中真实加载 `../index.html`，断言初始渲染 32 个段位格、指标为 1536 B，并调用页面暴露的 `window.__draftApp.api` 核验四大场景；
- 页面底部出现 `BROWSER_TESTS_PASS · 共 N 项检查全部通过`，`<title>` 变为 `BROWSER_TESTS_PASS`，并带有 `data-pass / data-fail` 标记供脚本抓取。

### 3. 无头 Chrome 一键核验（本机已装 Google Chrome 时）

```bash
bash tools/browser-check.sh
# 可选：PORT=8200 CHROME_BIN=/path/to/Chrome bash tools/browser-check.sh
```

脚本会：启动 `python3 -m http.server` → 用本机 Chrome 无头模式 `--dump-dom` 加载测试页 → 抓取 `BROWSER_TESTS_PASS` 与 `data-fail="0"` → 输出 `BROWSER_CHECK_PASS` 并以退出码表达结果；同时把首页截图写到 `/tmp/draft-preview-index.png`。

### 4. 静态服务本身的核验

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8123/index.html        # 期望 200
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8123/src/app.js       # 期望 200
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:8123/tests/browser-tests.html
```

## 三、测试覆盖清单

| 分组 | 用例 |
| --- | --- |
| 常量口径 | 48 / 32 / 1536 / 1824=38×48 / 45 / 2160 / 3072 |
| 正常拼回 | 样本 A、样本 B 各 32 个满段字节级+文本级还原；45 段样本宽度 |
| 边界条件 | 空草稿；47/48/49 字节 ASCII；16/17 汉字；12/13 emoji；中英混排跨 48 字节边界 |
| 接收协议 | 重复帧去重；冲突重复不覆盖；坏校验和拒绝 + 重发；乱序排序；畸形帧；版本间同序号隔离 |
| 事故基线 | 朴素策略 [20,38] 脚本：70 帧 / 3360 B / 多传 **1824 B** / 38 重复 / 唯一 1536 / 拼回正确 |
| 断点续传 | 中断@12（补 20）、@27（补 5）、双中断 [20,26]（三段链路仍 32 帧、零增量）；第 3 段损坏 NAK 重发 |
| 两版本预算 | v1@12 + v2@27：总唯一正文=总线路=**3072 B**，`≤` 预算且取等，两版文本各自正确 |
| 反例对照 | `LegacyIndexOnlyReceiver`（仅按序号缓存）下 v2 零发送并被 v1 同序段污染成 A —— 证明版本命名空间是必要的 |
| 45 段回放 | 录制日志 45 帧+1 中断标记；检查点会话@20；乱序+5 重复+2 损坏对抗回放后还原 |
| 浏览器入口 | iframe 加载 `index.html`、初始 32 格、1536 指标、`__draftApp.api` 四场景 |
| 性能 | 1,080,000 B / 22,500 段全链路 < 5000 ms（本机实测值打印在测试输出与页面性能卡） |

## 四、代码地图

```
workspace/
├── index.html                  # 浏览器入口（工作台）
├── styles.css                  # 全部样式（系统字体，无外部资源）
├── serve.sh                    # 本地静态服务快捷脚本
├── package.json                # 仅脚本与 type:module，无依赖
├── PROBLEM.md                  # 题面原文 + 数字→断言映射
├── README.md                   # 本文件
├── src/
│   ├── protocol.js             # 48B 切分、FNV-1a、段帧、PreviewReceiver（版本命名空间/检查点/拼回）
│   ├── samples.js              # 合成样本 A/B（32×48）、45 段、边界输入
│   ├── sim.js                  # SimLink 故障脚本、TransferDriver（checkpoint / naive-restart）、场景编排
│   └── app.js                  # 工作台 DOM 交互、动画、对外 __draftApp.api
├── tests/
│   ├── harness.js              # 零依赖微型测试框架/断言（Node 与浏览器共用）
│   ├── suite.js                # 21 组验收用例（共享）
│   ├── run-tests.mjs           # Node 入口
│   ├── browser-tests.html      # 浏览器测试页
│   └── browser-tests.js        # 浏览器运行器 + index.html iframe 冒烟
├── scripts/
│   └── check-samples.mjs       # 样本块宽/字节总量自检
└── tools/
    └── browser-check.sh        # 无头 Chrome 一键核验
```

## 五、协议与核算口径（实现要点）

1. **分段**：草稿先经 `TextEncoder` 编码为 UTF-8 字节，按 48 字节定长切块；末段可短于 48。多字节字符允许跨段——接收端按序号拼接**全部字节**后一次性 `TextDecoder` 解码，故无损。题面三个主样本均构造为字符边界对齐（每块 16 个汉字 = 48 B）。
2. **段帧**：`{v: versionId, i: index, n: total, len, cksum: FNV-1a(payload), data}`。校验和只用于发现线路损坏；坏帧返回 `BAD_CHECKSUM` 且不入库存，发送方游标不前进、重发同序段。
3. **确认与恢复**：模拟链路在“第 N 次成功 ACK 事件”后断开（断点发生在接收端已确认、发送方已收到 ACK 之后）。恢复时发送方调用 `receiver.checkpoint(versionId)` 取得已收/缺失位图，从首个缺失段开始；停止-等待模型下每个唯一段正文在正式链路中只上线一次。
4. **版本隔离**：接收端内部是 `Map<versionId, Map<index, chunk>>`；同一 `versionId` 重复段去重且不覆盖（内容冲突会标记 `CONFLICTING_DUPLICATE`）；不同版本的同序号段互不可见。
5. **预算记账**：`wireBodyBytes` 统计所有实际上线帧载荷（含重发/重复），`uniqueAcceptedBodyBytes` 统计接收端首次入库的唯一正文。两版本验收的干净脚本中两者都等于 3072 B；事故基线中线路值为 3360 B 而唯一值仍为 1536 B，差值正是题面 1824 B。

## 六、核验记录与预期输出

本工作区在构建会话中，命令执行权限被环境策略拦截（`node <脚本>`、`chrome`、`chmod` 等均返回 “This command requires approval”，仅 `node --version`、`node --check`、`git show/log/status` 等只读命令可运行），因此构建者未能在该会话内抓到测试进程的真实 stdout。为避免编造结果，此处只记录**可由核验者一条命令复现的预期**与构建期完成的静态核验：

- 构建期静态核验：逐文件重读并手工追踪了 21 个用例的状态机数值（70 帧/3360 B/+1824 B、12+20、27+5、20+6+6、33 帧损坏重发、3072 预算、45/2160 与对抗回放）；逐字符审计了 89 个对齐样本块均为 16 个汉字（=48 UTF-8 字节），并修正了审计中发现的 1 个 15 字符尾块、旧接收端反例的检查点缺陷、以及 UI 事件漏应用三个问题。
- 核验者执行 `node tests/run-tests.mjs` 的预期末段：

```
----------------------------------------------------------------
 结果：21/21 通过，总耗时 …ms
----------------------------------------------------------------
ALL_TESTS_PASSED
```

  进程退出码为 `0`；任一断言失败时退出码为 `1` 并打印 `FAIL <用例名>` 与断言堆栈。性能用例会额外打印 `[perf] 1,080,000 B 中文草稿 / 22,500 段：… ms，约 … MiB/s（阈值 5000 ms）`（360,000 汉字 ÷ 48 = 22,500 段）。

- `node scripts/check-samples.mjs` 预期末行 `SAMPLE_CHECK_OK`、退出码 `0`（A/B 各 32 块、R45 共 45 块，每块 chars=16/bytes=48）。
- `bash tools/browser-check.sh` 预期输出 `[browser-check] BROWSER_CHECK_PASS` 与 `data-pass="29" data-fail="0"`（21 共享用例 + 8 项入口冒烟；数量随套件增减以页面标记为准），并生成 `/tmp/draft-preview-index.png` 首页截图。
- 浏览器手动打开 <http://localhost:8123/tests/browser-tests.html>，预期底部绿色 `BROWSER_TESTS_PASS · 共 29 项检查全部通过`，`<title>` 为 `BROWSER_TESTS_PASS`。

以上命令均只在本机回环地址与本地计算范围内运行，不需要联网或安装依赖（Node ≥ 16、Python 3、可选的本机 Chrome）。
