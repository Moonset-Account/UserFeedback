# 三方复制秘密分享（3-Party Replicated Secret Sharing）交叉计数计算器

两家机构持有**同一份合成样本**各自的标志位向量 `A_j, B_j ∈ {0,1}`，需要求
交叉计数（两机构同时置位的样本数）：

```
cross_total = Σ_{j=0}^{n-1} A_j · B_j
```

分析端（验收方）**只能看到最终总计的三份输出份额**，看不到任何单条标志位。
本仓库在一个给定的小素数域 `F_p` 中实现题面规定的三方复制秘密分享计算器：
每个输入拆成 `a,b,c` 三份，三台节点各持相邻两份；加法本地完成；乘法按
“三个乘积项 + 相邻共享掩码 ±”的协议计算，并只把自己的结果份发给前一台；
消息支持按门编号重复投递，多个逻辑线路可交错/同时求值，遮蔽随机数每门每轮
独立；验收方可从三份输出重建总计，并用小域枚举核对单台份额分布与输入值无关。

- 运行环境：Python 3.11.6（仅标准库，无需安装任何依赖，无网络访问）。
- 测试命令：`python3 -m unittest discover -s tests -v`
- 演示命令：`python3 -m rss_crosscount`

---

## 1. 协议实现（与题面逐条对应）

### 1.1 份额布局

对每个输入 `x ∈ F_p`，均匀选取 `s0,s1`，令 `s2 = x - s0 - s1 (mod p)`，得到
三份加性份额 `(s0,s1,s2) = (a,b,c)`，满足 `s0+s1+s2 = x`。三台节点持有环上
相邻的两份：

| 节点 | 持有的相邻两份 |
| --- | --- |
| P0（第 0 台） | `(s0, s1) = (a, b)` |
| P1（第 1 台） | `(s1, s2) = (b, c)` |
| P2（第 2 台） | `(s2, s0) = (c, a)` |

每个节点对每条线保存一个二元组 `(s_i, s_{i+1})`（下标模 3），其中第一项是
本节点自己的加性份额。

### 1.2 加法门（本地计算，无通信）

`out = left + right` 时，每个节点把自己持有的两个相邻对**分量相加**：

```
P_i: (o_i, o_{i+1}) = (x_i + y_i, x_{i+1} + y_{i+1})  (mod p)
```

输出仍为同一复制布局，且 `Σ o_i = x + y`。

### 1.3 乘法门（题面规定的三项 + 掩码协议）

设左右输入在 P_i 处的相邻对为 `(x_i, x_{i+1})`、`(y_i, y_{i+1})`。

1. **覆盖对应的三个乘积项**：P_i 由相邻两份计算

   ```
   T_i = x_i·y_i + x_i·y_{i+1} + x_{i+1}·y_i  (mod p)
   ```

   三个节点的 `T_i` 合计恰好覆盖两个三元组展开的全部 9 个乘积项
   （对角线 3 项、正向环边 3 项、反向环边 3 项），因此
   `Σ_i T_i = x·y`。

2. **加/减相邻共享随机数**：为该门该轮独立抽取 `r0,r1,r2 ∈ F_p`，其中
   `r_i` 是 P_i 与**下一台** P_{i+1} 共享的随机数，`r_{i-1}` 是与**上一台**
   P_{i-1} 共享的随机数。P_i 计算自己的结果份

   ```
   z_i = T_i + r_i − r_{i-1}  (mod p)
   ```

3. **只发给前一台**：P_i 生成信封 `Envelope(sender=i, recipient=i-1, value=z_i)`
   （下标模 3）。投递后，P_i 自己持有 `z_i`，并收到下一台 P_{i+1} 发来的
   `z_{i+1}`，于是输出线在 P_i 处形成相邻对 `(z_i, z_{i+1})`。

4. **重建**：`Σ_i z_i = Σ_i T_i + Σ_i r_i − Σ_i r_{i-1} = x·y (mod p)`。
   验收方收集三份“本节点自有结果份” `(z0,z1,z2)` 求和即得乘积总计。

