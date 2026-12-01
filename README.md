# 归档阵列恢复读计划模块（recovery_planner）

归档阵列在故障后只急需读回**两段目标数据**，不必恢复整条带。本模块用
Python 3.11（仅标准库）实现一个恢复读计划器：输入各候选可读分块在
**二元域 GF(2)** 上对应的异或方程、两个目标线性组合、盘↔控制器归属、
每轮每控制器可启动的盘数、每盘每轮可读块数以及盘的在线状态，输出：

- 每一轮实际读取的块（含该轮控制器启盘数、每盘读块数等资源占用）；
- 重组每个目标所需的、针对全部已读块的 GF(2) 系数（并自校验）；
- 当两个目标无法由可达方程张成时，给出**两组现有方程无法区分的原值**
  （零空间见证方向 + 两组符号赋值 + 逐方程校验）。

优化目标严格按题面字典序：**先最小化交齐两段数据所需轮数，再最小化总读
字节数**。因此当一个便宜恢复组全部挤在同一控制器、受启盘/读块容量限制
需要多轮时，模块会选择“多读几个块、跨控制器凑成更少轮”的组合——即使
总字节更大。

## 目录结构

```
recovery_planner/
  __init__.py      # 公开 API 导出
  gf2.py           # GF(2) 位掩码消元、组合系数求解、零空间见证
  model.py         # Block / Target / PlanRequest / PlanResult 等数据模型
  planner.py       # 批次可行性 + 掩码 DP 搜索 + 结果组装 + 不可恢复见证
  spec_io.py       # dict/JSON 规格解析（含多种方程写法）
  __main__.py      # python -m recovery_planner spec.json
tests/
  test_recovery_planner.py   # 25 个 unittest（含 130 个随机实例与独立暴力对拍）
examples/
  sample_spec.json          # 旗舰权衡场景（便宜组挤同一控制器 vs 跨控制器 1 轮）
  unrecoverable_spec.json   # 不可恢复 + 两组不可区分原值示例
README.md
```

## 运行方法

环境：Python 3.11.6（开发与验证所用版本），无第三方依赖、无网络访问。

```bash
# 运行全部测试（题面要求的验证命令）
python3 -m unittest discover -s tests -v

# 命令行：读 JSON 规格，输出 JSON 计划
python3 -m recovery_planner examples/sample_spec.json
python3 -m recovery_planner examples/unrecoverable_spec.json   # 不可恢复时退出码 2

# 也可从标准输入读规格
cat examples/sample_spec.json | python3 -m recovery_planner
```

CLI 退出码：`0` 两个目标均可恢复；`2` 输入合法但不可恢复（JSON 中
`recoverable=false` 且带 `ambiguous_originals`）；`1` 规格/JSON 错误。

## 公开 API

### 类型化 API（主接口）

```python
from recovery_planner import Block, Target, PlanRequest, plan_recovery

request = PlanRequest(
    blocks=[
        Block(id="cheap_s0", disk="c1-d0", equation=0b0001, size=10),
        Block(id="cheap_s1", disk="c1-d1", equation=0b0010, size=10),
        Block(id="e_hi",     disk="c2-d0", equation=0b0110, size=40),
        Block(id="e_s2",    disk="c2-d0", equation=0b0100, size=40),
    ],
    targets=[Target(id="segment_s0", expression=0b0001),
             Target(id="segment_s1", expression=0b0010)],
    disk_controller={"c1-d0": "C1", "c1-d1": "C1", "c2-d0": "C2"},
    controller_disk_limit={"C1": 1, "C2": 2},   # 每轮每控制器最多启动的不同盘数
    disk_block_limit={"c1-d0": 1, "c1-d1": 1, "c2-d0": 2},  # 每盘每轮最多读块数
    disk_online={"c1-d0": True, "c1-d1": True, "c2-d0": True},  # 缺省视为在线
    symbol_names=["s0", "s1", "s2"],             # 可选，默认 x0..xN-1
    max_candidate_blocks=12,                    # 题面上界，超出直接报输入错误
)

result = plan_recovery(request)
result.recoverable          # True
result.rounds               # 1（尽管便宜组 {cheap_s0, cheap_s1} 需 2 轮）
result.total_bytes          # 90
result.selected_block_ids   # ("cheap_s0", "e_hi", "e_s2")
result.round_plans[0].block_ids
result.round_plans[0].controller_disk_starts  # {"C1": 1, "C2": 1}
result.round_plans[0].disk_block_counts     # {"c1-d0": 1, "c2-d0": 2}
result.recombination["segment_s1"].coefficients
# {"cheap_s0": 0, "e_hi": 1, "e_s2": 1}  -> e_hi XOR e_s2 = 0b0110 XOR 0b0100 = 0b0010
result.recombination["segment_s1"].verified  # True
result.to_dict()            # 全部字段 JSON 可序列化
```

