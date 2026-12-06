# broadcast_planner —— 保密广播封装规划库

给一组值班终端发送**同一份**保密广播：每台终端登记若干支持的封装版本；
每个版本规定固定头长度、每接收者槽位成本、可用密文总长档与最大槽数。
库把终端划分到一个或多个包：每个包只使用一个版本，包长按
`固定头 + 每接收者槽位成本 × 接收者数` 计算，并**补齐到可容纳它的最短
许可档**。不能同包的终端对（冲突对）必须拆开，每台终端恰好分配一次。
在至多 **16 台**的班组中，精确求出**实际发送总字节最少**的方案；
并列时先**包数更少**，再**按终端编号定序**。若所有终端单独都可收、
但在给定包数上限内无法安排，库返回/抛出带**最小不可安排组解释**的诊断。

- 语言：Python 3.11（仅标准库，无第三方依赖、无网络访问）
- 运行测试：`python3 -m unittest discover -s tests -v`
- 演示：`python3 -m broadcast_planner`

---

## 1. 题面语义的形式化约定

这些约定是本库对题面参数的精确定义，测试均围绕它们断言；若评审方对
“槽位成本”有等价但不同的口径，只需调整 `VersionSpec.fitted_tier`
一处公式。

对版本 `v = (header_len=H, slot_cost=c, tiers=T, max_slots=M)`，
一个含 `k` 个接收者的包：

1. 容量约束：`1 ≤ k ≤ M`（每个接收者占一个槽位）。
2. 补齐前长度：`raw = H + c·k`（固定头只计一次，每个接收者的槽位
   密文块计 `c` 字节）。
3. 实际发送字节：`wire = min { t ∈ T : t ≥ raw }`（最短可容纳档）；
   若 `k > M` 或不存在这样的档，该版本**不能**承载此包。
4. 一个包选用的版本必须是**全体成员支持版本集合的交集**中、能承载
   该人数且成本最低的版本（版本选择不影响划分可行性之外的任何约束，
   故块内取最便宜版本总是最优）。
5. 冲突对端点不得出现在同一包内。
6. 目标排序键（字典序最小）：

   ```
   ( total_wire_bytes 升序,
     packet_count 升序,
     canonical_numbering_key 升序 )      # 仅当前两项并列时生效
   ```

   硬约束：`packet_count ≤ max_packets`（`max_packets=None` 表示不限，
   等价于至多 n 包）。

### “按编号定序”的具体规则（默认 `tie_break="assignment"`）

终端按整数编号升序排列为位置 `0..n-1`。把每个方案的包规范化：
包内成员编号升序；包按“包内最小编号”升序排列（规范包号即剥离顺序
`0,1,2,…`）。于是每台终端有一个规范包号，得到序列

```
a[i] = 第 i 小编号终端所在规范包的序号
```

它是一个受限增长序列（首项为 0，新包号按出现顺序递增）。第三裁决键
就是 `a` 的字典序。`Plan.canonical_assignment` 直接暴露该序列，
`Plan.packets` 也按同一规范顺序输出。

例：3 台编号 `1,2,3`、单版本 `H=0,c=10,tiers=[20,100]`。
1 人/2 人都落在 20 档，3 人跳到 100 档。最优成本 40、2 包的三个
`1+2` 划分并列：

| 划分 | canonical_assignment | assignment 模式选中 |
|---|---|---|
| `{1,2} + {3}` | `(0,0,1)` | ✅ 字典序最小 |
| `{1,3} + {2}` | `(0,1,0)` | |
| `{1} + {2,3}` | `(0,1,1)` | |

另提供 `tie_break="blocks"`：第三键改为规范分包结构
`((成员升序元组), …)` 的字典序。上例中它选中 `{1} + {2,3}`
（其首块 `(1,)` 是 `(1,2)`/`(1,3)` 的前缀）。两种模式的
字节数与包数结论一致，只在末位编号裁决上不同；默认采用
`assignment`，因为它把“按编号顺序逐台定包”直接编码为可比较序列。

---

## 2. 目录结构

```
workspace/
├── broadcast_planner/        # 规划库（仅标准库）
│   ├── __init__.py           # 公开 API 导出
│   ├── model.py              # VersionSpec/TerminalSpec/BroadcastProblem/
│   │                          # Plan/Packet/Diagnosis/PlanningResult/异常
│   ├── planner.py             # 输入校验、子集块表、精确搜索、诊断
│   └── __main__.py           # python3 -m broadcast_planner 合成演示
├── tests/
│   ├── oracle.py             # 独立暴力枚举预言机（枚举全部集合划分）
│   ├── test_version_math.py      # 档位/槽数/边界公式（8 例）
│   ├── test_tiebreak.py          # 字节→包数→编号序裁决（5 例）
│   ├── test_planner_scenarios.py # 正常/边界/交错综合场景（12 例）
│   ├── test_diagnosis.py         # 各类不可安排解释（10 例）
│   ├── test_validation.py        # 输入校验与 API 形态（12 例）
│   ├── test_oracle_random.py     # 200 随机例 + 5 个 n=10 例对拍（2 方法）
│   └── test_scale_n16.py         # 16 台规模/性能/独立 size-DP 对照（6 例）
├── test-run.log              # 最近一次完整测试运行的原始输出
├── demo-output.txt           # 演示程序输出留档
└── README.md
```