消息 `z_i` 对接收方 P_{i-1} 由其未知的 `r_i` 一次性遮蔽（接收方只知道
`r_{i-1}`，只能去掉公式中的 `−r_{i-1}`），因此重复投递或交错调度不会破坏
隐私与正确性。

### 1.4 按门编号重复投递、多线路与随机数独立性

- 每条消息有稳定 ID：`"{circuit_id}|{gate_id}|r{round}|s{sender}"`。
  `Party.receive` 按消息 ID 去重：重复投递只累加 `duplicate_count`，不改变
  线状态。`RSSCalculator.deliver_gate(..., repeats=N)` 与
  `redeliver_gate(...)` 即按 `(circuit_id, gate_id, round)` 重投同一批原始
  信封，模拟至少一次（at-least-once）传输。
- 每个逻辑线路有独立 `circuit_id` 命名空间；线、门运行、消息键都包含
  `circuit_id`，因此多条线路即使使用相同门编号/线名也互不干扰。测试演示了
  先 prepare 两条线路、再任意顺序投递、再交叉重投，以及两个线程在同一引擎上
  同时求值三条线路。
- 掩码在每次 `prepare_mul` 时由注入的 RNG **当场抽取 3 个新值**，记录在
  `engine.mask_log` 与各节点 `party.mask_usage` 中，键为
  `(circuit_id, gate_id, round)`；脚本化 RNG 测试逐值核对了“每门每轮独立”。
- 同一 gate run 只允许 prepare 一次；需要重试时重投同一批信封（这正是真实
  可靠传输的语义），重复 prepare 会抛出 `ProtocolError`。

### 1.5 小域枚举核对份额分布

`rss_crosscount.sharing.node_pair_distribution(p)` 对每个输入值 `x ∈ F_p`
枚举全部 `p²` 个拆分（`s0,s1` 任意，`s2` 唯一确定），共 `p³` 个三元组，统计
每个节点持有的相邻对频次。精确枚举结果是：对任意 `x`，每个相邻对恰好出现
一次（均匀分布于 `F_p²`），且频次表对所有 `x` 完全相同——即**单台持有的
原始输入份额分布不依赖输入值**。

---

## 2. 目录结构

```
workspace/
├── README.md
├── .gitignore
├── rss_crosscount/                 # 计算器包（仅依赖标准库）
│   ├── __init__.py                 # 公开 API 导出
│   ├── __main__.py                 # python3 -m rss_crosscount 入口
│   ├── field.py                    # PrimeField：小素数域算术 + 素性判断
│   ├── sharing.py                  # 三份拆分、重建、小域枚举/分布核对
│   ├── mailbox.py                  # Envelope / Mailbox：门编号消息与重投记录
│   ├── party.py                    # Party：节点状态、三项乘积、幂等收信
│   ├── engine.py                   # RSSCalculator / Circuit / GateRun /
│   │                               #   OutputReport / Analyzer
│   ├── crosscount.py               # 两家机构标志位交叉计数电路 + 合成数据
│   └── demo.py                     # 本地合成数据演示（内含断言）
└── tests/
    ├── test_field_sharing.py       # 域算术、拆分重建、p=2/3/5/7/11 枚举核对
    ├── test_protocol.py            # 加法/乘法公式、全值表、掩码、重投、错误路径
    ├── test_delivery_interleaving.py  # 门编号重投、交错调度、乱序、多线程
    ├── test_crosscount.py          # 交叉计数场景、边界、回绕、手动调度
    ├── test_demo.py                # 演示脚本作为可执行验证
    └── test_docs.py                # README 命令/API/验证范围完整性检查
```

---

## 3. 运行方法

```bash
# 环境：Python 3.11.6（python3 --version 已实测），无需 pip install 任何东西

# 运行全部测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 运行内置本地合成数据演示（交叉计数 + 重投/交错 + 枚举）
python3 -m rss_crosscount

# 只跑某个测试模块
python3 -m unittest discover -s tests -p "test_crosscount.py" -v
```

测试与演示全部使用本地合成数据和内存中的模拟节点/邮箱，不访问网络、不读取
任何凭据或外部目标。

---

## 4. 公开 API

### 4.1 高层交叉计数

