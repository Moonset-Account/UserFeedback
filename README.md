# 假名索引发布审核模块（release_review）

目录维护者外借"保留排序的假名索引"前的发布审核工具。输入已知的公开顺序约束、
外借版中并列的排序组、以及若干已公开的实名锚点，推算每个假名行仍可能对应的
实名集合，并据此决定是否放行。

## 模型

- 真实记录与假名**一一对应**（双射），记录总数最多 **14** 条。
- 外借版由若干**排序组**构成：组间严格先后，组内并列。
- 公开顺序约束 `(a, b)` 表示实名 `a` 排在 `b` 之前，构成偏序；
  **未明确比较的记录不规定先后**。
- 一个"全局对应"是 假名行 → 实名 的双射，且满足：若 `a < b` 是公开约束，
  则 `a` 所在组严格早于 `b` 所在组；锚点必须被满足。
- 每行的"仍可能对应的实名" = 出现在至少一个可行全局对应中的实名。

求解为精确算法：以已放置记录集合的位掩码为状态做前向/后向动态规划，
候选集合与状态判定均为精确结果（非采样、非近似）。

## 公开 API（`release_review.py`）

### `review_release(records, order_constraints, groups, anchors=None, min_candidates=2) -> ReviewResult`

- `records`：实名记录列表（≤ 14，不重复）。
- `order_constraints`：公开顺序约束 `[(之前, 之后), ...]`。
- `groups`：外借版排序组 `[[假名, ...], ...]`，按外借版顺序排列；
  全部假名须与实名一一对应。
- `anchors`：已公开锚点 `{假名: 实名}`，本身须一一对应。
- `min_candidates`：规定人数；任一行候选少于此数即阻止发布（默认 2）。

输入结构畸形（未知名字、重复、数量不符、`min_candidates < 1` 等）抛 `ValueError`。

### `ReviewResult`（只读数据类）

| 字段 | 含义 |
| --- | --- |
| `status` | `"infeasible"`（无任何可行对应）/ `"unique"`（唯一可识别）/ `"ambiguous"`（存在歧义） |
| `approved` | 是否放行；`infeasible` 一律不放行，否则要求每行候选数 ≥ `min_candidates` |
| `candidates` | `{假名: 仍可能对应的实名元组}`；`infeasible` 时各行为空 |
| `examples` | 可复核的全局对应示例：`ambiguous` 给两个不同示例，`unique` 给唯一对应，`infeasible` 为空 |
| `blocking_rows` | 候选数少于规定人数、导致阻止发布的行 |
| `min_candidates` | 本次审核使用的规定人数 |

**情形区分**：没有任何可行对应（`infeasible`，含约束成环、锚点与约束冲突等）
与唯一可识别（`unique`）分别处理，二者状态、候选输出与示例均不同。

### `check_correspondence(records, order_constraints, groups, anchors, assignment) -> bool`

独立复核一个全局对应是否满足双射、锚点与全部公开顺序约束，
可用于验证 `examples` 中返回的示例。

### 常量

`MAX_RECORDS = 14`、`STATUS_INFEASIBLE`、`STATUS_UNIQUE`、`STATUS_AMBIGUOUS`。

## 运行方法

```bash
# 运行测试（Python 3.11，无第三方依赖）
python3 -m unittest discover -s tests -v
```

使用示例：

```python
from release_review import review_release

res = review_release(
    records=["a", "b", "c"],
    order_constraints=[("a", "b")],
    groups=[["p1"], ["p2"], ["p3"]],
    anchors={"p3": "b"},
    min_candidates=2,
)
print(res.status)        # ambiguous
print(res.candidates)    # {'p1': ('a', 'c'), 'p2': ('a', 'c'), 'p3': ('b',)}
print(res.approved)      # False（p3 只剩 1 个候选，少于规定人数 2）
print(res.blocking_rows) # ('p3',)
print(res.examples)      # 两个可复核的不同全局对应
```

## 验证范围

测试（`tests/test_release_review.py`，全部使用本地合成数据、离线运行）覆盖：

- **正常场景**：偏序下各行候选、并列组候选一致、锚点收窄候选、
  锚点落在并列组内等交错情形。
- **边界**：1 条记录、14 条上限（无约束/全链/并列+锚点混合）、
  `min_candidates` 等于候选数的临界放行、规定人数为 1 时唯一对应可放行。
- **情形区分**：约束成环、锚点与顺序约束冲突 → `infeasible`；
  全链约束 → `unique`；两者明确分别处理。
- **阻止发布**：任一行候选少于规定人数时 `approved=False` 且列出 `blocking_rows`。
- **示例可复核**：`ambiguous` 时两个示例互不相同，且均通过
  `check_correspondence` 独立复核；篡改的对应会被复核拒绝。
- **随机交叉验证**：60 个 n ≤ 7 的随机用例（随机偏序密度、随机分组、
  可行/随机锚点、随机规定人数），与暴力枚举全部双射的参照实现精确比对
  候选集合、状态、放行判定与 `blocking_rows`。
- **输入校验**：超上限、重名、未知名字、假名数量不符、锚点非一一对应、
  非法 `min_candidates` 均抛 `ValueError`。

实测结果：`Ran 25 tests ... OK`（Python 3.11.6）。