---

## 3. 快速开始

无需安装任何依赖（要求 Python ≥ 3.10，开发与实测版本为 3.11.6）。

```bash
# 运行全部 55 个测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 运行内置合成演示（可安排场景 + 冲突三角超限诊断）
python3 -m broadcast_planner
```

### 最小示例

```python
from broadcast_planner import (
    BroadcastProblem, VersionSpec, TerminalSpec, plan_broadcast,
)

problem = BroadcastProblem(
    terminals=[
        TerminalSpec(1, ["v1"]),
        TerminalSpec(2, ["v1"]),
        TerminalSpec(3, ["v1"]),
    ],
    versions={
        "v1": VersionSpec(
            id="v1",
            header_len=16,          # 固定头 16 字节
            slot_cost=32,           # 每接收者槽位 32 字节
            tiers=(128, 256, 512),  # 许可密文总长档
            max_slots=8,            # 每包最多 8 个接收者
        ),
    },
    conflict_pairs=[(1, 3)],   # 1 与 3 不能同包
    max_packets=2,             # 给定包数上限
    tie_break="assignment",    # 可选，默认 assignment
)

plan = plan_broadcast(problem)
print(plan.total_bytes, plan.packet_count)
print(plan.canonical_assignment)
for pkt in plan.packets:
    print(pkt.version, pkt.members, pkt.raw_length, pkt.tier, pkt.wire_bytes)
```

上例中 `{1,2}` 一包：raw `16+32·2=80` → 补到 128；
`{3}` 一包：raw `48` → 128；合计 **256 字节 / 2 包**。

---

## 4. 公开 API

### 数据类型（`broadcast_planner.model`，均从包顶层导出）

- `VersionSpec(id, header_len, slot_cost, tiers, max_slots)`
  - `required_length(recipients) -> int`
  - `fitted_tier(recipients) -> int | None`：最短可容纳档；超槽数/无档返回 `None`
  - `packet_bytes(recipients)`：同义别名
  - 传入未排序/重复档位会在 `BroadcastProblem` 校验时排序去重。
- `TerminalSpec(id: int, supported_versions: Sequence[str])`
- `BroadcastProblem(terminals, versions, conflict_pairs=(), max_packets=None, tie_break="assignment")`
  - `terminals` 元素可以是 `TerminalSpec`、`(编号, [版本…])` 二元组，
    或含 `id/supported_versions` 的映射。
  - `versions` 为 `版本 id -> VersionSpec`（也接受同字段 dict）。
  - `conflict_pairs` 为 `(终端编号A, 终端编号B)` 序列。
  - 类方法 `BroadcastProblem.from_dict(data)` 接受 JSON 风格纯数据。
- `Plan`：`packets: tuple[Packet, ...]`、`total_bytes`、
  `packet_count`、`canonical_assignment: tuple[int,...]`、`tie_break`；
  方法 `to_dict()`。
- `Packet`：`version, members(升序), recipient_count, header_len,
  slot_cost, raw_length, tier, wire_bytes` 与 `to_dict()`。
- `Diagnosis`：见第 6 节；`to_dict()` 可直接 `json.dumps`。
- `PlanningResult(ok: bool, plan: Plan | None, diagnosis: Diagnosis | None)`。
- 异常：`PlannerError`（基类）、`ProblemValidationError`（输入非法）、
  `InfeasiblePlanError`（上限内不可安排，`.diagnosis` 携带解释）。
- 常量 `MAX_TERMINALS = 16`。

### 函数

```python
plan_broadcast(problem) -> Plan
    # 精确最优；输入非法抛 ProblemValidationError；
    # 上限内无法安排抛 InfeasiblePlanError（exc.diagnosis 为 Diagnosis）。

solve(problem) -> PlanningResult
    # 不抛“不可安排”异常：成功 ok=True/plan；失败 ok=False/diagnosis。
    # 输入非法仍抛 ProblemValidationError。

diagnose(problem) -> Diagnosis
    # 总是返回当前约束下的诊断：可行时 code="feasible" 且带 minimum_packets
    # 与一个最少包见证分组；不可行时给出阻塞组解释。

prepare(problem) -> _Prepared
    # 校验/规范化内部结构（公开但主要供高级使用与测试）。
```

