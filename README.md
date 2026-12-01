# 打字机覆打取证解释器

给定初始空白纸格、每一步有限的键位候选、横向移纸范围，以及色带、
纠错带和纸面上已辨认的印迹，枚举**所有相容的动作历史**，并对
“某格是否曾经打过指定字符”给出 **必然 / 可能 / 不可能** 的判定与
可独立复演的证据。输入本身矛盾时单列为 `contradiction`。

## 语义模型（逐条对应题面）

| 动作 | 纸带 | 色带 | 纠错带 | 字车 |
| --- | --- | --- | --- | --- |
| `Strike(g)` 正常击打 | 当前格叠放字模 `g` 点阵（最新一层） | 推进 1 格并留下 `g` 的击打印迹 | 不动 | 自动右移 1 列 |
| `Backspace()` 退格 | 不变 | 不变 | 不变 | 左移 1 列 |
| `Correct(g)` 纠错 | 只提走当前格**最近一次仍在的同字模印迹**；其下方旧笔画重新可见 | **完全不改动**（击打印迹保留） | 推进 1 格；有效提起时记录被提字模，无同字模则为无效纠错、不留印迹 | 不动 |

补充规则：

- 落点与字车列必须落在移纸闭区间 `[col_min, col_max]` 内；击打后自动
  右移的新列越界则该动作不相容。
- 纠错只匹配“仍在（未被提走）且字模标识相同”的最新一层；已提起的层
  成为墓碑，不会被再次提起，但仍计入“曾经打过”。
- 两条带各自只有**一个全局起始偏移**，在给定闭区间内整体取值，不能
  逐格另选。带上第 `k` 个观察格命中带序号 `offset + k`，该序号必须
  真实存在且字模标识逐格相等。
- 纸面观察要求与最终可见点阵**逐点相等**：缺观察到的点、或多出点都
  不相容。

## 目录结构

```
typewriter_forensics/
  model.py      # 字模/动作/观察/问题定义（不可变数据模型）
  machine.py    # 抽象机器：状态、单步推进 advance、完整回放 replay
  solver.py     # 结构校验、相容历史枚举、偏移匹配、三态判定与证据
  __init__.py   # 公开 API 导出
tests/          # unittest 测试（69 个用例）
demo.py         # 端到端演示
```

## 公开 API

```python
from typewriter_forensics import (
    # 模型
    Glyph, Strike, Backspace, Correct,
    RibbonObservation, CorrectionObservation, PaperObservation,
    Problem,
    # 机器层
    advance, initial_state, replay, visible_dots, ever_struck,
    State, Layer, Replay, StepTrace,
    # 求解层
    solve, SolveResult, QueryVerdict, Witness, Contradiction,
    NECESSARY, POSSIBLE, IMPOSSIBLE, CONTRADICTION,
)
```

### 构造问题

```python
problem = Problem.create(
    glyphs=[Glyph.of("A", {(0, 0), (1, 0)}),
            Glyph.of("B", {(0, 0), (2, 0)})],
    step_candidates=[                       # 每一步的有限候选
        [Strike("A")],
        [Backspace()],
        [Strike("B")],
        [Backspace()],
        [Correct("B")],
    ],
    move_range=(0, 3),                      # 横向移纸闭区间
    start_column=0,                         # 缺省取 col_min
    ribbon_observation=RibbonObservation(("A", "B")),
    ribbon_offset_range=(0, 0),             # 色带全局起始偏移候选
    correction_observation=CorrectionObservation(("B",)),
    correction_offset_range=(0, 0),         # 纠错带全局起始偏移候选
    paper_observations=[PaperObservation(0, frozenset({(0, 0), (1, 0)}))],
    queries=[(0, "A"), (0, "B")],
)
```

### 求解与读取结论

```python
result = solve(problem)

result.status                 # "ok" 或 CONTRADICTION
result.compatible_histories   # 全部相容动作历史（元组）
result.contradictions         # 矛盾输入的代码与说明（Contradiction 列表）
result.verdict_of(0, "B")     # NECESSARY / POSSIBLE / IMPOSSIBLE

for q in result.queries:
    q.yes_witness             # 一条“曾打过”的可复演证据（可能为 None）
    q.no_witness              # 一条“未曾打过”的可复演证据（可能为 None）
```

每个 `Witness` 携带：

- `actions`：相容动作历史；
- `ribbon_offset` / `correction_offset`：该历史采用的两带全局偏移；
- `replay`：`replay(problem, actions)` 的完整结果，含逐步 `StepTrace`
  （字车前后位置、带格序号、是否有效纠错、提走了哪个字模）；
- `final_visible`：各观察列的最终可见点阵；
- `ever_struck_map`：各询问在该历史下的“曾经打过”布尔值。

机器层可单独使用：`advance(problem, state, step_index, action)` 返回
`(新状态, None)` 或 `(None, 错误码)`；`replay(problem, actions)` 从
初始空白状态完整回放。

## 运行方法

环境：Python 3.11.6，仅使用标准库，无第三方依赖、无需安装。

```bash
# 运行全部测试
python3 -I -m unittest discover -s tests -v

# 端到端演示
python3 -I demo.py
```

`-I` 以隔离模式运行，忽略当前目录的第三方模块与环境变量，避免同名
模块注入。

## 验证范围

测试位于 `tests/`，共 69 个用例，覆盖：

- **机械语义**（`test_machine.py`）：击打的叠层/色带推进/字车右移、
  退格只移字车、纠错提走最新同字模层并令旧笔画重现、无效纠错仍推进
  带、墓碑层不被重复提起、同点阵不同字模、移纸上下界越界剪枝、候选
  非法拒绝、多列互不干扰。
- **两带与全局偏移**（`test_tapes.py`）：偏移窗口命中、偏移超出已用
  带长被拒、观察不符判矛盾、无效纠错造成的带格错位、两带偏移相互
  独立。
- **三态判定与纸面观察**（`test_solver_verdicts.py`）：必然/可能/
  不可能、纠错提起后“曾经打过”仍成立、点阵多点/缺点均矛盾、纸面观察
  在分支中锁定历史、同点阵异字模只能判可能、色带证据补足纸面无法
  区分的字模标识。
- **交错序列**（`test_interleaving.py`）：多列覆打、退格-纠错-重打
  交错、历史枚举计数、边界剪枝、逐步轨迹的带格序号与字车位置。
- **边界情况**（`test_edge_cases.py`）：连续纠错逐层提起、无效纠错对
  偏移对齐的影响、偏移多解、零步空纸、历史容量上限下结论仍稳健、
  纯退格链、多个询问的必然/可能/不可能并存。
- **矛盾输入单列**（`test_contradictions.py`）：空候选、非法移纸
  范围、起始列越界、未知字模（动作/询问/两带观察）、观察列越界、
  非法偏移区间、重复字模名、结构矛盾与观察层矛盾的区分。
- **证据可复演**（`test_evidence.py`）：每条证据都能用同一动作历史
  独立回放并复现带印迹与可见点阵，yes/no 双向证据与结论一致。
- **独立交叉校验**（`test_crosscheck.py`）：用 `itertools.product`
  全枚举 + 独立偏移扫描实现的朴素预言机，与生产求解器比对相容历史
  集合和全部三态结论，避免单一实现自证。

所有结论均以实际执行的断言为依据；合成数据全部在测试与演示内本地
构造，不读取任何外部凭据，也不进行网络访问。
