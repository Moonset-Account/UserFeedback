# 双曝光封存底片像素复核判定库 (exposure_judge)

离线、纯标准库（Python 3.11.6）实现的判定库。它回答复核人员的问题：
**同一张封存底片两次不同曝光留下的整数灰度读数中，标为同一位置的待核像素
是否必然发生过改变？**

不联网、不读凭据、不安装依赖、不使用浮点运算。所有增益/偏置都是精确有理数
（`fractions.Fraction`），舍入与夹黑夹白都按整数语义精确判定。

---

## 1. 模型

一张封存底片只有一个**原值域** `[domain_low, domain_high]`，默认 `[0, 4095]`
（十二位整数）。每个像素在一次曝光里读到的那一格对应一个**原值** `x`。

读数归属于**曝光组** `g`。每组必须从自己的**有限候选集**里挑且只挑一对
`(gain a, bias b)`，本组所有像素共用这对参数。

整个题面提供**一条舍入规则**与**一对夹黑/夹白阈值** `(black, white)`。
组 `g` 把原值 `x` 变成读数：

```
observed = clamp( round(a_g * x + b_g), black, white )
```

可用的舍入规则（`exposure_judge.ROUNDING_RULES`）：

| 规则 | 含义 |
| --- | --- |
| `half_up` | 就近取整，恰好半格向 +∞ |
| `half_down` | 就近取整，恰好半格向 −∞ |
| `half_even` | 就近取整，恰好半格取偶 |
| `floor` | 向 −∞ |
| `ceil` | 向 +∞ |
| `truncate` | 向 0 |

负增益/负偏置也定义良好：tie 语义在负数侧同样按上表实现。

**重叠校准区**：某些像素同时被多个组读过，这些读数必须由**同一个原值**解释。
**已知原值**可以直接给定，剩下的原值在域内自由。

## 2. 判定语义

一个**参数指派**给每个组挑一对候选参数。若按该指派，每个被观测像素都至少
存在一个原值能解释它的全部读数（并且满足已知原值），该指派就是
**校准一致**的。库保留**所有**校准一致的参数指派，然后把结论量化在这个集合上：

| 结论 | 含义 |
| --- | --- |
| `must_same` | 存在指派允许 `x_p == x_q`，且不存在指派允许 `x_p != x_q` |
| `must_differ` | 存在指派允许 `x_p != x_q`，且不存在指派允许 `x_p == x_q` |
| `both_possible` | 两种关系各被某个指派允许（可以是不同指派） |

关键点：即使参数有多解，不同待核格仍可得出**不同强度**的结论——这正是题面
要求复核的例子。`both_possible` 只表示"两种都还没被排除"，并不表示没有结论：
同组同读数仍可被判定为 `must_same`。

若所有参数指派都不一致，即**无解**：库输出一个**不可再删的小冲突集**
（删掉其中任意一条观测，其余就可解释），并附上可重算的 JSON 请求
`replay_request`，重新喂给库会复现"无解"。已知原值若参与冲突也会被保留。

## 3. 公开 API

```python
import exposure_judge as ej

puzzle = ej.Puzzle(
    groups={
        "L": (ej.ParameterChoice(1, 0),),
        "R": (ej.ParameterChoice(1, 0), ej.ParameterChoice(2, 0)),
    },
    observations=[
        ej.Observation("cal", "L", 4080),
        ej.Observation("cal", "R", 4080),
        ej.Observation("p", "L", 1200),
        ej.Observation("q", "R", 1200),
    ],
    pairs=[("p", "q")],
    rounding="half_up",
    black=16,
    white=4080,
    known_originals={"cal": 4095},
)

report = ej.analyze(puzzle)          # 等价于 ej.Judge(puzzle).analyze()
report.satisfiable                    # True
report.assignments                    # 全部校准一致的参数指派
report.verdict_for("p", "q")          # "both_possible"
report.pairs[0].equal_witness         # 使 x_p == x_q 的完整解释 (Solution)
report.pairs[0].differ_witness        # 使 x_p != x_q 的完整解释 (Solution)
report.summary()                      # 可直接 json.dumps 的字典
```

| 名称 | 作用 |
| --- | --- |
| `ParameterChoice(gain, bias=0)` | 组的候选参数；`int`/`Fraction`/`"a/b"` 字符串/十进制文本浮点都按精确值保存 |
| `Observation(cell, group, value)` | 一条整数读数 |
| `Puzzle(...)` | 完整请求；构造时做全部校验并抛 `ExposureModelError` |
| `analyze(puzzle, max_assignments=MAX_ASSIGNMENTS)` | 返回 `Report` |
| `Judge(puzzle, max_assignments=...)` | 同上，可复用/可调预算 |
| `Report.satisfiable` / `.pairs` / `.assignments` / `.sample` / `.conflict` | 结果 |
| `Report.verdict_for(cell_a, cell_b)` | 直接取某一对的结论 |
| `Report.summary(include_witnesses=True, include_assignments=True)` | 可 `json.dumps` 的报告；关掉后只留计数，适合保留上千个指派时 |
| `PairResult.verdict` / `.equal_possible` / `.differ_possible` / `.equal_witness` / `.differ_witness` | 单对结论与见证 |
| `Solution.parameters` / `.originals` | 一组完整解释（每组参数 + 每格原值） |
| `ConflictCore.observations` / `.known_originals` / `.to_request()` / `.to_puzzle()` | 无解小集与可重算请求 |
| `replay_conflict(core)` | 用小集重建请求并再次判定，返回的报告应为 `satisfiable=False` |
| `verify_solution(puzzle, parameters, originals)` | 独立复核一组解释，返回 `(ok, problems)` |
| `verify_pair_witness(puzzle, pair, want_equal)` | 独立复核某对的同/异见证 |
| `readings_for(...)` / `render(...)` | 按解释重算读数 |
| `puzzle_from_dict(mapping)` | 从 JSON 结构构造 `Puzzle` |
| `candidate_grid(gains, biases)` | 生成候选交叉积 |
| `round_value(value, rule)` / `clamp(value, low, high)` | 精确取整 / 夹取 |
| `TooManyAssignments` | 候选太多、超出穷举保留预算时抛出 |

