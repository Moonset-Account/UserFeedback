# revlayer — 成对整数激活的可逆层运行时

面向端侧训练流水线的内存节省场景：层变换对整数激活精确可逆，反向传播所需的
额外信息只有“指定分量向下整除”的余数。本包用 Python 3.11 标准库实现题面规定的
可逆层运行时，支持按样本暂停、重新排批、反向逐层还原，余数按除数基数紧密打包，
并提供每层原激活与实际缓存字节数；截断缓存只解码到可证前缀，且按记录边界隔离，
绝不会把相邻样本的余数填入。

- 语言/运行时：Python 3.11.6（仅标准库，无第三方依赖，无网络访问）
- 测试：`python3 -m unittest discover -s tests -v`（当前 **54 个用例全部通过**）
- 可执行合成演示：`python3 demo.py`（确定性随机数据，含超大整数与截断演示）

## 1. 题面语义与实现约定

### 1.1 层的前向变换（严格按此顺序）

设样本激活为一对整数向量 `(L, R)`（左半、右半，分量为 Python 任意精度 `int`）。
层规格 `LayerSpec` 给出整数仿射矩阵 `W`（形状 `left_dim × right_dim`）、偏置 `b`
（长度 `left_dim`）与整除声明 `divisions`。对每层按流水线列表顺序依次执行：

1. **右半仿射加到左半**：
   `added[i] = L[i] + Σ_j W[i][j]·R[j] + b[i]`；
2. **指定分量向下整除**：对 `divisions` 中按分量下标升序排列的每个 `(i, d_i)`
   （`d_i` 为正整数），执行 Python 地板除约定
   `q_i, r_i = divmod(added[i], d_i)`，即
   `q_i = added[i] // d_i`、`r_i = added[i] - q_i·d_i = added[i] % d_i`，
   于是 `added[i] = q_i·d_i + r_i` 且 **`0 ≤ r_i < d_i` 对负数同样成立**
   （例：`-7 // 3 == -3`，`-7 % 3 == 2`）。该分量的变换后值为商 `q_i`；
   未指定分量保持 `added[i]`；
3. **交换两半**：层输出为 `(R, transformed_left)`。

### 1.2 反向逐层还原

给定层输出 `(O_L, O_R)`：

1. 撤销交换：原右半 `R = O_L`，整除后的左半 `q = O_R`；
2. 用缓存余数撤销整除：对每个指定分量 `added[i] = q_i·d_i + r_i`；
   未指定分量 `added[i] = O_R[i]`；
3. 撤销仿射加：`L[i] = added[i] - (Σ_j W[i][j]·R[j] + b[i])`。

全部为整数精确运算，任意负数、任意大整数都可严格往返。

### 1.3 余数的基数紧密打包

余数 `r_i` 是以除数 `d_i` 为基数（radix）的数位。打包格式
（`radix-tight bit packing`，见 `revlayer/codec.py`）：

- 第 `j` 个余数用最小固定位宽 `w_j = ceil(log2(d_j)) = (d_j-1).bit_length()`
  （`d=1` 时 `w=0`，唯一余数 0 不占字节）；
- 各数位按分量顺序拼成一条小端位流：第一个数位占首字节低比特，数位之间
  **无填充**，仅最后一个字节可能有未用位；打包长度恰为
  `ceil(Σ w_j / 8)` 字节；
- 同一层所有样本除数相同（题面“指定分量按正整数整除”的统一除数情形）时传一个
  `radix=int`；各分量除数不同时传 `radices` 序列（混合基数）。

确定性测试向量：`pack_remainders([1,1], 2) == b"\x03"`；
`pack_remainders([0,1], 3) == b"\x04"`；`pack_remainders([1,2,3,255], 256)
== bytes([1,2,3,255])`。

### 1.4 截断缓存的“可证位置”与相邻样本隔离

- `unpack_remainders(blob, count, radix, strict=False)` 只访问传入字节，按
  `available_bits // 累计位宽` 计算**完整数位的最长前缀** `recovered`；被截断
  数位的残留比特直接丢弃，绝不臆造。`strict=True` 时抛出
  `TruncatedCacheError`（带 `expected/recovered/radices/available_bits`）。
- 批缓存 `CacheBuffer` 把同层各样本的记录 blob 按当前批顺序首尾拼接，并用
  `CacheEntry(offset, length, count, radices)` 显式索引。解码某样本时只切片
  `data[offset:offset+length]`；对截断后的外层缓冲，Python 切片在缓冲末端钳制，
  得到的恰好是**该记录自身的幸存前缀**，结构上不可能读到相邻样本的余数。
- `ReversibleLayer.partial_inverse` 可在截断情况下重建所有可证分量：已恢复的
  整除分量与所有未整除分量给出精确原激活分量，丢失的整除分量以 `None` 标记，
  并返回 `recovered_indices/lost_indices`。

## 2. 目录结构

