# routing_tree — 期望取值成本最低的路由决策树生成库

面对一组**可短路的订阅表达式**，事件路由器需要在运行时逐个读取事件属性
（每次读取都有成本），并在确定收件组后立即停止。本库在给定**有限属性域、
可行事件、收件组标签和有理权重**的前提下，离线生成一棵可执行的决策树，
精确决定全部收件组，并使**期望取值成本最低**。

全程使用 `fractions.Fraction` 做精确有理运算，不使用浮点。

## 形式化模型

- 每个属性有一个有限、互不重复的取值域。
- 可行事件是覆盖全部属性的完整赋值；部分取值组合可以被消息模式排除
  （即不作为可行事件出现），决策树在这些组合上没有对应分支。
- 每个可行事件携带一个可哈希的收件组标签（多个收件组用 `frozenset`）。
- 每个事件有一个非负有理**权重**（允许零权重，权重总和必须严格为正）。
- 每个属性有一个非负有理**读取成本**。
- 在一条根到叶子的路径上，每个属性至多读取一次；读过的值可被路径上的
  后续判断复用，不重复计费。

目标：在全部可行事件上路由结果与标签完全一致的决策树中，最小化加权总成本

```
weighted_cost = Σ_事件 (该事件根到叶子路径的读取成本之和) × 事件权重
```

期望成本（每单位权重）= `weighted_cost / 权重总和`。

## 算法

带记忆化的子集动态规划，状态为"与已观测取值相容的可行事件子集"：

1. 若子集内所有事件（含零权重事件）的收件组标签一致，形成零成本叶子——
   即使尚有属性未知，所有可能补全的收件组已经相同，立即停止。
2. 否则枚举一个尚未读取的属性，按其取值分裂为子问题，递归求解。
3. 分裂的加权成本 = 属性单次读取成本 × 子集权重和 + 各子树加权成本之和，
   取总成本最低的属性；同成本按属性名稳定决胜，保证输出确定。
4. 单值划分（不提供信息）跳过；不存在任何合法分裂却标签不一致时，
   说明输入本身不可行（不同收件组的事件在全部属性上投影重合），抛出
   `ValueError`。

**零权重事件的处理**：叶子正确性是硬约束（叶子内所有事件标签必须一致，
零权重事件才能被精确路由）；而读取成本只按子集权重和收取，纯零权重
子集的权重和为 0，因此仅为区分零权重事件而做的分裂加权成本为 0，
不会抬高任何正权重路径的期望成本。零权重但合法的事件由此被正确路由。

## 公开 API

### `routing_tree.model`

| API | 说明 |
| --- | --- |
| `build_tree(domains, events, labels, weights=None, costs=None)` | 生成最优决策树，返回 `Node` 或 `Leaf`，每个节点带精确的 `weighted_cost`。 |
| `route(tree, event)` | 在树上路由一个事件，返回收件组标签。 |
| `explain(tree, event)` | 返回完整决策轨迹：`label`、`cost`、`read`（读取顺序）、`path`、`leaf`。 |
| `expected_cost(tree, total_weight=None)` | 给总权重时返回期望值 `weighted_cost/total_weight`；缺省返回加权总成本。 |
| `format_tree(tree)` | 把树渲染成可读的缩进文本。 |
| `Leaf(label, weighted_cost=0)` | 叶子数据类（frozen dataclass）。 |
| `Node(attribute, branches, attribute_cost, weighted_cost)` | 内部节点数据类，`branches` 按属性域顺序排列。 |
| `InfeasibleEventError` | 待路由事件在某个已观测节点命中不存在的分支时抛出。 |

权重与成本接受 `int`、`Fraction` 或可解析的分数字符串（如 `"1/3"`）。

### `routing_tree.subscriptions`

把"订阅表达式 → 收件组标签"显式建模为**带短路的谓词**：

