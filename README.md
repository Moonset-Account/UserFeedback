# freqcompiler — 整数累积频数表编译模块

面向端侧模型预测分布、供**只接受整数累积频数**的编码器（算术编码 / 区间编码一类）使用的频数表编译器。输入为「按上下文给出的词元计数 + 固定词元顺序的可用词表 + 固定总频数 `N`」，输出逐行的整数频率向量、累积边界，以及「符号 → 区间」和「整数码位 → 符号」的双向接口。

- 纯 Python 标准库实现，目标版本 **Python 3.11.6**，无第三方依赖、不联网。
- 核心优化全部用**整数计数与精确整数比较**裁决接近方案，不依赖浮点排序。
- 共享同一张表的上下文先合并计数再统一选表；最优解不唯一时，按词元序取**字典序最小**的频率向量。
- 出现过的词元至少占 1 个整数格；禁用词元频率恒为 0；若出现（非零）词元数超过预算 `N`，在**生成任何码表行之前**抛出 `UnrepresentableError`。

## 目录结构

```
workspace/
├── freqcompiler/            # 规范实现包
│   ├── __init__.py          # 公开 API 导出
│   └── core.py              # 数据类型、精确优化器、输入归一化、编译编排
├── freqtable.py             # 短名兼容模块：重新导出 freqcompiler 的全部公开 API
├── examples/
│   └── quickstart.py        # 可直接运行的端到端演示（含真实输出见下）
├── tests/
│   ├── oracle.py            # 测试专用：穷举组合的独立参考解（非被测代码）
│   ├── test_optimizer.py         # 分配最优性、字典序平局、预算边界、穷举/随机对拍
│   ├── test_exact_distinction.py# 接近方案的精确整数裁决与精选用例
│   ├── test_rows.py             # 逐行符号→区间 / 反查接口与边界
│   └── test_compiler.py         # 共享合并、交错顺序、输入形式、校验与不可表示
├── test_run.log             # 最近一次 `python3 -m unittest discover -s tests -v` 完整日志
└── README.md
```

## 运行方法

无需安装依赖，在本工作区根目录执行：

```bash
# 运行全部测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 运行端到端合成数据演示
python3 examples/quickstart.py
```

测试文件会自行把工作区根目录与 `tests/` 加入 `sys.path`，因此从任意目录调用上述命令或在 IDE 中运行均可。

## 公开 API

```python
from freqcompiler import (
    compile_frequency_tables,   # 主入口：多上下文编译，支持共享分组
    compile_row,                 # 编译单行（已合并的计数）
    compile_spec,                # 从 dict 规格编译（JSON 友好）
    optimize_allocation,         # 单个合并计数向量的精确最优分配
    allocate_frequencies,        # 同上，仅返回频率元组
    check_representable,         # 不可表示则抛 UnrepresentableError
    is_representable,            # 布尔可行性判断
    FrequencyRow,                # 一行码表：区间映射 + 反查
    CompiledFrequencyTables,     # 编译结果：行集合 + 上下文/表 id 索引
    Interval,                    # 半开整数区间 [start, end)
    Allocation,                  # 优化结果（频率、合并计数、目标乘积）
    FreqCompilerError, SpecError, UnrepresentableError,
    symbol_to_interval, interval_to_symbol,  # 函数式行接口
)
# 也可以 `import freqtable`（等价的短名入口）。
```

### 主入口

```python
result = compile_frequency_tables(
    contexts,          # 见下方“输入形式”
    vocab,             # 固定词元顺序：唯一、可哈希符号的序列（或有序 Mapping 的键）
    total=32,          # 固定正整数总频数 N，每行 sum(frequencies) == N
    disabled=["<pad>"],# 可选：强制频率为 0 的词元（必须在 vocab 中）
    sharing=[["ctx_a", "ctx_b"]],  # 可选：共享同一张表的上下文分组
)
```

`contexts` 支持的形式：

1. `{上下文id: {符号: 计数}}`；
2. `{上下文id: [与 vocab 对齐的整数计数, ...]}`；
3. 上述逐上下文对象组成的序列（上下文 id 自动为 `0,1,...`）；
4. 单个裸 `{符号: 计数}` 或对齐整数序列（视为一个默认上下文）。

