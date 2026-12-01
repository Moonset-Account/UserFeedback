# type_resolver —— 查询执行前的重载函数类型解析模块

面向“数据库扩展在执行含参数占位符的查询前，需要选定重载函数”的场景，实现一个**全局代价最优**的类型解析器。输入为：

- 内置类型（标量类型，如 `int` / `float` / `text` / `bool`）；
- 数组构造类型（`T[]`，支持嵌套 `int[][]`）；
- 带代价的有向隐式转换图（边可编号，等代价路径按编号确定性取舍）；
- 每个签名含**一个可重复类型变量**（如 `array_contains(T[], T) -> bool`，变量在数组内外必须实例化为同一类型）；
- 嵌套调用表达式树，其中包含同名占位符与无类型 `NULL`。

仅依赖 Python 标准库，目标解释器为 Python 3.11.6；无需安装任何第三方依赖、不访问网络。

## 运行测试

在本仓库根目录（本 README 所在目录）执行：

```bash
python3 -m unittest discover -s tests -v
```

测试全部使用 `tests/synthetic_data.py` 中本地构造的合成数据，不读取任何凭据、不联网、不访问真实目标。

另有一个可直接运行的端到端演示（同样只使用合成数据与标准库）：

```bash
python3 examples/demo.py
```

它会打印贪心反例的全局最优报告、两个子树的局部贪心绑定与合并冲突，以及“同价歧义”和“无可行签名”两个对照结果。

## 核心语义

1. **占位符全查询唯一源类型**：同一个占位符名（如 `?p`）在表达式树中出现多次时，只取一个源类型。该类型可以由 `Placeholder(name, source_type=...)` 固定，或由 `candidates=(...)` 限定；未声明时从解析器候选宇宙中选择。候选宇宙 = `TypeSystem` 的候选（内置标量 + 按 `array_depth` 生成的数组类型 + `extra_types`）**并自动并入转换图端点与签名中出现的具体类型**（去重），保证输入中出现的类型都可被选中。
2. **签名变量一致实例化**：每个签名最多一个类型变量；枚举该变量的具体实例化 `T := τ`，并在签名所有出现位置（包括 `T[]` 内部、标量参数、返回值）做同一替换。
3. **空值延迟决定**：`NULL` 叶子没有源类型、插入代价为 0，适配到所在形参的实例化类型；若整棵根表达式给出 `expected_return`（外层期望类型），根返回类型到期望类型的转换代价也计入总代价，从而由外层上下文决定原本自由的 `T`。
4. **整条表达式的总代价最优**：每个实参边界都计算“实参实际类型 → 实例化形参类型”的最短代价转换路径，所有调用层级上实际插入的转换代价求和；枚举“占位符类型 × 每个调用出现的重载 × 变量实例化”的有限决策空间，取总代价最小的全部解。
5. **歧义保留与路径编号**：若多个最优解在签名、占位符类型或实例化类型上不同，`ResolutionResult.status` 为 `ambiguous` 并返回全部最优解（按指纹排序，输出确定）。若不存在任何可行组合，状态为 `no_feasible` 并附诊断信息。等代价的多条转换路径属于“等价转换路径”，不产生结果歧义：边按声明顺序（或显式 `number=`）编号，等代价路径按边编号元组的字典序选一条，路径随结果返回。
6. **左右子树贪心反例核对**：`greedy_resolve_by_subtrees` 复现题面要求的反模式——各直接参数子树独立求局部最优并合并占位符绑定；当两个子树给同一共用占位符选出不同源类型时抛出 `GreedySharedParameterConflict`。全局解析器则能找到联合最优。

## 公开 API

包名 `type_resolver`，主要导出：

