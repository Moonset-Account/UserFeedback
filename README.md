# 内部取证核定库

面向内部取证培训的虚构设备 / 事件卡核定工具。给定最多 **8 个可选事件**、
硬性的设备先后记录，以及按共同记录介质归组的来源陈述，库通过**完整穷举**
全部可行时序，区分：

- **必然发生**的事件；
- **必然未发生**的事件；
- **未定**事件；
- **仍可能不可靠**的来源组；

并在两类冲突下分别上报：

- `hypothesis_conflict`（假设与证据冲突）：每条陈述单独都能成立，但要让
  全部证据相容必须**同时排除两个或更多来源组**，违反“至多一组不可靠”；
- `evidence_contradiction`（证据矛盾）：硬性记录自相矛盾（成环），或存在
  在硬性记录下永远无法成立的陈述。

## 建模约定

一个**场景** = 实际发生的事件子集 + 该子集满足硬性先后的一个全序。

- 硬性设备先后记录恒为真；未发生的事件不参与排序。
- 来源按记录介质归组，假设**至多一组整体不可靠**：场景可行当且仅当
  被违反的陈述所属的组集合不超过 1 个。
- 时序陈述在其引用事件未发生时按**空真**处理；`exactly_one` 是关于发生
  数量的陈述，不存在空真。
- “陈述单独成立”要求存在一个让它**非空真**成立的场景（时序陈述的全部
  引用事件都发生；`exactly_one` 要求恰有一个清单事件发生），避免空场景
  掩盖恒假陈述。
- 事件不超过 8 个，因此直接穷举所有发生子集（至多 256 个）与每个 DAG 的
  全部拓扑序，结论完整、无启发式；8 事件实测全量分析约 0.35 秒。

### 三类陈述

| 工厂函数 | 含义 | 成立条件 |
| --- | --- | --- |
| `exactly_one(events)` | 恰有一个发生 | 清单中恰有 1 个事件发生 |
| `at_least_k_before(k, target, checklist)` | target 之前至少完成 k 项 | target 发生时，清单中在其前面的去重事件数 ≥ k；target 未发生则空真 |
| `order_pair(earlier, later)` | 两事件先后 | 两者都发生时 earlier 严格早于 later；任一未发生则空真 |

## 公开 API

```python
from forensics import (
    Case, SourceGroup, Statement,
    exactly_one, at_least_k_before, order_pair,
    OK, HYPOTHESIS_CONFLICT, EVIDENCE_CONTRADICTION,
    ForensicsError,
)
```

- `Statement`：不可变陈述对象，方法 `satisfied_by(position: dict[str, int]) -> bool`。
- `SourceGroup(group_id, statements)`：不可变来源组，`group_id` 不可重复。
- `Case(events, hard_edges=(), groups=())`：不可变核定案例。
  - `case.analyze() -> AnalysisResult`
  - `case.with_trusted_order(earlier, later) -> Case`：新增可信时序，
    返回新案例用于重算，原案例不变。
- `AnalysisResult`（不可变）字段：
  - `status`：`OK` / `HYPOTHESIS_CONFLICT` / `EVIDENCE_CONTRADICTION`
  - `necessary_occurred` / `necessary_absent` / `undetermined`：`frozenset[str]`
  - `possible_unreliable`：仍可能不可靠的来源组 `frozenset[str]`
  - `all_reliable_feasible`：全部来源同时可靠是否存在可行场景
  - `min_unreliable`：场景层面观察到的最小违反组数
  - `feasible_scenarios`：满足“至多一组不可靠”的场景总数
  - `unsatisfiable_statements`：硬性记录下恒假的陈述（证据矛盾时）
  - `hard_cycle`：硬性记录是否成环
  - `witnesses`：各类结论的见证全序（不可靠组见证、冲突见证等）
  - `format_report() -> str`：中文文字报告

输入不满足约束（事件超过 8 个、重复事件名 / 组 id、引用未知事件、
`k` 越界、空清单、自反先后等）时抛出 `ForensicsError`。

## 运行方法

```bash
# 运行全部测试
python3 -m unittest discover -s tests -v

# 端到端演示
python3 demo.py
```

仅使用 Python 3.11 标准库，无第三方依赖，无需联网。

## 验证范围

测试位于 `tests/`，共 36 个用例，全部通过本地实测：

- `test_basic_adjudication.py`
  - 三类陈述组合下的核定分类与可行场景统计；
  - 每个来源组作为“唯一不可靠组”的见证必须违反该组且满足其余组与硬序；
  - 交错时序枚举，并用测试内独立枚举器交叉核对场景总数；
  - `with_trusted_order` 重算后可行空间收窄、原案例保持不变；
  - 结果对象不可变。
- `test_conflicts.py`
  - 四组构造下任何单组排除都无法相容 → `HYPOTHESIS_CONFLICT`，且每条陈述
    单独可成立；
  - 两组方向互斥但单组排除即可相容时仍为 `OK`，两组均列入可能不可靠；
  - 硬性记录成环、与硬序反向的先后陈述、硬链下不可能达成的 k 值 →
    `EVIDENCE_CONTRADICTION`，并区分于假设冲突；
  - 恒假陈述分属两组时归证据矛盾而非假设冲突。
- `test_boundaries.py`
  - 单元素 `exactly_one`、k 等于清单长度、target 出现在清单中、清单去重、
    空场景计数（无来源时 2 事件共 5 个场景）；
  - 8 事件上限全量穷举可完成；
  - 全部输入校验分支（重复事件 / 组、未知引用、k 越界、空清单、自反先后、
    布尔值冒充 k 等）。
- `test_forced_outcomes.py`
  - 库的必然发生 / 必然未发生 / 未定分类与独立枚举器在每个场景上的结论一致；
  - 硬性记录导致恒假陈述时如实上报证据矛盾；
  - 互斥方向组的单组不可靠语义与可能不可靠组名单。

### 已知建模边界

- 在“至多一组不可靠 + 空场景可行”的语义下，若某事件仅靠单一来源组的
  发生类陈述约束，该组可以作为唯一不可靠组容纳空场景，因此该事件不会被
  判为必然发生；要得到必然发生 / 必然未发生，需要让相反场景同时违反两个
  不同组。测试中通过独立枚举器对这一点做了显式核对。
- 穷举复杂度随事件数指数增长，8 个事件为设计上限；超出上限直接拒绝输入。