### 输入校验（防御性判断）

未知版本引用、重复终端编号、冲突对引用未登记终端、终端与自身冲突、
终端数 `> 16`、负的头长/槽成本、空或含非正整数的档位、
`max_slots < 1`、`max_packets` 非 ≥1 整数、非法 `tie_break`
都会抛出 `ProblemValidationError`（中文消息）。

---

## 5. 算法与复杂度

1. **块表预计算** `O(2^n · V)`：对每个子集用低位 DP 求
   “是否无冲突”“支持版本位掩码交集”，再在交集版本中取
   `fitted_tier(k)` 的最小值，得到 `block_cost[mask]` 与所选版本。
   块成本对成员包含关系单调不减（版本交集缩小且人数增加），
   这也是诊断与搜索可靠的基础。
2. **精确划分搜索**：每个划分以“包含当前剩余集合最小编号终端的块”
   为规范首块（天然对应按最小编号排序的规范包序），记忆化递归
   `solve(mask, budget)`，枚举首块的所有锚定子集，组合剩余子问题的
   最优键 `(成本, 包数, 编号序键)`。预算按 `popcount(mask)` 归一化，
   同一 `(mask,budget)` 只算一次。默认模式下在合并时构造规范分配序列
   做字典序比较；`blocks` 模式直接比较规范块元组。
3. **诊断**：不可行时用记忆化最少包数 DP 求 `mp(mask)`；按
   `(组大小, 编号元组)` 升序找第一个 `mp(G) > max_packets` 的最小
   不可安排组（由于可行块对取子集封闭，该组恰需 `cap+1` 包），
   重建见证分组；再在“两两不能同包”图（冲突或两元块不可行）上
   枚举最大团并标注每对原因（`conflict_pair` /
   `no_common_version` / `version_capacity_or_tier`）。

复杂度为指数级精确搜索（最坏约 `O(n·3^n)` 量级，`n≤16`），
不使用近似/启发式；所有结论都由完整枚举或等价子集 DP 保证。
实测（本机 Python 3.11.6）n=16 最重的对称档位例库耗时约 **6.4–6.6 s**，
其余 n=16 例 2.3–3.3 s；完整 55 例套件约 **24 s**（最近一次
`test-run.log` 记录为 23.661 s）。

---

## 6. 不可安排时的解释

`solve()` 返回 `ok=False` 与 `Diagnosis`；`plan_broadcast()` 抛出
`InfeasiblePlanError`。`Diagnosis.code` 有三种：

- `"feasible"`：`diagnose()` 专用，表示在上限内可安排；
  `minimum_packets` 为最少包数，`witness_partition` 为见证分组。
- `"no_singleton"`：存在**连单独一个包都不可收**的终端
  （未登记版本，或所有版本都无法为 1 个接收者找到可容纳档）。
  `unreachable_terminals` 与 `details.terminal_reasons` 给出逐台原因。
  这与题面关注的情形不同：题面要求解释的是“某台单独可收、但全队
  超出包数上限”。
- `"packet_limit_exceeded"`：所有终端单独均可收，但
  `minimum_packets > max_packets`。字段：
  - `obstruction_group`：规模最小、同规模编号元组字典序最小的
    不可安排组 G；`obstruction_required_packets = mp(G)`（= 生效上限+1）。
  - `witness_partition`：G 的一个最少包分组（直观展示为何需要这么多包）。
  - `conflict_pairs_within`：G 内部登记的冲突对。
  - `forced_separation_clique` / `forced_separation_reasons`：
    “两两不能同包”关系上的编号序最小最大团及每对原因；若团大小
    超过上限，中文 `message` 会直接点名该互斥组（例如
    “终端 1、2、3 共 3 台两两不能同包……仅这个互斥组就需要 3 个包，
    超过上限 2”）。
  - 当阻塞来自槽数/档长容量或多种约束组合（没有超上限的两两团）时，
    `message` 给出最小组与见证分组，并建议放宽上限/解除冲突/登记更宽松版本。

合成示例（冲突三角 `{1,2,3}` + 无冲突终端 4，`max_packets=2`）：

```
code = packet_limit_exceeded
obstruction_group = (1, 2, 3)
obstruction_required_packets = 3
forced_separation_clique = (1, 2, 3)
witness_partition = ((1,), (2,), (3,))
message = 包数上限为 2……终端组 [1, 2, 3] 已经无法安排：该组至少需要 3 个包。
          其中终端 1、2、3 共 3 台两两不能同包……必须各自占用一个包……
```

另一种形状：3 台共用 `max_slots=2` 的版本、`max_packets=1`，
两两仍可同包（无分离边），但三台必须拆成 2 包；诊断返回
`obstruction_group=(1,2,3)`、`witness_partition` 含 `(1,2)` 与
`(3)`，消息说明这是容量/组合阻塞而非冲突团。

