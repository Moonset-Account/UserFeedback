# handwriting_order — 笔迹先后核对库

对一份纸质授权书上两个人的签名做**书写时间先后核对**。文档上的笔画来自
两位书写者；几条笔画被补划（覆写）过，因此同一处会出现多个交叉点。程序输入：

* 每条笔画**两种可能的行笔方向**（笔画上交叉点的先后排列，可正可反）；
* 沿笔画的**交叉点序列**；
* 显微观察得到的**上下墨层**（哪个笔画在上）以及**暂缓采信该观察的可信代价**；
* 已知的**抬落笔先后**（某些笔画的抬笔/落笔相对先后）。

程序在下列约束下求解：

* 一次落笔到一次抬笔属于同一书写者；
* 另一位书写者可以在其间落笔（两位书写者的笔画**可以嵌套**）；
* 任何时刻每位书写者**最多一笔在写**；
* 必须满足已知的抬落笔先后。

求解目标是**总代价最低地选择需要暂缓采信的观察集合**，并返回一个**可以在每个
交叉点逐点复查**的时间顺序（全序时间线，含每个交叉点两条笔画的通过时刻）。

对指定的任意两处标记（落笔 / 抬笔 / 某交叉点的通过），还区分：

* **所有同优解释都同意的先后**（`all_agree == True`）；
* **双方顺序都可解释**（`relation == "both"`）。

## 公开 API

```python
import handwriting_order as hw
```

### 模型

| 类 | 说明 |
| --- | --- |
| `hw.Stroke(id, writer, crossings=())` | 一条笔画。`crossings` 是按“规范起点→规范终点”行笔时遇到的交叉点 id 序列。方向 `0` 按该序列、方向 `1` 反向。 |
| `hw.Crossing(id, stroke_a, stroke_b, observed_upper, defer_cost=0)` | 一个交叉点。`observed_upper` 是显微镜下观察到的**在上**的笔画；`defer_cost` 是**暂缓采信**该观察的代价（非负整数）。 |
| `hw.EventOrder(before_stroke, before_event, after_stroke, after_event)` | 已知先后：`before_stroke` 的 `before_event` 严格早于 `after_stroke` 的 `after_event`。事件取 `"down"` 或 `"up"`。 |
| `hw.Mark.down(stroke)` / `hw.Mark.up(stroke)` / `hw.Mark.passage(stroke, crossing)` | 一个可被问先后的时间标记。`passage` 即“该笔画通过该交叉点”，是逐交叉点复查的基本单位。 |
| `hw.Problem(strokes, crossings, known_orders=())` | 完整实例。构造后由求解函数调用 `.validate()` 做引用完整性检查（每条交叉点必须恰好被它的两条笔画各登记一次）。 |

### 求解

```python
solution = hw.analyze(problem, search_limit=2_000_000)
```

返回 `hw.Solution`：

* `solution.total_cost` —— 最低总代价；
* `solution.deferred` —— 被暂缓采信的交叉点 id 元组；
* `solution.timeline` —— 事件全序（`("down", sid)` / `("pass", sid, cid)` / `("up", sid)`）；
* `solution.verdicts[cid]` —— 每个交叉点的 `CrossingVerdict`：
  `trusted`、`defer_cost_paid`、`upper_pass_position`、`other_pass_position`、
  `upper_pass_earlier`、`consistent_with_observation`；
* `solution.crossing_review()` —— 每个交叉点一行的可复查文本；
* `solution.direction_choices`、`solution.writer_orders`、`solution.search_nodes`。

```python
result = hw.optimal_precedence(problem, mark_a, mark_b)
```

返回 `hw.PrecedenceResult`：

* `result.min_cost` —— 两标记所对的**最低总代价**；
* `result.a_before_b` / `result.b_before_a` —— 在**所有**最低代价解释中是否
  A 可先于 B / B 可先于 A；
* `result.relation` —— `"a_before_b"` / `"b_before_a"` / `"both"`；
* `result.all_agree` —— 等价于 `relation != "both"`。

### 错误

`SolutionError` 为基类；`InfeasibleProblem` 表示无任何时间线满足强制约束；
`SearchLimitExceeded` 表示穷举超过 `search_limit` 个搜索节点（可显式调高）。

## 语义说明

“暂缓采信”表示**不再把该墨层观察当作顺序约束**，因此该交叉点不会仅因观察而被
强制成某个方向——它的两条通过时刻只由其余约束决定。正因如此，一个被暂缓的交叉
点可能两种先后都成立，这正是 `relation == "both"` 的来源。若暂缓代价为 0，则
“采信”和“暂缓”同价，最低代价解释里就会出现不受该观察约束的时间线，两种先后都
可解释；若代价为正，最低代价解释会尽量采信观察，于是通常 `all_agree`。

“采信”的观察按**墨层在上者后通过**解释：若观察到 X 在上，则 X 的通过时刻
严格晚于另一笔画的通过时刻。同一书写者的两条笔画必然不重叠，因此笔画间的
“在上/在下”在多笔画情形下决定它们在该书写者内的先后。

## 运行

```bash
python3 -m unittest discover -s tests -v
```

无需第三方依赖，Python 3.11.6。

## 验证范围

测试使用本地合成的输入，覆盖：

* **模型与校验**（`tests/test_model.py`）：空 id / 空书写者、重复交叉点、
  交叉点未被两条笔画各登记一次、悬空交叉点、已知先后引用未知笔画、`defer_cost`
  为负或布尔等非法输入。
* **求解可行性与代价**（`tests/test_solver.py`）：单交叉点采信/暂缓、
  同价与有价暂缓、互相矛盾的观察迫使暂缓、方向可正可反且被已知先后强制反向、
  同书写者笔画互不重叠、两位书写者交错嵌套、同书写者自交墨层一致性、
  已知先后导致冲突与不可行、`search_limit` 超限抛错。
* **两标记先后**（`tests/test_precedence.py`）：所有同优解释都同意
  （`a_before_b` / `b_before_a`）、双方都可解释（`both`）、同笔画内落笔恒早于
  抬笔、落笔-通过、通过-抬笔等各种标记组合、非法标记与不可行传播。
* **端到端场景**（`tests/test_scenario.py`）：两位签名者、补划笔画、
  五位笔画间的三个交叉点、已知落笔先后，验证时间线可逐交叉点复查、
  同书写者不重叠、以及一处“都同意”和一处“两种顺序都可解释”。
* **独立复核**（`tests/verify.py`）：测试用独立检查器从原始问题重新推导
  笔画内链条、书写者互斥、已知先后、采信交叉点的通过顺序与代价核算，不复用
  求解器的内部簿记。

所有断言均来自实际执行；未做性能/规模上的大数据实测，只在一个合成的 8 笔画、
6 交叉点实例上确认穷举可完成（约 1.8 万搜索节点）。
