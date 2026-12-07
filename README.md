# hearing_terms — 听证小组公开稿生成库

为若干听证小组的有序检索词表生成一份可交外部校对的**公开稿**。公开稿必须是
每个被计入小组原词串的**子序列**，并且该小组能给出一条**不删除受保护锚词**、
只在允许位置删词的合法对齐。库从所有候选稿中选出**保留总权重最高**、且至少被
指定数量小组支持的稿子；权重相同时依次优先**更长**、**词序字典序更小**的版本。

全部实现仅依赖 Python 3.11 标准库，全部数据为本地合成输入，不联网、不访问真实
账户或设备、不包含任何攻击性或利用性代码。

## 规则定义

对每个小组（位置从 0 开始）：

- `words`：有序词串，同一个词可以出现多次，每次出现各占一个位置。
- `deletable_positions`：允许删除的位置；不在其中的位置为**强制保留位置**。
- `anchor_positions`：受保护锚词位置。锚词即使出现在允许删除集合中也必须保留。
- 合法对齐 = 一个严格递增的原位置元组，满足：
  1. 对应词按顺序恰好组成公开稿（即公开稿是原串的子序列）；
  2. 所有强制位置（非可删位置 ∪ 锚词位置）都被保留，删除只发生在
     `deletable_positions - anchor_positions` 上。
- 同一小组对同一稿子可能有多条对齐（重复词导致），但**只贡献一票**。

选择规则（在支持者数量 ≥ `min_groups` 的候选稿中）：

1. 总权重最高；
2. 权重相同则词数更多（更长）；
3. 再相同则词串元组字典序更小（Python 字符串按 Unicode 码位比较）。

## 公开 API

```python
from hearing_terms import (
    Group,            # 小组定义（frozen dataclass）
    DraftResult,      # 选择结果（稿子、权重、小组、原位置）
    generate,         # 主入口：选择最优公开稿
    supports,         # 某小组是否存在合法对齐
    all_alignments,   # 枚举某小组对某稿的全部合法对齐
    legal_drafts,     # 枚举某小组的全部不同合法稿（含规范对齐）
    word_weight_scorer,   # 按词权重表构造打分器
    HearingTermsError, InvalidGroupError, InvalidInputError,
)
```

### `Group(name, words, deletable_positions, anchor_positions=())`

- `words` 接受 `tuple[str, ...]` 或 `list[str]`，内部规范化为元组；位置集合规范化
  为 `frozenset[int]`。
- 位置越界、空词串、空名称会抛 `InvalidGroupError`。
- 属性：`mandatory_positions`（强制保留位置）、`optional_positions`（可留可删位置）。

### `generate(groups, min_groups, scorer=None, *, max_candidates=1_000_000)`

- `scorer: Callable[[tuple[str, ...]], float]`：把稿子映射为总权重。缺省为每个词
  出现记 1.0 分；`word_weight_scorer(weights)` 按全局词权重表求和（重复词逐次计分，
  未登记词按 1.0），也可传入自定义打分器。
- 返回 `DraftResult`：
  - `draft: tuple[str, ...]`：选中的公开稿；
  - `score: float`：总权重；
  - `supporting_groups: tuple[str, ...]`：支持小组名（已排序）；
  - `positions: dict[str, tuple[int, ...]]`：每个支持小组的**规范对齐**，即该小组
    对该稿字典序最小的合法原位置元组；全部对齐用 `all_alignments` 获取。
- 没有任何稿子达到阈值时返回 `None`；小组重名、阈值非法、候选数超限时抛
  `InvalidInputError`。

### 辅助函数

- `supports(group, draft) -> bool`：是否存在至少一条合法对齐（早停回溯）。
- `all_alignments(group, draft) -> list[tuple[int, ...]]`：全部合法对齐，按位置
  元组字典序返回；不合法时返回 `[]`。
- `legal_drafts(group) -> dict[draft, canonical_positions]`：枚举该小组所有不同
  合法稿，天然完成"同组多对齐一票"的去重。

## 运行方法

```bash
# 运行全部测试（题目指定命令）
python3 -m unittest discover -s tests -v

# 端到端合成数据演示（隔离模式，不加载 site-packages / 环境变量路径）
python3 -I examples/demo.py
```

## 实现说明与复杂度

- 单个小组的合法稿数量至多为 `2^k`，`k` 为可选位置数；通过保留/排除每个可选位置
  回溯生成，强制位置（含锚词）恒保留。候选稿总数受 `max_candidates` 保护。
- 对齐判定与枚举采用带回溯的子序列匹配，跳过区间内一旦出现强制位置即剪枝。
- 结果对小组输入顺序不敏感：支持小组排序输出，平局键只依赖稿串本身。

## 验证范围

`tests/` 下 34 个用例全部基于本地合成数据，覆盖：

| 测试文件 | 覆盖内容 |
| --- | --- |
| `test_basic_selection.py` | 多小组阈值（2/3）投票、骨架回退、无可达稿返回 `None`、重复词同组一票与规范位置 |
| `test_anchors_and_alignments.py` | 锚词即使可删也必须保留、非可删位置不可跳过、强制/可选位置交错、全部对齐枚举、空稿 |
| `test_tie_breaks.py` | 权重优先于长度、等权取更长、等长取字典序更小、元组逐位比较、中文按码位、重复词逐次计分 |
| `test_edge_cases.py` | 零权重、唯一共享空稿、单小组、未知词默认权重、列表入参规范化、全部输入校验、候选上限 |
| `test_synthetic_properties.py` | 固定随机种子生成 6 个带共享骨架的小组；用独立暴力枚举（全位置子集）交叉验证合法稿集合、每条对齐的合法性、投票计数、胜者键及结果确定性 |

所有断言均以实际执行为准：`python3 -m unittest discover -s tests -v` 实测
`Ran 34 tests ... OK`；`python3 -I examples/demo.py` 实测输出最优稿、小组与原位置，
并验证锚词被删时对齐枚举返回空列表。