`sharing` 支持三种写法：

- `{ctx_id: table_id}`：逐上下文指定所属表；
- `{table_id: [ctx_id, ...]}`：按表列出成员；
- `[[ctx_id, ...], ...]`：显式分组，组序号 `0,1,...` 即表 id；未出现在分组中的上下文各自拥有私有行。

结果 `CompiledFrequencyTables`：

- `.rows`：按「成员上下文在输入中首次出现」排序的 `FrequencyRow` 元组（交错分组下顺序确定）；
- `.row_for(ctx_id)` / `result[ctx_id]`：取某上下文实际使用的行（共享组返回**同一个对象**）；
- `.table_for(table_id)`：按共享表 id 取行；
- `.vocab`、`.total`、`.context_ids()`、`.to_records()`，以及 `len/iter/in`。

### 逐行接口 `FrequencyRow`

```python
row = result.row_for("ctx_a")

row.frequencies     # (f_0, ..., f_{V-1})，整数，和为 N
row.cumulative      # (cum_0, ..., cum_{V-1})，cum_i = sum_{j<i} f_j（编码器 cum_freq）
row.boundaries      # 长度 V+1：(0, cum_1, ..., N)
row.total           # N
row.merged_counts   # 驱动该行优化的（合并后）观测计数

row.interval("the")            # -> Interval(symbol='the', start=0, end=19)，半开 [start,end)
row.symbol_to_interval("the")  # -> (0, 19)
row.interval_map()             # {符号: Interval}
row.iter_intervals()           # 按词元序产出 Interval

row.symbol_at(10)               # 反查：整数码位 p∈[0,N) -> 符号
row.lookup / reverse_lookup / interval_to_symbol / decode  # 同义别名
row.reverse_table()            # 长度 N 的元组，reverse_table[p] 即码位 p 的符号
row.cumulative_of("the")       # 起始累积边界
row.encoder_arguments()        # -> (cumulative, frequencies, total)，直接喂整数编码器
```

零频率词元的区间为空 `[x, x)`；反查使用 `bisect_right` 处理重复边界，码位落在边界上时归属于「从该边界开始」的非空区间，因此空区间不会被反查命中。码位越界抛 `IndexError`，未知符号抛 `KeyError`。

### 异常

- `SpecError`：词表重复/为空、计数非整数或长度不符、引用未知符号、`total` 非正整数、共享规格引用未知上下文或上下文被分到多组、空组等；
- `UnrepresentableError`：共享单元中出现词元数 `k > N`、出现词元同时被禁用（约束冲突）、或所有词元均被禁用而无法放置预算。编译流程会先对**所有**共享单元做可行性预检与分配，再构造任何 `FrequencyRow`（测试用 spy 断言构造次数为 0）。

## 优化模型与精确性

对一个共享单元，设合并计数 `c_i = Σ_{ctx∈组} count_{ctx,i}`。观测序列在频率向量 `f` 下的编码概率乘积为

```
∏_ctx ∏_i (f_i / N)^count_{ctx,i} = N^{-Σ c_i} · ∏_i f_i^{c_i}
```

`N^{-Σ c_i}` 与 `f` 无关，故只需在约束 `Σ f_i = N`、`c_i>0 的启用词元 f_i≥1`、禁用词元 `f_i=0` 下最大化 `∏ f_i^{c_i}`（等价于最大化 `Σ c_i·ln f_i`）。

实现从每个出现词元的强制首格 `f_i=1` 出发，把剩余 `N-k` 格逐格分给当前边际增益最大的词元。目标函数关于每个 `f_i` 是离散凹的，边际增益序列单调递减，因此该贪心给出全局最优；堆复杂度 `O(N log V)`。

边际增益 `c_i·ln((f_i+1)/f_i)` 的比较不使用浮点裁决，而是化为精确整数交叉相乘：

```
(f_i+1)^c_i · f_j^c_j  对  (f_j+1)^c_j · f_i^c_i
```

所有指数与底数均为 Python 任意精度整数；仅在浮点相对差距明显（>1e-12）时用 `math.log1p` 快速路径，差距接近时一律回退到上述精确比较（测试中以 2 万组随机状态对拍两条比较路径，0 分歧）。