```
workspace/
├── revlayer/              # 纯标准库实现包
│   ├── __init__.py        # 公开 API 汇总导出
│   ├── errors.py          # 异常类型
│   ├── codec.py           # 基数紧密打包/解包、截断前缀、CacheBuffer 批缓存索引
│   ├── spec.py            # LayerSpec / DivisionSpec（仿射矩阵、整除声明与校验）
│   ├── layer.py           # ReversibleLayer 前向/反向/部分还原、LayerCache 记录
│   ├── runtime.py         # BatchRuntime：样本状态、暂停、重排、逐层还原、报告
│   └── synthetic.py       # 确定性合成数据与独立参考实现（oracle）
├── tests/
│   ├── _bootstrap.py      # 把仓库根注入 sys.path（discover 下直接 import revlayer）
│   ├── test_codec.py      # 打包格式、长度、截断逐字节切割、批缓存隔离
│   ├── test_layer.py      # 除法约定/负数、操作顺序、对拍 oracle、部分还原、校验
│   ├── test_runtime.py    # 暂停/交错深度/重排/逐层还原/报告字节数/端到端截断
│   ├── test_boundary.py   # 40 组随机交错调度属性测试、超大整数、非方阵、全负
│   └── test_demo.py       # 演示脚本可运行性与场景往返
├── demo.py                # 可执行合成演示（打印报告 + 截断演示 + 往返结论）
├── validation-output.txt  # 规定测试命令的完整实测日志（本次运行留档）
├── demo-output.txt        # `python3 demo.py` 的完整实测输出留档
└── README.md
```

## 3. 运行方法

在本工作区根目录执行：

```bash
# 规定的验收命令（Python 3.11.6，本机实测通过）
python3 -m unittest discover -s tests -v

# 或只看简要结果
python3 -m unittest discover -s tests

# 本地合成数据端到端演示（无需任何依赖/网络）
python3 demo.py
```

测试不依赖 pytest 或第三方库；`tests/_bootstrap.py` 会把仓库根加入 `sys.path`，
因此从任意 cwd 用 `discover -s <绝对路径>/tests` 也能导入包。

## 4. 公开 API

### 4.1 规格与层

```python
from revlayer import LayerSpec, DivisionSpec, ReversibleLayer

# 统一除数：分量 0、2 都按 7 向下整除
div = DivisionSpec.uniform(indices=(0, 2), divisor=7)

# 混合除数：{分量下标: 正除数}，也接受 [(i, d), ...] 或 DivisionSpec
spec = LayerSpec(
    name="L0",
    weight=((1, 2), (3, -1)),   # W，形状 left_dim × right_dim，元素均为 int
    bias=(1, -2),               # b，长度 = left_dim
    divisions={1: 3},          # 可选；None 表示该层无整除
)

layer = ReversibleLayer(spec, index=0)
result = layer.forward((left, right))     # result.output / result.cache
restored = layer.inverse(result.output, result.cache)   # 精确回到输入对
layer.inverse_from_packed(result.output, result.cache.packed)  # 仅凭打包缓存还原
```

`LayerCache` 关键字段：`input_left/input_right`（该层原激活）、
`output_left/output_right`、`divided_indices`、`divisors`、`remainders`、
`packed`（紧密缓存字节）、`cache_bytes == len(packed)`。

> 说明：最小可逆信息只有 `packed` 余数（无整除层为 `b""`，0 字节）。
> `LayerCache` 同时保留输入/输出激活副本是为了满足“提供每层原激活”的报告与
> 校验需要；缓存字节统计只计 `packed` 载荷，不含这些诊断副本与索引清单。

### 4.2 批量运行时

```python
from revlayer import BatchRuntime

rt = BatchRuntime([spec_l0, spec_l1, spec_l2])   # 列表顺序即题面“输入给的顺序”
rt.add("s0", left=(...), right=(...))
rt.add_batch([("s1", l1, r1), ("s2", l2, r2)], paused_ids={"s1"})

rt.pause("s0"); rt.resume("s0"); rt.is_paused("s0")
rt.step()                 # 所有未暂停、未完成样本各前进一层，返回被推进的 id
rt.step("s1")             # 单样本推进一层；暂停时抛 PausedSampleError
rt.advance("s0")          # 推进到末层（或 layers=n）；暂停需 force=True
rt.run_all()              # 所有未暂停样本跑到底

rt.reorder(["s3", "s2", "s0", "s1"])   # 必须是当前 id 的一个排列，否则 ReorderError
rt.current_order()

rt.reverse_step("s0")    # 撤销最近一层，返回该层输入对，depth 减 1
rt.restore("s0", to_depth=0)   # 逐层还原，返回各层输入对（逆序）
rt.restore_all()               # 含暂停样本在内全部逐层还原
rt.verify_roundtrip("s0")      # 还原到原始注册激活并比对
```

报告与缓存：

```python
rt.layer_summary()          # 每层：samples[{sample_id, original_activation,
                            #   remainders, cache_bytes, cache_blob, ...}]
rt.activation_report()     # 每样本：original 与 layer_inputs[li] / layer_outputs[li]
rt.cache_byte_report()     # {layer_index: {sample_id: cache_bytes}}
rt.runtime_report()         # order/depths/paused/每层与总缓存字节数
buf = rt.layer_cache_buffer(0)   # 第 0 层按当前批顺序拼接的 CacheBuffer
bundle = rt.cache_bundle()       # 所有有记录层的 {li: CacheBuffer}
bundle.total_bytes()
```

