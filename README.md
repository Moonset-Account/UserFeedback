# 定点余额变换的可合并区段算子

沿分区按行执行定点余额变换，并用**只交换区段摘要的段树**支持：

1. 修改任意一条历史记录（只重算叶子到根的路径，不重扫分区）；
2. 给定任意整数起始值，求任意半开区间 `[start, end)` 的输出；
3. 反查哪些**合法整数起始值**的输出落在给定区间，包括被夹在饱和端点上的整段（可能无界的）输入；
4. 多分区管理，执行节点之间只需要交换可序列化的摘要。

## 数学模型

每条记录都是整数上的**饱和仿射映射**：

```
f(x) = clamp(sign * x + c, lo, hi),      sign ∈ {+1, −1}
```

三种记录（`lo`、`hi`、`c` 均为任意精度整数）：

| 记录 | 含义 | 映射 |
| --- | --- | --- |
| `{"op": "add",   "c": c, "lo": lo, "hi": hi}` | 加常数后饱和 | `clamp(x + c, lo, hi)` |
| `{"op": "sub",   "c": c, "lo": lo, "hi": hi}` | 常数减当前值后饱和（符号翻转） | `clamp(c − x, lo, hi)` |
| `{"op": "reset", "c": c, "lo": lo, "hi": hi}` | 状态重置为夹断后的常数 | `clamp(c, lo, hi)`，与 `x` 无关 |

两个饱和仿射映射的复合仍是同形状的饱和仿射映射，因此摘要构成幺半群：

```
concat(A, B)  ≜  B ∘ A   （先执行 A，再执行 B）
单位元 identity: f(x) = x，即 Summary(sign=+1, c=0, lo=−∞, hi=+∞)
```

复合公式（`left = A`，`right = B`）：

```
sign' = sign_A * sign_B
c'    = sign_B * c_A + c_B
lo'   = clamp(右映射对 A 像区间左端的仿射结果, lo_B, hi_B)
hi'   = clamp(右映射对 A 像区间右端的仿射结果, lo_B, hi_B)
```

单调性保持不变（非递减或非递增），所以任意输出区间的原像一定是**一个连续整数区间**；饱和尾段在反查时展开为无界区间（`−∞` / `+∞` 哨兵，不用浮点 `inf`，避免超出浮点范围的大整数比较失真）。

## 公开 API

包名 `balance`，无第三方依赖，Python 3.11 标准库即可。

### 摘要层（`balance.operator` 等）

| API | 说明 |
| --- | --- |
| `leaf_summary(row) -> Summary` | 单条记录构造摘要 |
| `concat(left, right) -> Summary` | 相邻区段摘要合并（先 left 后 right） |
| `identity() -> Summary` | 空区段单位元 |
| `evaluate(summary, x) -> int` | 对起始值 `x` 正向求值 |
| `preimage(summary, t_lo, t_hi, domain=None)` | 反查输出落在 `[t_lo, t_hi]` 的全部合法起始值，返回 `IntegerInterval` 或 `EMPTY_INTERVAL`；可选 `domain` 限定合法起始值范围 |
| `encode_summary(summary) / decode_summary(payload)` | 摘要与 JSON 友好的纯字典互转（无穷界编码为 `"+inf"` / `"-inf"`），供执行节点之间交换 |
| `Summary(sign, c, lo, hi)` | 不可变五元组（实为四字段元组子类），可直接比较、哈希 |

### 区间与无穷大

| API | 说明 |
| --- | --- |
| `IntegerInterval(lo, hi)` | 闭整数区间；端点可以是 `int`、`INF`、`NEG_INF`；支持 `in`、迭代（有界时）、`len`、相等比较 |
| `EMPTY_INTERVAL` | 空原像哨兵（目标输出不可达） |
| `INF` / `NEG_INF` | 整数可比较的无穷大哨兵，支持与任意精度 `int` 的全序比较和扩展整数算术 |

### 段树与引擎（`balance.tree` / `balance.engine`）

```python
from balance import PartitionTree, Engine, IntegerInterval

tree = PartitionTree(rows)                 # rows: 记录映射的序列
tree.apply(start_value, start=0, end=n)    # 区间正向求值（end 默认到分区末尾）
tree.range_summary(start, end) -> Summary  # 区间摘要
tree.reverse_lookup(t_lo, t_hi, start, end, domain=None)
leaf_node, recomputed = tree.update(index, new_row)  # 改一条历史记录
tree.node_summary(node)                    # 审计用：读某个树节点的摘要
tree.root_summary()
tree.merge_count / tree.reset_counters()   # 服务期合并次数统计（构建期不计）

engine = Engine({"partition_a": rows_a, "partition_b": rows_b})
engine.apply("partition_a", x, start, end)
engine.reverse_lookup("partition_a", t_lo, t_hi, domain=IntegerInterval(...))
engine.update_record("partition_a", index, new_row)
```