```python
from rss_crosscount import cross_count, synthetic_flags, Analyzer

# 确定性合成标志位（seed 固定，可复现）；mode:
# "random" | "identical" | "disjoint" | "all" | "none"
flags_a, flags_b = synthetic_flags(n=8, seed=20261204, mode="random")

result = cross_count(flags_a, flags_b, p=13, circuit_id="demo")
result.cross_exact      # 明文整数预言机：Σ A_j B_j（仅测试/演示对照用）
result.cross_residue    # 验收方重建值 = cross_exact mod p
result.shares           # (z0, z1, z2) 三份输出份额，分析端只拿到这个
result.total_a_residue  # 机构 A 标志总数（域内）
result.total_b_residue  # 机构 B 标志总数（域内）

Analyzer(p=13).reconstruct(result.shares) == result.cross_residue
```

也可以传入自己的 `RSSCalculator` 与 `circuit_id`，或注入自定义 RNG
（只需实现 `randrange(n)`）。

### 4.2 低层计算器（门级编排，可控制投递时序）

```python
from rss_crosscount import RSSCalculator, check_distribution_independent

eng = RSSCalculator(p=7)                 # 默认固定种子的 random.Random
cid = eng.create_circuit("line-1")       # 多条线路用不同 circuit_id

x = eng.add_input(cid, "x", 3)           # 拆分并把相邻对分发到 P0/P1/P2
y = eng.add_input(cid, "y", 4)
eng.add_constant(cid, "k", 2)           # 公开常数（份额 (v,0,0)）

s = eng.add(cid, "add-gate", x, y)       # 本地加法，返回输出线 id
run = eng.prepare_mul(cid, "mul-gate", x, y, round=0)
#   run.masks == (r0, r1, r2)；run.envelopes 为三条待发信封
eng.deliver_gate(cid, "mul-gate")        # 按门编号投递一次（3 条消息）
eng.redeliver_gate(cid, "mul-gate", times=2)  # 再重复投递两轮，结果不变
eng.deliver_pending()                    # 或排空邮箱队列（与上面路径可混用）

eng.accept(cid, "mul-gate")             # 验收方：Σ(z0,z1,z2) mod p -> 5
eng.output_report(cid, "mul-gate")      # OutputReport(circuit, wire, p, shares)

# 小域枚举核对（题面明确要求）
check_distribution_independent(7)
# -> {"p": 7, "triples_enumerated": 343, "uniform": True,
#     "independent_of_value": True, "ok": True, ...}
```

`RSSCalculator` 主要方法：

| 方法 | 作用 |
| --- | --- |
| `RSSCalculator(p=7, rng=None, *, seed=20261204)` | 创建域、三个 `Party`、`Mailbox`、`Analyzer` |
| `create_circuit(circuit_id=None) -> str` | 新建逻辑线路命名空间（重复 id 报错） |
| `add_input(cid, wire_id, value) -> str` | 拆三份并分发相邻对 |
| `add_constant(cid, wire_id, value) -> str` | 发布公开常数共享 |
| `add(cid, gate_id, left, right, *, output_wire=None) -> str` | 本地加法门 |
| `prepare_mul(cid, gate_id, left, right, *, round=0, output_wire=None) -> GateRun` | 乘法本地阶段：抽掩码、算 `z_i`、生成信封并入邮箱 |
| `deliver_gate(cid, gate_id, round=0, *, repeats=1) -> int` | 按门编号投递信封（可重复） |
| `redeliver_gate(cid, gate_id, round=0, *, times=1) -> int` | 重复投递同一门 |
| `deliver_pending() -> int` | 排空邮箱队列并投递给对应节点 |
| `mul(cid, gate_id, left, right, *, round=0, output_wire=None) -> str` | `prepare_mul` + 一次 `deliver_gate` 的便捷组合 |
| `output_shares(cid, wire) -> (z0,z1,z2)` | 取三份自有结果份 |
| `output_report(cid, wire) -> OutputReport` | 生成给验收/分析端的报告 |
| `accept(cid, wire) -> int` | 重建总计 `Σ shares mod p` |
| `parties` / `mailbox` / `mask_log` | 节点状态、传输记录、每门掩码日志（可观测/测试） |

