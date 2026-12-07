# 有序决策图规则编译与变量层换序

为列过滤器的多条布尔规则维护**一张共享的有序决策图（ROBDD）**，支持：

- 多个具名根共用同一张图；
- **相同子图合并**（全局 hash-consing 唯一表）；
- **无效判断消去**（低/高子节点相同的节点直接归约）；
- 交换相邻的变量层，层外节点原样复用，新旧公用节点只占一份内存；
- 在最多七个变量的排列图上搜索交换路径，使发布过程中的**最高常驻节点数最低**，
  并逐步列出可回收节点；
- 用全部 `2^n` 个赋值核对每个根在换序前后取值一致；
- 旧根服务正在读取的批次期间被钉住，被占用的公共子图不会提早释放。

仅使用 Python 3.11 标准库，无第三方依赖；全部数据为本地合成输入，不访问网络、
不接触真实账户或外部系统。

## 目录结构

```
ordbdd/
  nodes.py      节点、终端单例、NodeFactory 唯一表、可达集与求值
  compiler.py   布尔表达式解析器、AST 编译、多根 BDD 与布尔算子
  reorder.py    相邻层交换、全赋值等价核对、换序路径规划
tests/
  test_nodes.py     节点层（9 个测试）
  test_compiler.py  解析与编译（10 个测试）
  test_reorder.py   换序原语与规划器（14 个测试）
```

## 公开 API

### `ordbdd.nodes`

| API | 说明 |
| --- | --- |
| `Node` | 决策图节点；`is_terminal`、`value`、`variable`、`low`、`high`、`node_id` |
| `NodeFactory()` | 全局唯一表；终端 `FALSE`(id 0) / `TRUE`(id 1) |
| `NodeFactory.make_node(var, low, high)` | 应用两条归约规则后返回唯一节点 |
| `NodeFactory.reachable(roots)` / `node_count(roots)` | 多根可达节点集合与去重计数 |
| `NodeFactory.snapshot()` | 当前已 intern 节点快照，用于统计某次操作新建的节点 |
| `evaluate(root, assignment, variables)` | 按字典或位置赋值求解 |

### `ordbdd.compiler`

| API | 说明 |
| --- | --- |
| `BDD(variables, factory=None, roots=None)` | 固定变量顺序、可持多根的决策图（变量数 1–7） |
| `parse_expression(text)` | 文本表达式 -> AST；支持 `! & | -> <->`、括号、`0/1/true/false` |
| `BDD.compile_ast(ast)` / `compile_text(text)` | AST/文本 -> 根节点 |
| `BDD.add_rule(name, ast_or_text)` | 编译并登记一条具名规则 |
| `BDD.apply(op, l, r)` | 二元算子（`& | -> <->`），带记忆化 |
| `BDD.negate(root)` | 逻辑非，结构复用 |
| `BDD.variable_node(name)` / `const(value)` | 叶子构造 |

AST 约定：字符串为变量；`("const", bool)` 为常量；`("!", x)`；`(op, l, r)`。
优先级（低到高）：`<->`、`->`、`|`、`&`、一元 `!`；同级右结合。

### `ordbdd.reorder`

| API | 说明 |
| --- | --- |
| `adjacent_swap(bdd, index)` | 交换第 `index`、`index+1` 个变量层，返回 `(新BDD, 新建节点集合)` |
| `equivalent(bdd_a, bdd_b, root_names=None)` | 用全部 `2^n` 赋值核对各根一致 |
| `plan_reorder(bdd, target_order, capacity=None)` | 峰值最小化换序规划 |

`plan_reorder` 返回不可变的 `ReorderPlan`：

- `feasible`：最优峰值是否不超过 `capacity`（容量为空时恒为真）；
- `peak_resident` / `initial_resident` / `final_resident`：常驻节点峰值与首尾计数；
- `steps`：`SwapStep` 元组，每步含交换下标、前后顺序、`created_node_ids`、
  `reclaimed_node_ids`、`resident_node_ids`；