| API | 说明 |
| --- | --- |
| `attribute_equals(attr, value)` / `attribute_in(attr, allowed)` | 基础属性谓词。 |
| `all_of(*preds)` / `any_of(*preds)` | 短路逻辑与 / 或，按顺序求值。 |
| `negate(pred)` | 逻辑非。 |
| `labels_for_events(events, subscriptions)` | 对每个事件求值全部订阅，返回 `frozenset` 收件组标签序列（空集合表示无订阅命中，仍是合法标签）。 |
| `AccessRecorder(event)` | 包装事件并记录属性被读取的顺序与次数，用于直接断言短路行为。 |

## 快速示例

```python
from fractions import Fraction
from routing_tree import build_tree, route, explain, expected_cost, format_tree
from routing_tree import attribute_equals, all_of, labels_for_events

domains = {"region": ("cn", "eu"), "tier": ("vip", "normal")}
events = [
    {"region": "cn", "tier": "vip"},
    {"region": "cn", "tier": "normal"},
    {"region": "eu", "tier": "vip"},
    {"region": "eu", "tier": "normal"},
]
subscriptions = {
    "cn-news": attribute_equals("region", "cn"),
    "vip": all_of(attribute_equals("region", "cn"),
                  attribute_equals("tier", "vip")),
}
labels = labels_for_events(events, subscriptions)
weights = [Fraction(1, 2), 2, 3, Fraction(1, 3)]
costs = {"region": Fraction(1, 4), "tier": Fraction(2, 3)}

tree = build_tree(domains, events, labels, weights, costs)
print(format_tree(tree))
print(route(tree, events[0]))                       # frozenset({'cn-news', 'vip'})
print(explain(tree, events[0])["read"])             # 实际读取的属性序列
print(expected_cost(tree, sum(weights)))            # 精确分数的期望成本
```

## 运行方法

环境：Python 3.11.6，仅使用标准库，无需安装任何依赖。

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围

所有测试只使用本地合成数据，离线运行，不接触真实账户、设备或外部系统，
也不包含任何攻击、漏洞利用或绕过性质的内容。

`tests/` 下两个文件共 38 个测试方法：

- **黄金用例（手算成本）**：高成本高信息量属性 vs 低成本噪声属性的权衡，
  断言根选择、加权总成本（4480 / 3200 等）与独立暴力求解器一致。
- **精确有理数**：分数权重与分数成本全程不出现浮点，成本守恒。
- **提前停止**：所有可能补全的收件组相同时立即出叶子，即使尚有属性未知；
  部分分支在读取部分属性后提前停止。
- **零权重事件**：零权重但合法的事件被精确路由到自己的收件组；其分裂
  加权成本为 0，不增加正权重路径费用；全零权重输入被拒绝。
- **被排除的取值组合**：分支只覆盖可行取值；在已观测节点命中缺失分支时
  抛出 `InfeasibleEventError`；缺失属性抛出 `KeyError`。
  决策树的固有边界：若被排除组合的每个观测前缀都与某个可行事件重合，
  树无法识别其"不可行"，会按重合前缀路由到对应叶子。
- **输入校验**：空域、域内重复值、越域取值、属性缺失、重复事件赋值、
  负权重 / 负成本、长度不一致、非法分数字符串、不可哈希标签、空事件集。
- **随机交叉验证（100 + 40 个合成实例）**：生产 DP 与一个**独立实现、
  不共享记忆化**的递归暴力枚举器逐实例比较最优加权成本；同时逐事件断言
  路由标签正确、路径无重复读取、加权成本守恒、重复构造结果确定。
- **零成本属性**：读取成本为 0 时仍能精确区分全部收件组。
- **订阅短路**：用 `AccessRecorder` 直接断言 `all_of` / `any_of` 的读取
  顺序与短路次数，以及与 `build_tree` 的端到端集成。

## 安全说明

本库只实现题面规定的**防御性**路由决策：输入校验、精确路由与成本优化，
不生成、不执行任何利用、入侵、攻击或规避载荷。