### Dict / JSON API

```python
from recovery_planner import plan_recovery_dict, request_from_dict

spec = { ... }  # 与 examples/sample_spec.json 同形
plan = plan_recovery_dict(spec)          # -> dict，可直接 json.dumps
request = request_from_dict(spec)        # -> PlanRequest
```

方程/表达式支持四种写法：整数位掩码（`5` / `0b101`）、二进制字符串
（`"0b101"`）、与原始段对齐的 0/1 系数列表（`[0,1,0,1]`）、以及
`{"mask": 5}` 或 `{"indices": [0, 2]}`。

### 不可恢复结果

```python
result.recoverable            # False
result.missing_target_ids     # ("segment_b",)
result.ambiguous_originals.difference_mask   # 4（翻转 s2 的零空间方向 d）
result.ambiguous_originals.values_set_a      # {"s0": 0, "s1": 0, "s2": 0}
result.ambiguous_originals.values_set_b      # {"s0": 0, "s1": 0, "s2": 1}
result.ambiguous_originals.equation_checks   # 每条可用方程在两组下输出相同
result.ambiguous_originals.target_values     # {"segment_a": [0, 0], "segment_b": [0, 1]}
```

含义：令 `E` 为所有**实际可读（在线且容量非零）**分块方程构成的矩阵。
算法求方向 `d` 满足 `E·d = 0` 且对某个缺失目标 `t·d = 1`（该条件等价于
`t` 不在 `E` 的行张成空间中）。于是原值集合 `x^(a)=0` 与
`x^(b)=d`（按段取 GF(2) 值）对所有现有方程给出相同结果，却让缺失目标
取值不同——这正是“不能由现有方程区分的两组原值”。若所有盘均失联、可用
方程为空，则任意两组赋值都不可区分，模块给出 `d = t` 的最简见证。

### 主要异常

`PlanningInputError(ValueError)`：候选块超过 12、块/目标 id 重复、盘缺少
控制器归属、容量映射缺失或为负、`symbol_names` 宽度与方程掩码不一致、
方程表示无法解析等。

## 算法要点

1. **GF(2) 表示与回算**：方程与目标都是位掩码；`combination_over_rows`
   在高斯消元时同步维护“基行由哪些输入行异或得到”的组合掩码，因此对目标
   消元后直接得到每个候选块的 0/1 重组系数，并由调用方再次异或校验。
2. **一轮 = 一个可行批次**：对批次内块统计
   `每控制器涉及的不同盘数 ≤ controller_disk_limit[c]` 与
   `每盘块数 ≤ disk_block_limit[d]`。容量按轮独立重置，已读块跨轮保留，
   故搜索状态只需“已读块掩码”。
3. **掩码 DP 求最少轮数**：候选 ≤ 12，状态数 `2^n ≤ 4096`。
   `min_rounds[mask]` 是把 `mask` 划分成若干可行批次的最少批次数；转移
   枚举 `mask` 补集的全部子集作为下一批（总枚举量 `O(3^n)`，n=12 时约
   53 万次），边只会置新位、状态整数严格增大，按掩码升序即可完成 DAG
   最短路，并保存前驱以重建每轮块列表。
4. **字典序选优**：在所有覆盖全部目标的掩码中取
   `(min_rounds[mask], sum(size[block] in mask), mask)` 最小者。轮数是
   第一目标，字节是第二目标，掩码仅用于确定性平局。最优掩码的最短批次
   链恰好在最后一轮交齐（若某前缀已覆盖全部目标，则该前缀是轮数更小的
   目标掩码，与全局选优矛盾）；结果中仍逐轮给出恢复进度供审计。
5. **失联/零容量盘剔除**：`disk_online=false` 的块记为
   `excluded_blocks[].reason="disk_lost"`；容量为 0 导致单块批次都不可行
   的块记为 `reason="zero_round_capacity"`。它们不进入搜索宇宙，也不参与
   见证方程集。
6. **不可恢复见证**：对增广方程组 `E·d=0`（右端 0）与 `t·d=1`（右端 1）
   做 GF(2) 全消元；不一致即目标在张成空间内（与可恢复分支互证），一致
   则得到见证方向并生成两组原值与逐方程/逐目标校验值。

## 验证范围（本地合成数据，全部为程序内构造，无真实数据、无网络）