- `final_released_node_ids`：发布新根、旧批次读完后才能释放的旧图独占节点；
- `states_explored`、`assignments_checked`：搜索与等价核对的实测工作量；
- `target_bdd`：目标顺序下的新决策图。

## 内存模型（与题面语义对应）

1. 节点只由 `NodeFactory.make_node` 创建并 intern，同构节点是同一对象，
   因此新旧图公用节点天然只占一份内存，常驻集合按对象去重计数。
2. 第 k 次交换后的常驻集合 = 旧根可达集合 ∪ 当前新根可达集合。
   旧根在整个换序期间存活（正在读取的批次钉住）。
3. 中途可回收节点 = 上一状态新图可达 − 当前新图可达 − 旧根可达；
   凡旧根仍持有的节点一律不出现在回收集合中。
4. 全部交换完成后发布新根，最后释放旧图独占节点
   （`旧可达 − 目标可达`）；公用节点由新根继续持有，不会被释放。
5. 规划器在变量排列图上做 Dijkstra 式搜索，边权为完成该交换后的常驻节点数，
   字典序依次比较 `(峰值, 交换次数, 交换下标路径)`，结果确定可复现。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

无需安装任何依赖（标准库 `dataclasses`、`itertools`、`re`、`unittest`）。

最小用法示例：

```python
from ordbdd import BDD, NodeFactory, plan_reorder, equivalent

factory = NodeFactory()
bdd = BDD(("a", "b", "c"), factory=factory)
bdd.add_rule("r1", "a & b | c")
bdd.add_rule("r2", "a <-> c")

plan = plan_reorder(bdd, ("c", "b", "a"), capacity=30)
assert plan.feasible
assert equivalent(bdd, plan.target_bdd)
for step in plan.steps:
    print(step.upper_variable, step.lower_variable,
          step.reclaimed_node_ids, step.resident_count)
print(plan.final_released_node_ids)
```

## 验证范围（均基于实际执行与断言）

`python3 -m unittest discover -s tests -v` 实测 33 个测试全部通过，覆盖：

- **节点层**：终端单例与固定 id；`low is high` 无效判断消去且不新建节点；
  同构节点合并、异构节点不合并；多根可达集去重；快照统计新建节点；
  字典/位置赋值求值；缺赋值与非法取值报错。
- **编译层**：解析器优先级、右结合、括号、常量与语法错误；13 个表达式对
  全部 `2^3` 赋值与朴素真值表参考实现逐项核对；恒真/恒假规则归约到终端；
  四个二元算子与双重否定；多根共享子图（同根同一对象、合计计数小于分别计数）；
  变量数与未知变量校验（拒绝八个变量）。
- **换序原语**：交换后顺序正确且全赋值等价；连续交换回到原顺序时根对象完全复原；
  共享工厂下并集计数恒等式；未使用变量参与交换不产生新节点；越界下标报错；
  `a & b` 交换后层结构手工断言。
- **规划器**：交换序列把初始排列变成目标排列；每步常驻集合与独立重放的
  可达集并集逐项相等；**旧根持有的节点在任何中间步骤都不会被回收**；
  回收恒等式与新建节点常驻断言；峰值重算一致；容量边界（等于可行、差一不可行、
  负容量报错）；零交换场景；存在中途回收且公用节点被钉住的专门场景；
  七变量逆序（21 次交换，全排列搜索，全赋值等价）；非法目标顺序报错。
- **最优性独立复核**：`test_brute_force_plan_minimizes_peak` 枚举排列图上
  全部简单路径（带剪枝）独立计算最小峰值，断言与规划器结果相等。

## 边界与限制

- 题目限定最多七个变量，构造第八个变量会抛出 `ValueError`；
  七变量排列图最多 `7! = 5040` 个状态，本地实测全量搜索秒级完成。
- 节点计数包含两个终端节点；终端是全局单例，多图共享。
- 本模块只实现题面规定的防御性数据结构与等价/容量判断，不包含任何利用、
  攻击或绕过逻辑，也不执行任何网络访问。