`update` 返回 `(leaf_node, recomputed_nodes)`：`recomputed_nodes` 是从叶子父节点到根（根在最后）的内部节点下标列表，长度恰为 `log2(capacity)`；这些就是本次修改**唯一重算的树节点**，其余节点与其它分区完全不接触。单记录分区的叶子即根，原地替换，合并次数为 0。

## 复杂度

- 构建：`O(n)` 次摘要合并；
- 单点修改：`O(log n)` 次合并，路径节点显式上报；
- 区间摘要 / 正向求值：`O(log n)` 次合并；
- 反查：先 `O(log n)` 取区间摘要，再 `O(1)` 解原像；
- 空间：`O(n)`（补齐到 2 的幂，填充叶子为单位元）。

所有算术使用 Python 任意精度整数，机器字长以上的整数（测试含 `10**160`）不溢出、不转浮点。

## 运行方法

在工作区根目录：

```bash
python3 -m unittest discover -s tests -v
```

隔离模式（`-I` 不把当前目录放入 `sys.path`，且 discover 会把 `tests/` 自身作为顶层导入位置）下，测试统一以顶层模块名导入 `helpers`，由 `tests/helpers.py` 主动把工作区根插入 `sys.path`，因此同样可以直接运行：

```bash
python3 -I -m unittest discover -s tests -v
```

## 验证范围

全部为本地合成数据，无网络、无外部依赖、无凭据访问。共 55 个用例（`tests/`）：

- `test_infinity.py`：无穷哨兵与任意精度整数的全序、`min/max`、扩展算术及未定义运算报错；
- `test_interval.py`：有界/无界区间的成员判定、迭代、反转区间拒绝、空区间哨兵；
- `test_operator.py`：
  - 三种记录的正向行为与饱和夹断（含边界值）；
  - `concat` 单位元律、双翻转恢复正号、中途 reset 抹掉历史状态，并逐点对比逐行执行；
  - 反查手算用例：递增/递减映射的有限带、**两端饱和尾段（无界原像）**、常数映射的全域原像、不可达目标返回空、`domain` 交集；
  - `10**120` 级大整数精度保持；摘要编解码往返；
- `test_tree.py`：空分区/单记录树、随机区间与逐行 oracle 一致、前缀/后缀/全区间、更新路径恰好 `log n` 个节点且兄弟节点不变、60 次更新与查询交错、节点恒等于两子节点合并、区间合并结合律、反查穷举扫描对比、10 万行随机窗口（含 `10**160` 起始值与边界窗口）；
- `test_engine.py`：多分区独立、未知分区报错、更新只影响目标分区、合并计数只统计构建后的服务期操作；
- `test_100k_scenario.py`：**10 万行专项复核**——每 5000 行插入确定性 reset，序列混合符号翻转（`sub`）、饱和后再反向、中途重置；断言根摘要等于逐行折叠、26 个起点 × 5 种窗口长度 × 7 类起始值（含超字长整数）全部等于逐行 oracle；反查含 reset 后的全域原像和有限域穷举对比；5 个关键位置更新并打印实际重算的节点链（每次恰好 17 个内部节点，其余 99999 行不重扫）；20 轮更新/查询交错后再次全量对账。

此外开发期还做过两项一次性审计（脚本已删除，结论保留）：1000 组随机序列 × 随机输出区间 × 随机 domain 的反查穷举交叉验证全部通过；10 万行树构建约 0.38s，1000 次更新共 17000 次合并（每次严格 17 = `log2(131072)`），5 个随机切点的拆分树合并结果与整树根摘要一致。

## 目录结构

```
balance/
  __init__.py     # 公开 API 汇总
  infinity.py     # INF / NEG_INF 哨兵
  interval.py     # IntegerInterval / EMPTY_INTERVAL
  operator.py     # Summary、leaf_summary、concat、evaluate、preimage、编解码
  tree.py         # PartitionTree 迭代式段树
  engine.py       # Engine 多分区封装
tests/            # unittest 用例与本地 oracle（helpers.py）
README.md
```