在本机 `python3 --version` = **Python 3.11.6** 下执行
`python3 -m unittest discover -s tests -v`，结果：

```
Ran 25 tests in 0.48s
OK
```

覆盖的场景与题面要求的边界/交错：

- **正常场景**：两段目标各由独立块在单轮恢复；同轮多盘同控制器且不超
  启盘上限；同轮同盘多块且不超每盘块上限；同轮同控制器多盘计数正确。
- **题面旗舰权衡**：便宜恢复组两块在同一控制器的两块不同盘上、该控制器
  每轮只能启动 1 盘 → 对照组确需 2 轮/20 字节；加入跨控制器的三快组合
  （其中两块同在一块盘、吃满每盘 2 块上限）后，规划器选择 **1 轮/90
  字节/3 块**的更早交齐方案，并正确给出 `e_hi XOR e_s2 = s1` 的系数。
- **容量边界强制多轮**：同盘每轮 1 块 → 2 轮；同一控制器 3 块 3 盘、
  启盘上限 1 → 3 轮，逐轮资源占用均被断言。
- **跨轮保留与交错**：三独立符号目标中 `s0` 第 1 轮就绪、`s0^s1^s2`
  第 2 轮才交齐；最终系数同时引用两轮所读块；测试逐轮比对“累计已读
  方程张成”与 `recovered_target_ids`。
- **同一块参与多个目标**：`shared=s0^s1` 同时作为 `t_pair=s0^s1` 的
  直接系数与 `t_s1=s1`（配合 `s0_only`）的系数。
- **字节 tie-break**：同轮数下在便宜集（20 字节）与昂贵集（200 字节）
  间选便宜集。
- **不可恢复**：缺符号时输出 `d=0b0100` 的两组原值并逐条断言
  `E·d=0`、缺失目标 `t·d=1`；单条 `s0^s1` 方程下见证为翻转 `(s0,s1)`；
  全失联（可用方程为空）仍给出见证。
- **失联盘**：唯一能提供缺失段的块在失联盘上 → 判不可恢复且
  `excluded_blocks` 记录 `disk_lost`；同一规格把盘改回在线即 1 轮恢复
  （因果对照）；失联块存在但在线集已足够时，计划不引用它。
- **12 块上界**：恰好 12 个候选（12 个独立单位方程）正确选出最小
  4 块/100 字节/1 轮；13 块抛出 `PlanningInputError`；宽度与
  `symbol_names` 不匹配、缺归属、重复 id 均报错。
- **零目标平凡边界**：目标表达式全为 0 时返回 0 轮/0 字节空计划
  （即使所有盘都失联也成立）；零目标与真实目标混排时，零目标系数全 0、
  真实目标正常重组，统一审计通过。
- **独立暴力对拍**：90 个固定种子随机实例（2–8 块、2–4 符号、随机拓扑/
  容量/字节/方程，含零方程）由测试内独立的堆 Dijkstra 枚举全部可行批次
  序列求最优 `(轮数, 字节)`，规划器结果必须与之完全一致；不可恢复实例
  必须带合法见证。另有 40 个含随机失联盘的实例审计全部不变量。
- **API/CLI**：dict 入口接受四种方程写法并可 JSON 往返；CLI 对
  `examples/sample_spec.json` 输出 1 轮/90 字节且退出 0；stdin 不可恢复
  样例退出 2；坏 JSON 退出 1。
- 每个可恢复结果都经过统一审计：块不重复且与 `selected_block_ids` 一致、
  每轮控制器启盘数与每盘块数不超限且与输出计数一致、所有重组系数异或
  后严格等于目标掩码且 `verified=true`、逐轮恢复进度与独立 GF(2) 跨度
  判定一致。

实测证据即上述测试执行与两次 CLI 实际运行（输出已核对）。本模块不生成
也不执行任何攻击/利用载荷；线性代数仅用于题面规定的防御性恢复规划与
不可区分性判定。

## 限制与约定

- 搜索宇宙按题面限定 ≤ 12 个候选块；算法复杂度 `O(3^n + 2^n·n)` 时间、
  `O(2^n)` 空间，n=12 时单次规划为毫秒级（整套 25 测试含子进程约 0.5s）。
- 容量语义按“每轮独立配额”建模：控制器配额约束的是该轮**被读到块的不同
  盘数**，盘配额约束该轮从该盘读取的块数；同一块每计划只读一次。
- 方程系数为 GF(2) 位向量，粒度是“原始段”；字节级 XOR 对所有位同构，
  见证方向 `d` 指明哪些原始段可整体翻转而不改变任何已读方程。
- 不读取凭据、不联网、不安装依赖；仅操作本工作区。