| 类别 | 名称 | 说明 |
| --- | --- | --- |
| 类型 | `Scalar(name)`、`Array(elem)`、`Var(name)`、`parse_type(text, variables=())` | 不可变类型值对象；`"int[]"` / `"int[][]"` / `"T"` 解析 |
| 表达式 | `Placeholder(name, source_type=None, candidates=None)`、`TypedLiteral(value, type)`、`NullLiteral()`、`NULL`、`Call(func, args)`、`call(func, *args)`、`literal(value, typ)` | 表达式树节点与构造器 |
| 转换图 | `ConversionGraph(edges)`、`ConversionEdge(src, dst, cost, number=None)`、`ConversionPath` | 边支持 `(src, dst, cost)` 或 `(src, dst, cost, number)` 元组，端点可用类型或字符串；`shortest_path(src, dst)`、`all_min_cost_paths(...)` |
| 签名 | `Signature(name, params, returns, sig_id=None)`、`Signature.parse(name, params, returns, var="T", sig_id=None)` | 一个可重复变量的重载签名 |
| 解析 | `TypeSystem(builtin_types, array_depth=1, extra_types=())`、`TypeResolver(system, graph, signatures).resolve(root, expected_return=None, placeholder_types=None)` | 全局优化入口 |
| 结果 | `ResolutionResult`（`status` / `best_cost` / `solutions` / `diagnostics`）、`Resolution`、`CallResolution`、`ConversionInsertion`、`ResolutionStatus`（`NO_FEASIBLE` / `UNIQUE` / `AMBIGUOUS`） | 所选签名、实例化参数类型、占位符源类型、转换路径与总代价 |
| 便捷函数 | `resolve_expression(...)`、`greedy_resolve_by_subtrees(resolver, root, ...)` | 一次性构造解析；贪心反例基线 |
| 异常 | `TypeResolverError`、`GraphError`、`SignatureDefinitionError`、`QueryShapeError`、`NoFeasibleSignatureError`、`AmbiguousResolutionError`、`GreedySharedParameterConflict` | 输入错误与便捷访问器失败 |

### 最小示例

```python
from type_resolver import (
    Scalar, TypeSystem, ConversionGraph, Signature, TypeResolver,
    Placeholder, Call, ResolutionStatus,
)

INT, FLT = Scalar("int"), Scalar("float")
system = TypeSystem([INT, FLT], array_depth=0)
graph = ConversionGraph([("int", "float", 1)])  # 边 #1：int -> float，代价 1
sigs = [
    Signature.parse("as_float", ["float"], "float", var=None, sig_id="as_float"),
]
query = Call("as_float", [Placeholder("p", source_type=INT)])

result = TypeResolver(system, graph, sigs).resolve(query)
assert result.status is ResolutionStatus.UNIQUE
assert result.best_cost == 1
sol = result.unique_solution
print(sol.selected_signatures()[0].sig_id)      # as_float
print(sol.placeholder_types)                    # {'p': Scalar('int')}
print(sol.conversions[0].path.render())         # int --#1(1)--> float
```

### 题面贪心反例（测试中的核对场景）

```
combine( as_int(?p), as_float(?p) )
图: int -> float 代价 1 (#1); int -> text 10 (#2); float -> text 10 (#3); bool -> int 1 (#4)
签名: as_int(int)->int ; as_float(float)->float ; combine(int, float)->text
```

- 左子树独立贪心：`?p = int`，局部代价 0；
- 右子树独立贪心：`?p = float`，局部代价 0；
- 合并绑定 → `GreedySharedParameterConflict`（共用参数无法定型）；
- 全局最优：`?p = int`，选 `as_int` / `as_float` / `combine`，在右子树边界插入 `int --#1(1)--> float`，**总代价 1**，唯一最优。

## 结果对象怎么读

- `ResolutionResult.status`：`unique`（唯一最优，`unique_solution` 可取）、`ambiguous`（多个同价且签名/类型不同的最优解，`solutions` 全量保留；访问 `unique_solution` 会抛 `AmbiguousResolutionError`）、`no_feasible`（`solutions == []`，`diagnostics` 给出不可行原因，如缺少 `text -> int` 路径或未知函数名；`unique_solution` 抛 `NoFeasibleSignatureError`）。
- `Resolution.placeholder_types`：每个占位符名的唯一源类型。
- `Resolution.calls`：按出现路径排序的每个调用的 `CallResolution`，含 `signature`、`variable`、`instantiation`（`T := τ`）、`formal_types`（实例化后的参数类型）、`actual_types`（各实参推断类型，`NULL` 为 `None`）、`return_type`。
- `Resolution.conversions`：每条插入记录 `ConversionInsertion`，含边界键 `key`（如 `root.arg1.arg0` 表示根调用第 1 个参数内的调用的第 0 个参数边界）、`from_type` / `to_type`、`cost`、编号 `path`（`ConversionPath.edges` / `.numbers`）；空值适配记录带 `deferred_null=True`、`path=None`、代价 0；根外层期望边界键为 `"$expected"`。
- `Resolution.total_cost`：所有记录代价之和。