### 4.3 打包与截断

```python
from revlayer import pack_remainders, unpack_remainders, build_cache_buffer

blob = pack_remainders([2, 4], [3, 5])          # 混合基数
decoded = unpack_remainders(blob, count=2, radix=[3, 5])
decoded.digits        # 完整数位元组（截断时为可证前缀）
decoded.recovered     # 完整数位个数
decoded.truncated     # 是否截断
unpack_remainders(short_blob, 2, [3, 5], strict=True)  # 截断抛 TruncatedCacheError

buf = build_cache_buffer(0, [("a", blob_a), ("b", blob_b)], count=2, radix=[3, 5])
buf.decode("a")                       # 仅切片 a 的记录区间解码
buf.decode("a", data=buf.data[:3])   # 对截断外缓冲解码，返回可证前缀
```

### 4.4 异常

`RevLayerError` 为基类；细分为 `SpecError`、`ShapeError`、`CacheError`、
`TruncatedCacheError`、`SampleError`、`UnknownSampleError`、`SampleExistsError`、
`PausedSampleError`、`ReorderError`。

## 5. 验证范围（均为本地合成数据，实际执行）

验收命令 `python3 -m unittest discover -s tests -v` 的完整输出留档于
`validation-output.txt`：**Ran 54 tests … OK**（Python 3.11.6，macOS）。
`python3 demo.py` 输出留档于 `demo-output.txt`，结尾为
`RESULT: ALL ROUND-TRIPS OK`。

| 测试模块 | 用例数 | 覆盖的题面要点 |
|---|---:|---|
| `tests/test_codec.py` | 17 | 位宽/确定性字节向量；各基数（1,2,3,…,257,1000）与计数往返；混合基数；紧密度精确字节数；超大基数；每个字节切割的可证前缀；strict 异常元数据；`CacheBuffer` 索引、截断不串样本、重复 id 拒绝、manifest |
| `tests/test_layer.py` | 12 | 负数地板除/非负余数不变量（200×6 组随机）；操作顺序与交换位置；负系数/负偏置；与独立 oracle `reference_forward/inverse` 对拍（20 组随机多层）；任意精度大整数；无整除层 0 字节；规格/形状校验；截断 `partial_inverse` 的可证分量与 `None` 标记 |
| `tests/test_runtime.py` | 18 | 暂停门控（全局 step 与显式 advance）；四重交错检查点（深度 0/1/2/3）；重排排列校验与字节序变化；逐层反向轨迹与记录的每层原激活逐一相等；`restore_all`；还原后重放缓存一致；`layer_summary`/字节报告数值核对；仅凭打包缓存重建全部余数并反演；对每个缓冲每个字节切割做 oracle 前缀断言；首尾记录截断不填入相邻样本；除 1 层 0 字节往返；空批 |
| `tests/test_boundary.py` | 5 | 40 组随机流水线（维度 1–6、1–4 层、随机整除含除数 1/混合、随机暂停/切换/推进调度）后全量还原 + 全切割前缀断言 + 字节数不变量；全负大数端到端；非方阵单层与转置维度两层链；打包顺序敏感性 |
| `tests/test_demo.py` | 2 | `demo.build_demo_runtime()` 交错场景断言与往返；`demo.main()` 实际运行输出含成功结论与截断章节 |

合成数据由带种子的 `random.Random` 生成（`revlayer/synthetic.py`），可重复；
演示中 `s3` 使用 120–300 位的超大整数以验证任意精度。测试中对每个截断位置都用
“真实数位的前缀”作断言，而不是只检查不报错。

## 6. 设计边界与如实说明

- 本工作区没有随题提供的骨架或外部测试套件；公开 API 由本实现定义并在本 README
  文档化，全部行为由上述仓库内测试与 `demo.py` 的实际执行断言支撑。未运行、也
  无法声称任何仓库外隐藏评测的结果。
- 未做性能/内存基准测量；“节省内存”体现在缓存只存余数位流（无整除层 0 字节，
  典型层每样本 1–2 字节），但运行时报告用的激活轨迹副本是诊断用途，可在不需要
  报告时不读取 `layer_summary` 的激活字段（核心反演只依赖 `LayerCache.packed`
  与层输出激活）。
- 仿射系数与激活均要求整数（题面“整数激活”）；浮点仿射不在可逆整数语义范围内，
  规格构造会拒绝非整数系数。
- 多层链要求相邻层两半宽度按交换契约衔接：第 `i` 层输出对长度为
  `(right_dim_i, left_dim_i)`，故第 `i+1` 层应声明
  `left_dim_{i+1} = right_dim_i`、`right_dim_{i+1} = left_dim_i`；方形等宽
  场景无此约束。不匹配会在前后向触发明确的 `ShapeError`。
- 所有代码仅使用 Python 标准库；未安装任何依赖、未访问网络、未读取任何凭据或
  工作区外材料。实现只包含题面规定的防御性解析与重建逻辑，不含任何攻击/利用载荷。
