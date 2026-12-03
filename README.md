# 集合通信对齐迭代封装器（alignment_wrapper）

训练各副本分到数量不同的变长微批，而通信层要求各副本按**相同顺序**发起集合通信调用。
本模块为一个优化步生成对齐计划：副本耗尽后自动生成只参与对齐的**空步骤 / 补齐调用**，
所有副本都完成后整个优化步才结束；若给定调用顺序本身冲突，则报错并指出涉及的组。

纯标准库实现，Python 3.11.6，无第三方依赖。

## 模型与语义

- **组（group）**：命名的副本集合（成员为副本下标）。组 `g` 的第 `k` 次集合调用是一个
  融合事件，要求 `g` 的每个成员各发出一次调用。
- **微批（microbatch）**：声明其通信阶段（按调用顺序排列的组名序列）与计入损失的有效元素数。
- **补齐（padding）**：组 `g` 的每个成员调用次数必须一致；真实调用不足的成员在耗尽后
  以补齐调用补足差额（排在全部真实调用之后，有效元素计 0）。
- **交错规则**：成员互不相交的组之间无顺序约束，可自由交错；共用成员的组由成员位置
  对齐强制保持一致的相对次序。
- **冲突判定**：贪心模拟发射全局事件序列（可发射性单调，故该模拟是完备的——
  只要存在合法顺序就能找到）。无法推进时，对剩余事件构建偏序图并用 Tarjan SCC
  找出环，环上事件所属的组即为冲突组，通过 `AlignmentConflictError.groups` 报告。
- **空输入副本**：没有微批的副本不会提前离开——它获得所需的全部补齐调用与空步骤，
  一直参与到最后一个轮次，其他副本不会因等待集合通信而卡住。

## 公开 API

| 名称 | 说明 |
| --- | --- |
| `Microbatch(stages=(), valid_elements=0, kind=None)` | 微批：`stages` 为按序的组名元组，`valid_elements` 为计入损失的有效元素数（≥0） |
| `align_microbatches(groups, replica_sequences) -> AlignmentPlan` | 核心函数。`groups` 为 `{组名: 成员下标集合}`；`replica_sequences` 为每副本的微批可迭代序列（接受生成器，各消费一次） |
| `AlignmentWrapper(groups, replica_sequences)` | 迭代封装器。`.plan()` 计算并缓存计划；`for round_steps in wrapper` 逐轮迭代 |
| `AlignmentPlan` | `.replicas` 各副本计划；`.global_order` 融合后的全局调用序列 `(组名, 出现序号)`；`.total_valid_elements`；`.rounds`；`.iter_rounds()` 逐轮产生每副本的 `Step` 或 `None` |
| `ReplicaPlan` | `.calls` 有序的真实+补齐调用；`.real_calls` / `.padded_calls`；`.steps` 真实步骤后接空步骤；`.valid_elements` 有效元素总数（补齐不计） |
| `Call` | `.group`、`.padded`（是否补齐）、`.microbatch_index`（补齐为 `None`） |
| `Step` | `.kind`（`"real"` / `"empty"`）、`.calls`、`.microbatch_index`、`.valid_elements` |
| `AlignmentConflictError` | 顺序冲突异常，`.groups` 为涉及的组名（排序后元组） |

非法输入（未知组、非成员调用该组、非法成员下标、负的有效元素数、非 `Microbatch` 项）
抛出 `ValueError` / `TypeError`。

### 示例

```python
from alignment_wrapper import AlignmentWrapper, Microbatch

groups = {"all": {0, 1}}
seqs = [
    (Microbatch(("all",), v) for v in (3,)),        # 副本 0：1 个微批
    (Microbatch(("all",), v) for v in (4, 6, 8)),   # 副本 1：3 个微批
]
wrapper = AlignmentWrapper(groups, seqs)
plan = wrapper.plan()
plan.global_order                      # (("all", 1), ("all", 2), ("all", 3))
plan.replicas[0].padded_calls          # 2 个补齐调用，valid_elements 仍为 3
plan.replicas[1].valid_elements        # 18
for round_steps in wrapper:            # 3 轮；副本 0 以空步骤参与后两轮
    ...
```

## 运行方法

```bash
cd <工作区根目录>
python3 -m unittest discover -s tests -v
```

## 验证范围（tests/test_alignment_wrapper.py，20 个用例，全部实测通过）

- **正常场景**：等长序列零补齐、全局顺序与有效元素总数；变长序列耗尽副本产生补齐调用；
  多阶段微批按出现序号匹配；无通信阶段的微批仍计入有效元素。
- **边界**：空输入副本全程以空步骤参与、不提前离开；全部副本为空；零副本；
  成员仅因他组调用而需补齐。
- **交错**：互不相交的组自由交错且不互相强制补齐；共用成员的两个组保持一致次序；
  三组队链式次序传播。
- **冲突**：两组次序颠倒、三组环、补齐被迫逆序三类冲突均抛出
  `AlignmentConflictError` 且 `.groups` 精确列出涉及组；不相交组上的"颠倒"模式不报错。
- **输入形态**：生成器输入、封装器迭代与计划缓存；各类非法输入的异常校验。
- **一致性不变量**（`assert_global_consistency`，在多个用例上断言）：每副本调用序列是
  `global_order` 的子序列；每组每次出现恰由每个成员调用一次；真实调用保持微批顺序；
  补齐调用全部位于真实调用之后。

## 假设与限制

- 补齐调用一律排在副本真实调用之后（对应"副本耗尽时生成空步骤"）；因此"真实顺序 +
  末尾补齐"仍成环的情形判定为给定顺序本身冲突并报告。
- 空步骤内补齐调用的分块（尽量均摊到缺失的迭代槽位）只是展示层；权威对齐关系由
  `calls` 与 `global_order` 定义。
- 封装范围为一个优化步；全局顺序在多种合法线性化中取确定性的贪心结果。