组件级 API：`PrimeField`（`add/sub/mul/neg/reduce/rand`）、
`ShareTriple`（`node_pair(i)`）、`split_secret`、`reconstruct_shares`、
`node_pair_distribution`、`check_distribution_independent`、
`Envelope`、`Mailbox`、`Party.receive`（幂等收信）、`Analyzer`。
异常统一为 `rss_crosscount.party.ProtocolError`（非素数域在构造
`PrimeField` 时抛 `ValueError`）。

---

## 5. 验证范围与实测证据

以下结果均来自本工作区**实际执行**（Python 3.11.6，macOS）。

### 5.1 测试套件

执行 `python3 -m unittest discover -s tests -v` 的实测结尾：

```
----------------------------------------------------------------------
Ran 44 tests in 0.037s

OK
```

44 个测试全部通过，覆盖：

- **域与份额（`test_field_sharing.py`，9 项）**：素数判定/非素数拒绝、域运算；
  p=2/3/5/7/13 下每个输入值拆分均可重建；`p=2,3,5,7` 全枚举断言每个节点对
  每个输入值均匀（p² 个 pair 各 1 次）且分布跨输入值完全相同；p=11 的
  `check_distribution_independent` 报告 `ok=True`（枚举 p³=1331 个三元组）；
  固定种子 4900 次随机拆分的经验分布无空缺。
- **协议正确性（`test_protocol.py`，14 项）**：
  - 在 `p ∈ {2,3,5,7,11}` 上对**全部 x,y ∈ F_p 组合**（含 0 与 p−1）走完整
    拆分→乘法→投递→重建，结果等于 `x·y mod p`；
  - 直接验证三节点 `T_i` 之和等于 `x·y`（九项覆盖不变量）；
  - 脚本化 RNG 逐值核对 `masks=(r0,r1,r2)`、`z_i = T_i + r_i − r_{i-1}` 的
    掩码角色（`r_next=r_i` 加、`r_prev=r_{i-1}` 减）、信封方向
    `sender=i → recipient=i-1` 与消息 ID；
  - 20 条随机复合电路 `(x+y)·(xy+xz)` 对照明文；输入线三份自有份额可重建
    原秘密；加法为纯本地（`mailbox.sent` 为空）且分量对求和正确；
  - 重复投递幂等计数（如 `repeats=4` 时每信封 1 次生效 + 3 次去重，三节点
    共 9 次 duplicate）、邮箱队列排空后再按门重投、错址/错发件人信封被拒绝、
    重复 prepare/重复线路/复用线名/未知线均报错；
  - 脚本化验证同一门 `round=0/1` 掩码分别为脚本中的独立三元组；10 个门
    p=101 掩码三元组两两不同。
- **投递与交错（`test_delivery_interleaving.py`，4 项）**：两条线路使用相同
  门编号/线名，prepare 后先投 B 再投 A，各重投 2 轮，结果正确且去重计数
  精确为 12；三门两线的乱序调度（先 B 门、再 A 的 m2、再 A 的 m1）后下游
  加法正确；按节点队列乱序（2,0,1）排空三个门；三个线程在同一引擎上并发
  求值三条交叉计数线路全部成功（该模块连续重复运行 10 次均 OK）。
- **交叉计数应用（`test_crosscount.py`，13 项）**：五种合成模式的确定性与
  性质；12 组种子/样本数/域的随机矩阵与明文预言机一致；全相交、相同子集、
  不相交（逐样本互补，交叉为 0）、全零、空样本集（常数 0 线）、单样本四种
  标志组合；小域回绕边界 `p=5,n=6 全相交 → 6 mod 5 = 1`、`p=2` 三交 →
  奇偶 1、`p=3` 四交 → 1；F_2 下 AND/XOR 语义（两交 → 奇偶 0）；手动
  prepare/deliver/逐门重投的 5 样本电路去重计数 15 且重建正确。
