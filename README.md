# miniad：含条件分支的数组表达式自动微分小引擎

一个只依赖 Python 标准库的教学型计算引擎。输入是**无环节点图（DAG）**，
张量用嵌套 `list` 表示，叶子值支持 `int` / `float` /
`fractions.Fraction`。引擎提供前向取值与反向梯度累积，目标节点必须是
标量，梯度按每个可训练输入的**原形状**返回。

## 支持的算子

| 构图方法 | 含义 |
| --- | --- |
| `Graph.input(name, shape, trainable=True)` | 声明具名输入；标量用 `shape=()` |
| `Graph.constant(value)` | 声明常量（嵌套 list 或标量） |
| `Graph.add(a, b)` | 逐元素加，NumPy 风格广播 |
| `Graph.multiply(a, b)` | 逐元素乘，NumPy 风格广播 |
| `Graph.sum(x, axis=None)` | 沿轴求和；`axis` 为 int、int 序列或 `None`（全归约） |
| `Graph.broadcast(x, shape)` | 显式广播到目标形状 |
| `Graph.gather(params, indices, axis)` | 沿 `axis` 按整数嵌套索引取值 |
| `Graph.where(condition, then, else)` | 标量条件，**只执行被选中的一个分支** |

所有构图方法返回整数节点 id。

## 公开 API

```python
from miniad import Graph, MiniADError

g = Graph()
x = g.input("x", (2, 3))
b = g.input("b", (3,))
z = g.sum(g.add(x, b))          # 目标必须是标量

feeds = {"x": [[1, 2, 3], [4, 5, 6]], "b": [10, 20, 30]}
value = g.forward(z, feeds)    # 前向取值，返回标量
grads = g.gradients(z, feeds)  # {"x": 原形状梯度, "b": 原形状梯度}
```

- `Graph.forward(target, feeds)`：惰性求值，带 memo；返回标量目标值。
- `Graph.gradients(target, feeds)`：内部先跑一次前向，再反向累积，
  返回 `{输入名: 同形状梯度}`，未被引用的可训练输入得到全 0 梯度。
- `Graph.trainable_names`：所有可训练输入名。
- `MiniADError`：构图/形状/轴等错误；索引越界抛标准 `IndexError`。

## 关键语义

- **共享节点累加**：一个中间结果被多处引用时，反向把各路贡献相加
  （DAG 不是树，梯度按节点 id 累积）。
- **重复索引散加**：`gather` 的索引重复指向同一格时，梯度散加（scatter
  add）回同一单元格。
- **惰性条件分支**：`where` 前向只求值选中分支；未执行分支即使含有在
  当前输入下越界的索引也不会被提前求值。反向只沿实际执行的分支传播，
  未执行分支的输入得到全 0 梯度。
- **广播-归约互逆**：广播的反向是按轴求和归约，求和的反向是插回
  长度-1维后再广播，非前置轴归约也能正确恢复形状。
- **整数索引不可导**：`gather` 的索引即使来自可训练输入，其梯度也是
  同形状全 0。

## 运行方法

需要 Python 3.11（开发与验证使用 3.11.6），无第三方依赖。

```bash
python3 -m unittest discover -s tests -v
```

额外的有理数端到端复核脚本（非 unittest，手动断言）：

```bash
python3 verify_end_to_end.py
```

## 目录结构

```
miniad/
  __init__.py    # 对外暴露 Graph 与 MiniADError
  errors.py      # 统一异常类型
  nested.py      # 嵌套 list 的形状/广播/归约/gather 散加工具
  graph.py       # DAG 构图、惰性前向、反向累积
tests/
  test_nested.py            # 张量级工具单测
  test_broadcast_reduce.py  # 广播后归约、各轴求和
  test_gather.py            # gather 取值与重复索引散加
  test_shared.py            # 共享节点两路/多路贡献累加
  test_where.py             # 标量条件与未执行分支惰性
  test_rational.py          # Fraction 精确性 + 有限差分数值核对
  test_validation.py        # 边界、错误处理与惰性保证
verify_end_to_end.py        # 有理数综合场景手动复核
```

## 验证范围

全部使用本地合成数据，离线运行，不接触任何真实账户、设备或外部系统，
也不包含任何攻击/利用/绕过性质的测试。共 60 个 unittest 用例，覆盖：

1. **正常场景**：逐元素加乘、标量/行/列广播、单轴/多轴/负轴/全轴归约、
   显式广播、任意轴 gather、嵌套 where。
2. **题目要求的交错情况**：
   - 广播后又归约（加/乘两条路径，含标量输入）；
   - 重复索引把梯度散加回同一格；
   - 共享节点被两处/三处引用时梯度累加；
   - 重复索引与共享节点在同一张小图同时出现；
   - 未执行分支含越界索引时不报错，选中该分支时才抛 `IndexError`。
3. **边界与错误**：非标量目标、缺 feed、形状不匹配、重名输入、未知节点
   id、不兼容广播、轴越界、gather 索引越界、不可训练输入、未引用输入的
   零梯度、常量图、重复前向独立性。
4. **数值正确性**：
   - `fractions.Fraction` 小图全程精确，断言结果与梯度类型仍为 Fraction；
   - 整数图断言梯度仍为 `int`；
   - 两组浮点图用中心有限差分（ε=1e-6）与解析梯度逐元素核对到 6 位小数。

## 设计限制

- 张量为等长嵌套 list，不支持参差不齐（ragged）数组与空数组。
- 不做自动向量化，深层大张量的 Python 递归开销较高，面向教学小图。
- `where` 条件必须是标量；条件本身不参与梯度。