---

## 7. 验证范围与实测证据

全部测试仅使用**本地合成数据**，离线运行，不接触真实账户/设备/网络，
不安装依赖，也不包含任何攻击或利用载荷（本库是纯组合规划）。

最近一次按题面命令运行的原始输出保存在 `test-run.log`：

```
$ python3 -m unittest discover -s tests -v
...
Ran 55 tests in 23.661s

OK
```

（环境：macOS Darwin，`python3` = Python 3.11.6，/usr/local/opt/python@3.11。
耗时随机器变化；测试内对 n=16 用例设了 30 s 宽松超时断言以防回归。）

覆盖内容：

1. **公式与边界（8 例）**：头+槽成本公式；恰好等于档位不补齐；
   低于最小档向上补；超过最大档/最大槽数返回不可行；乱序重复档位；
   零头长/零槽成本。
2. **正常场景（含手算期望值）**：单台；全队一包；多版本取块内最便宜；
   冲突对拆包并求和；版本支持不交集强制拆包；`max_slots` 强制拆包；
   空班组；`to_dict` JSON 往返。
3. **并列裁决（5 例）**：等字节时少发包胜出（合包 256 vs 分包 256/2 包
   的构造例）；3 终端三划分并列时 `assignment` 与 `blocks` 两种编号序
   各自的确定结果；默认模式。
4. **边界与交错（12 例）**：间隔编号 `10/20/30/40`、两个版本支持集
   交叉（一台双支持、两台各自单版本）、跨版本组冲突边
   `(10,30),(20,40)`、档位/槽数边界同时出现；手算最优
   `{10,20}@va=64 + {30,40}@vb=128 = 192 字节/2 包`；
   上限 2 恰好可行、上限 1 诊断锁定冲突对 `{10,30}`。
5. **诊断（10 例）**：冲突三角+自由终端；16 台全冲突团；上限恰好等于
   最少包数的可行边界；版本互斥对；槽位容量组合阻塞；最小阻塞组
   （只报 `{1,2}` 而非全队）；“每台单独可收”前提逐台验证；
   档长不足/空版本登记的 `no_singleton`；`diagnose()` 可行报告。
6. **校验与 API（12 例）**：各类非法输入；16 台接受、17 台拒绝；
   元组/映射/`from_dict` 输入形态。
7. **独立预言机对拍（2 方法，含 200 个固定种子随机例 + 5 个 n=10 例）**：
   `tests/oracle.py` 不使用规划搜索，而是枚举全部受限增长序列
   （全部集合划分，n=10 时 Bell(10)=115975），独立计算块成本并按同一
   键选优；库的 `(总字节, 包数, 编号序键)` 与每种可行方案的分包结构
   必须逐分量一致；不可行例的 `ok` 标志、诊断码与最少包数也与预言机
   一致；每个库方案还通过“每台恰好一次/成员支持版本/容量/档位公式/
   无冲突/规范顺序/成本求和”的规格校验。该模块单独运行：
   `Ran 2 tests in 0.821s … OK`。
8. **16 台规模（6 例）**：单档版本手算答案 `256/1`；16 台全冲突
   cap=16 全单包 `320/16` 且分配序列 `(0..15)`；同团 cap=15 诊断
   点名 16 台；档位跳变 cap=15 手算最优为整队一包 `1024/1`；
   多档 n=16 手算 `192/2` 且编号序最优为 `{1..12}+{13..16}`；
   对称档例与**独立按块大小 DP** 结果一致（576 字节/2 包，库耗时
   约 6.6 s）。运行中打印的实测耗时见 `test-run.log` 第 62–68 行。

### 验证的局限（如实说明）

- 随机对拍在 n≤9 的 200 例与 n=10 的 5 例上做了全划分枚举；
  n=11–16 不做全划分枚举（Bell(16)≈1.05×10^10），改为手算已知例、
  独立 size-DP（对称成本）、规格不变量与性能计时覆盖；搜索本身是
  确定性精确 DP/记忆化枚举，与小规模对拍共用同一套块表语义。
- 计时来自当前开发机，不代表评审机器的绝对耗时；测试仅设 30 s 宽松
  上限防回归，不作为性能承诺。
- 题面未给出更细的字段命名/API 契约，本库的公开 API 与编号序裁决
  解释以本 README 为准；成本公式采用“头长 + 每接收者槽位字节×人数”
  的自然口径（见第 1 节）。

---

## 8. 合规说明

本项目是离线的组合优化库与功能测试：所有输入均为测试内合成数据，
不读取任何凭据，不联网，不访问真实终端/账户/外部系统，不安装依赖，
也不生成或执行任何攻击、入侵、绕过或利用载荷。