## 目录结构

```
workspace/
├── type_resolver/            # 实现包（仅标准库）
│   ├── __init__.py          # 公开 API 导出
│   ├── types.py             # 类型代数、解析、替换
│   ├── expressions.py        # 占位符/字面量/NULL/调用表达式树
│   ├── graph.py             # 带代价转换图、最短路与编号平局规则
│   ├── signatures.py       # 单变量可重复签名
│   ├── resolver.py          # 全局枚举优化器、结果模型、贪心基线
│   └── errors.py             # 异常类型
├── tests/
│   ├── synthetic_data.py     # 本地合成夹具（含贪心反例数据集）
│   ├── test_type_model.py
│   ├── test_conversion_graph.py
│   ├── test_resolver_selection.py
│   ├── test_array_consistency.py
│   ├── test_null_deferral.py
│   ├── test_nested_interleaving.py
│   ├── test_greedy_counterexample.py
│   └── test_public_api.py
├── examples/
│   └── demo.py               # 可运行的合成数据端到端演示
├── .gitignore
└── README.md
```

## 验证范围（本地合成数据实测）

测试覆盖题面要求的正常场景、边界与交错情况：

- 类型解析：标量 / 数组 / 嵌套数组 / 类型变量解析、值相等、替换一致性、候选宇宙生成与校验；
- 转换图：直连/多跳代价求和、不可达、恒等路径、等代价路径按边编号字典序选定、显式编号、低成本优先于小编号、数组类型边、字符串端点、零代价环、重复编号/负代价/变量端点报错；
- 选择器：精确匹配零转换、仅有的重载需要转换、自由占位符选最便宜源类型、候选集限定、同名占位符全局同一类型、类型化字面量选重载与插入转换、同一占位符三次出现仍唯一类型、转换图端点类型自动进入候选宇宙；
- 歧义 vs 无可行：同价不同签名/类型返回全部最优解且指纹排序稳定、未知函数、缺少转换路径、冲突的占位符声明、未知 pin；
- 数组内外变量一致：数组锚定标量、同一 `T` 同时驱动数组转换与标量匹配、双层嵌套数组、自由数组查询的多解一致性不变量、数组返回签名、多变量签名被拒绝；
- 空值延迟：`NULL` 由外层期望定型、无外层期望时多解歧义、占位符锚定共享 `T`、外层期望与实参转换在不同边界同价导致的歧义、裸 `NULL` 根；
- 嵌套与交错：内层返回值在外层边界转换、三级链代价 1+10 求和与路径编号、内层重载改变全局最优、两个分支各带占位符的代价汇总；
- 贪心反例：全局解 `?p=int` 总代价 1 与编号路径 `(1,)`；两个子树各自局部最优分别绑定 `int` / `float`；贪心合并抛 `GreedySharedParameterConflict` 且绑定详情可核对；绑定一致时贪心可继续并得到同一全局解；显式复现朴素合并矛盾及 `p=float` 全局不可行；
- 公开 API 导出完整性与 README 运行命令。

实测记录（本工作区，Python 3.11.6 / Darwin，仅标准库）：

- `python3 -m unittest discover -s tests -v` → **Ran 64 tests … OK**（8 个 `test_*.py` 模块全部通过，含上述全部边界与交错断言）；
- `python3 -I -m unittest discover -s tests`（隔离模式）同样 **64 tests OK**；
- `python3 -m compileall -q type_resolver tests examples` 通过；
- `python3 examples/demo.py` 实际输出：全局解 `status=unique, best total cost=1`，报告 `p: int` 与 `int --#1(1)--> float`；两个子树局部绑定分别为 `p=int`（cost 0）与 `p=float`（cost 0），贪心合并抛出 `GreedySharedParameterConflict`（`conflicting=[(1, 'float')]`）；同价双重载输出 `ambiguous solutions: 2`；`text -> int` 缺失路径输出 `no_feasible` 及诊断。

本模块只实现题面规定的类型解析与防御性一致性判断，不包含任何利用、入侵、攻击或规避载荷；所有验证数据均为本地合成数据。