**字典序平局**：精确相等的边际只可能出现在 `(计数, 当前频率)` 完全相同的候选之间。堆排序在增益相等时让**词元序更靠后（索引更大）**的候选先得格，等价于在边界平局层优先保留更早坐标为最小值，从而得到所有最优向量中字典序最小的 `f`。该性质由穷举 oracle 对拍覆盖。

## 验证范围（本地合成数据，均为实际执行与断言）

实测环境：Python 3.11.6（`/usr/local/bin/python3`），macOS；仅标准库。

- 题面命令 `python3 -m unittest discover -s tests -v`：**47 个测试全部通过**（`Ran 47 tests ... OK`），完整输出见 `test_run.log`。
- 覆盖的题面要求：
  - **正常场景**：单上下文/多上下文、字符串与整数符号、mapping 与对齐序列两种计数形式、单行与多表编译、编码器参数对齐；
  - **边界**：`N == 出现词元数`（每词恰好 1 格）、`N` 恰好用完、零频率空区间、禁用词元为 0、全零计数组的字典序落点、码位 `0/N-1/越界`、未知符号；
  - **交错情况**：共享组成员在上下文序列中交错（`c0,c1,c2,c3` 中 `[c0,c2]` 与 `[c1,c3]`）、共享成员之间夹着私有上下文、三种 sharing 写法等价、共享行对象同一性与按首次出现的行序；
  - **精确区分接近方案**：硬编码的近距边际对（相对对数增益差约 2.8e-5）的整数乘积裁决；精选 `(7,3,2),N=14 → (8,4,2)`（乘积 536870912 vs 近邻 516560652）等用例，并与穷举 oracle 的字典序最优逐案一致；
  - **不可表示**：`k>N` 抛 `UnrepresentableError` 且消息含 `k` 与 `N`；第二组不可表示时同样在生成行之前中止（spy 断言 `FrequencyRow` 构造 0 次）；出现+禁用冲突；`is_representable/check_representable`；
  - **输入校验**：重复词表、未知计数符号、长度不符、`total` 为 0/负数/浮点/字符串、共享引用未知上下文、上下文跨组、空组、未知上下文/表 id 查询；
  - **规模冒烟**：48 词表、3 上下文、`N=1024`、其中两上下文共享，编译耗时断言 `<10s`，并校验每行和、边界、`reverse_table` 长度与每个抽样码位的区间归属。
- 独立 oracle（`tests/oracle.py`）用**枚举全部整数组合 + 精确乘积 + 字典序**的另一套方法校验被测实现：测试内的小网格遍历 `V=1..4、N=1..6、计数 0..2` 与禁用子集（可行 700+ 例全部一致，所有不可行例均正确抛错），另有 400 个固定种子随机用例。开发期还做过 969 例网格/随机对拍与 6.3 万组比较器对拍，结果均为 0 分歧（这些一次性脚本未入库，但其等价检查已固化进上述可重复测试）。
- `python3 examples/quickstart.py` 实际输出（节选）：合并 `ctx_a+ctx_b`（合并计数 `the=7, cat=2, sat=3`，禁用 `<pad>`，`N=32`）得到 `f=(0,19,5,8)`、累积 `(0,0,19,24)`，区间 `<pad>[0,0)`、`the>[0,19)`、`cat>[19,24)`、`sat>[24,32)`；`symbol_at(10)=='the'`；`ctx_b` 与 `ctx_a` 同一行；`3 个出现词元、N=2` 时打印 `UnrepresentableError: ... non-zero tokens (3) exceed budget (2)`。

## 限制与如实说明

- 所有数据均为本地合成，未使用任何真实模型分布或外部数据；未进行联网、凭据读取、材料上传或依赖安装。
- 分配算法为 `O(N log V)` 时间、`O(V)` 堆空间，面向题面的小预算/整数计数精确区分场景；超大 `N`（百万级以上逐格循环）并非本模块的设计目标，此时可在保持同一精确比较规则下改用按层批量分配。
- 精确比较使用任意精度整数幂；计数/频率极大时整数位数会增长，但裁决始终精确，不会因浮点而误排。
- 本模块只实现题面规定的频数表编译与防御性校验，不包含任何编码器/解码器的攻击或规避逻辑。