- **演示可执行性（`test_demo.py`，1 项）**：`run_demo()` 内全部断言通过。
- **交付文档（`test_docs.py`，3 项）**：校验 README 记录了题面指定命令
  `python3 -m unittest discover -s tests -v`、全部关键公开 API 名称，以及
  “小域枚举 / 重复投递 / 交错”验证范围。

### 5.2 内置演示实测输出（`python3 -m rss_crosscount` 摘录）

```
[1] 合成样本 n=8, 域 p=13
    机构 A 标志位: [1, 0, 1, 0, 0, 0, 0, 0]
    机构 B 标志位: [1, 0, 1, 0, 1, 0, 1, 0]
    明文交叉计数(本地预言机): 2
    三份输出份额 z0,z1,z2  : (1, 12, 2)
    验收方重建总计 mod p   : 2
    机构 A 总计 2 -> 重建 2; 机构 B 总计 4 -> 重建 4
[2] 小域回绕边界: n=6 全相交, p=5
    明文交叉计数=6, 域内重建=1 (即 6 mod 5)
[3] 按门编号重复投递 + 两条逻辑线路交错求值
    line-A: 3*4=12 mod7 -> 重建 5 (期望 5)
    line-B: 2*5=10 mod7 -> 重建 3 (期望 3)
    每线路 3 条消息各重投 1 次, 节点去重计数: 6 (期望 6)
[4] 小域枚举: 单台持有的原始输入份额分布 vs 输入值
    p=2: 枚举三元组 8 个,  每节点 pair 数 {0: 4, 1: 4, 2: 4}, 均匀=True, 与输入值无关=True
    p=3: 枚举三元组 27 个,  每节点 pair 数 {0: 9, 1: 9, 2: 9}, 均匀=True, 与输入值无关=True
    p=5: 枚举三元组 125 个, 每节点 pair 数 {0: 25, 1: 25, 2: 25}, 均匀=True, 与输入值无关=True
    p=7: 枚举三元组 343 个, 每节点 pair 数 {0: 49, 1: 49, 2: 49}, 均匀=True, 与输入值无关=True
演示全部断言通过。
```

此外 `python3 -m compileall -q rss_crosscount tests` 通过；交错/并发测试模块
单独重复执行 10 轮全部成功。

---

## 6. 语义、边界与使用注意

1. **域内语义**：所有重建值都是 `mod p` 余数。若业务需要**精确整数**交叉
   计数，应选择 `p > 样本数 n`（计数上界为 `n`），例如演示用 `p=13,n=8`；
   测试同时显式覆盖了 `p < n` 的回绕情形（如 `p=5,n=6` 重建 `1`），使用方
   需自行理解模语义。标志位本身是 `F_p` 中的 `0/1`，在 `p=2` 时乘法即 AND、
   加法即 XOR，总计为交集数的奇偶性。
2. **随机数**：引擎默认使用固定种子的 `random.Random` 以便验证可复现；
   真实部署应注入密码学安全 RNG（如 `random.SystemRandom` 或 `secrets` 封装，
   只需提供 `randrange(n)`），相邻共享掩码应由成对节点通过离线分发或协商
   产生。本仓库是题面协议的防御性/教学实现，只实现题面规定的秘密分享与
   计数判断，不包含任何利用、入侵、攻击或规避载荷。
3. **投递模型**：节点接收按消息 ID 幂等；传输层可任意重复、乱序投递同一
   gate run 的信封，输出始终一致。下游门必须在其上游乘法门的三条消息全部
   投递完成（节点相邻对补齐）后再求值——便捷方法 `mul` 会立即投递，手动
   调度时请注意这一顺序（测试中有明确示范）。
4. **线程模型**：引擎内部使用可重入锁保护公共方法与共享字典；不同
   `circuit_id` 的状态完全隔离，可被多个调度线程并发驱动（已有线程冒烟
   测试）。同一线路内的门仍应按数据依赖顺序调度。
5. **隐私边界**：枚举证明的是“单节点持有的**原始输入相邻对**对任意输入值
   均匀且同分布”；乘法消息另有每门每轮新鲜的相邻共享掩码遮蔽。验收/分析端
   按设计只获得最终输出报告 `OutputReport`（三份份额），库不提供从报告反推
   单个标志位的接口。
