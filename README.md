# 布尔表达式发布前验收库（`boolean_acceptance`）

## 背景与安全边界

业务允许对外公开规则本身的真假（布尔结果），但**不允许观察者从求值耗时
额外推断隐私标记**。本库在发布前对布尔表达式做本地、离线的时序侧信道
验收：固定同一组公开输入与同一个公开布尔结果，比较不同秘密赋值下
观察者可见的**成本分布**是否完全一致。

- 只做防御性判断：计算精确成本分布并报告是否存在额外披露及证据。
- 不包含、不生成、不执行任何利用、入侵、攻击或规避载荷。
- 全部输入为本地合成数据，不访问网络、真实账户、设备或外部系统，
  不读取任何凭据，仅依赖 Python 3.11 标准库（无需安装依赖）。

## 成本与求值模型

1. **叶节点成本由输入给定**：`Leaf(name, cost)`，成本为非负整数。
2. **共享子式按节点身份去重**：同一节点对象在表达式中可出现多次；
   同一次请求内只有首次被求值时计费，之后复用免费（结果同样记忆化）。
   不同节点即使绑定同一变量名，也分别计费。
3. **短路节点 `AND` / `OR`**：构造时给定 `left_first_prob`（精确
   `fractions.Fraction`，也接受 `int` 与分数字符串），表示本次请求先算
   左子式的概率；先算右子式的概率为 `1 - left_first_prob`。短路成立时
   跳过另一侧，被跳过子树不产生任何成本。概率边界 `0` 与 `1` 合法，
   分别表示固定先右、固定先左。
4. **`NOT` 节点**：先算子节点再取反，不短路、不随机、自身无成本。
5. 内部节点本身不计成本，可见成本只来自实际被求值的叶节点。

## 精确分布算法

设表达式中有 `g` 个不同的 AND/OR 节点。一次请求中每个短路节点独立做
一次左先/右先选择，共 `2^g` 种执行计划：

- 计划概率 = 各节点选择概率的乘积，用 `Fraction` 精确表示，全程无浮点；
- 对每个计划执行一次带记忆化的递归求值，得到布尔结果与该计划总成本；
- 按总成本聚合概率，得到 `成本 -> 概率` 的精确分布。

因此时间复杂度为 `O(2^g · n)`（`n` 为不同节点数），适用于发布前对
小规模规则的穷尽验收；概率为 0 的计划自然聚合为零权重。

## 公开 API

### 建模（`boolean_acceptance.model`，包根直接导出）

| API | 说明 |
| --- | --- |
| `Leaf(name: str, cost: int)` | 布尔变量叶节点，成本非负整数 |
| `AND(left, right, left_first_prob=1/2)` | 逻辑与短路节点 |
| `OR(left, right, left_first_prob=1/2)` | 逻辑或短路节点 |
| `NOT(operand)` | 逻辑非节点 |
| `Gate` / `NotNode` / `Node` | 节点类型与联合类型 |
| `collect_nodes(root)` | DFS 收集全部可达节点（按 uid 去重），含环检测 |
| `collect_variables(root)` | 可达变量名集合（`frozenset[str]`） |
| `leaf_count(root)` / `gate_count(root)` | 不同叶节点 / 短路节点计数 |

节点为冻结 dataclass，构造时分配唯一 `uid`，共享子式通过复用同一对象表达。

### 求值与分布（`boolean_acceptance.evaluation`）

| API | 说明 |
| --- | --- |
| `evaluate(root, assignment) -> Evaluation` | 返回公开结果、精确成本分布、期望成本与支撑集 |
| `cost_distribution(root, assignment)` | 只取 `成本 -> Fraction` 分布 |

`Evaluation` 字段：`result: bool`、`distribution: Mapping[int, Fraction]`、
`expected_cost: Fraction`、`support: tuple[int, ...]`。分布概率之和恒为 1。

### 发布前验收（`boolean_acceptance.acceptance`）

| API | 说明 |
| --- | --- |
| `accept(root, public_input, secret_assignments) -> AcceptanceReport` | 执行验收 |
| `secret_assignments_for(root, secret_variables)` | 枚举私密变量的全部真假组合 |
| `AcceptanceReport` | `leaks`、`accepted`、`covered_public_results`、`groups`、`witness`、`evaluations` |
| `LeakageWitness` | 额外披露的确切证据（见下） |

验收口径：

1. 公开输入与每个候选秘密赋值合并后必须恰好覆盖表达式全部变量；
   两者变量重叠、缺变量或出现未使用变量均抛出 `ValueError`。
2. 按公开布尔结果对候选赋值分组，**只在同一公开结果组内两两比较**；
   不同公开结果之间从不比较（结果真假本身允许公开）。
3. 若组内两个赋值在某个成本上的概率不同，则 `leaks=True`，`witness`
   给出：两组赋值、公开结果、成本 `c`、概率 `P_a(c)`、`P_b(c)` 与
   确切概率差 `P_a(c) - P_b(c)`（`Fraction`）。
4. 否则 `leaks=False`，`covered_public_results` 报告本次覆盖到的公开结果。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

无需安装第三方依赖。Python 版本：3.11.6。

## 验证范围（本地合成数据）

测试位于 `tests/`，共 50+ 个用例，全部使用合成布尔变量与小表达式：

- `tests/test_model.py`：成本/概率/节点类型校验、布尔成本拒绝、概率
  边界与分数字符串、冻结节点与唯一 uid、DAG 去重、三色 DFS 环检测。
- `tests/test_evaluation.py`：
  - AND/OR 短路在分数概率下的手算精确分布；
  - `p=0` / `p=1` 固定顺序边界、零成本叶节点；
  - NOT 语义与无短路节点的退化单点分布；
  - 共享叶节点只计费一次、短路跳过后的计费、共享内部节点的交错求值；
  - 同名变量的不同节点分别计费；
  - 概率和为 1、确定性、缺失/类型错误的输入校验。
- `tests/test_acceptance.py`：
  - 泄露场景的确切 `Fraction` 证据（概率差可直接复核）；
  - 固定顺序短路使私密子树不可达时的无泄露结论与公开结果覆盖；
  - 仅同组比较、跨公开结果不比较；单候选赋值、重复候选赋值的稳定性；
  - 公开/秘密变量重叠、缺变量、未知变量、空候选序列等校验；
  - 秘密赋值全枚举助手。
- `tests/test_random_dag.py`：固定随机种子生成 6 个随机共享 DAG，
  - 节点 uid 唯一、无环；所有 16 种赋值下分布均为合法概率分布；
  - 用**独立实现的蒙特卡洛采样器**（自带随机左右选择与叶记忆化，
    不调用生产枚举代码）各采样 4000 次，与精确分布逐项对照；
  - 全变量枚举验收的分组与直接求值结果一致；
  - 安全性质：叶成本相等并不会消除短路行为差异导致的时序泄露；
    真正固定顺序且必然短路的结构才无泄露。

## 明确的限制

- 枚举复杂度随短路节点数指数增长，面向发布前的小规模规则穷尽验收，
  不适合含大量随机节点的超大表达式。
- 成本模型仅统计叶节点首次求值成本，不建模缓存失效、GC、系统噪声等
  运行时因素。
- 概率要求精确（`Fraction`/`int`/分数字符串）；不接受浮点概率，
  以避免把误差引入“是否相等”的安全判断。