类型别名常量：`MUST_SAME="must_same"`、`MUST_DIFFER="must_differ"`、
`BOTH_POSSIBLE="both_possible"`、`VERDICTS`、`ROUNDING_RULES`。

## 4. 运行方法

```bash
# 全部测试
python3 -m unittest discover -s tests -v

# 单个模块
python3 -m unittest tests.test_solver -v

# 命令行：读请求 JSON，输出结论 JSON
python3 -m exposure_judge examples/review_ambiguous.json
python3 -m exposure_judge examples/review_conflict.json     # 无解时退出码 1
python3 -m exposure_judge examples/review_ambiguous.json --compact --output -
python3 -m exposure_judge examples/review_ambiguous.json --verdicts-only
cat examples/review_ambiguous.json | python3 -m exposure_judge - --compact

# 演示脚本：打印保留的参数指派、每对结论与见证
python3 examples/demo.py
```

退出码：`0` 至少有一个校准一致的解释；`1` 无解（输出含冲突小集）；
`2` 请求非法或超出预算。

### 请求 JSON 格式

```json
{
  "groups": {
    "L": {"candidates": [[1, 0]]},
    "R": {"gains": [1, 2], "biases": [0]}
  },
  "observations": [
    {"cell": "cal", "group": "L", "value": 4080},
    {"cell": "p", "group": "L", "value": 1200}
  ],
  "known_originals": {"cal": 4095},
  "pairs": [["p", "q"]],
  "rounding": "half_up",
  "black": 16,
  "white": 4080,
  "original_domain": [0, 4095]
}
```

- 每组用 `candidates`（`[gain, bias]` 数组或 `{"gain":…, "bias":…}` 对象）或
  `gains`×`biases` 交叉积给出候选，二选一。
- 增益/偏置可写成精确有理数字符串，如 `"1/3"`。
- 读数和阈值必须是 JSON 整数；浮点数、布尔值会被拒绝（避免静默精度损失）。
- 省略字段的默认值：`rounding="half_up"`、`black=0`、`white=4095`、
  `original_domain=[0, 4095]`、`known_originals={}`、`pairs=[]`。

## 5. 算法与复杂度

1. 对每个 `(组, 候选参数)` 一次性扫过整个原值域，缓存"哪个原值会读成哪个灰度"
   的位集（`_images`）。
2. 以深度优先回溯枚举参数指派；每决定一组，只收窄该组真正读过的像素，
   某个像素可行集一旦变空立即剪枝。
3. 叶子即校准一致的指派；全部保留（受 `max_assignments` 与内部节点预算保护，
   超限抛 `TooManyAssignments` 而不是静默截断）。
4. 每个待核对在上述保留集合上求两种关系的存在性，并给出完整见证。
5. 无解时用两轮"逐条删除仍无解"（先观测、后已知原值）收缩成不可约小集。

像素可行集用 Python 大整数做位集；判定全程无浮点。搜索顺序把共享像素的组放在
相邻位置，只是加速手段，不改变保留集合。

## 6. 验证范围（均已实际执行）

`python3 -m unittest discover -s tests -v` — **94 个测试全部通过**，约 3 秒。

- `tests/test_rounding.py`：六种舍入在正/负、半格/非半格、密集网格上与
  **独立重写的参考实现**逐点比对；夹取端点。
- `tests/test_model.py`：候选去重、舍入规则、阈值次序、读数越界、已知原值越界、
  未观测像素/组、自配对、重复读数、JSON 载入的严格整数与有理数解析等拒绝路径。
- `tests/test_solver.py`：
  - 三种结论各自的最小例；
  - 重叠校准区同一原值约束、已知原值钉住/排除参数；
  - 夹黑夹白造成的饱和歧义（可同可异）；
  - 冲突小集**逐条删除后必可解释**、可重算、可 JSON 序列化；
  - 预算上限与提额（含 `--max-assignments` 命令行旗标）；
  - 见证独立复核（包括篡改见证被检出）；
  - **随机差分测试**：以小原值域随机生成请求（约 70% 从真值渲染以保证可解，
    其余均匀随机），与 `tests/brute_force.py` 中独立实现的枚举逐项比对
    "是否可解 / 保留的指派数 / 每对结论"，并复核每个见证；另对随机无解请求
    验证冲突小集在"删观测量"与"删已知原值"两轴上都不可约。
- `tests/test_scenario.py`：十二位真值规模的端到端场景，包括题面要的
  **"参数多解但各待核格结论强度不同"** 例子（`examples/review_ambiguous.json`：
  保留两组参数指派，六对里出现 `both_possible`、`must_same`、`must_differ`
  三种结论）、重叠区交错、已知原值、无解冲突、CLI 退出码与紧凑输出。

未覆盖/限制：穷举保留全部参数指派，候选数乘积过大时按预算抛
`TooManyAssignments`（这是显式失败而非近似答案）；未实现增量/并发求解；
不对真实底片或外部数据做任何访问。
