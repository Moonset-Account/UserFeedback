# tileconv：二维整数卷积链的分块执行器

端侧推理的整幅中间激活放不下芯片临时空间时，按**输出块逐块计算**再拼回原
输入。本包实现一条二维整数卷积（互相关）链的**水平条带分块执行器**：给定末
层一块输出矩形，用与执行完全相同的层参数把它**精确推回**每一层真正要读的
全局坐标；在芯片限定的临时格数内挑选能覆盖整幅输出的水平条带，并在多种切
法中选择**重复读取原图格数最少**的一种。

所有数值（输入、权重、偏置、激活、截断边界）均为 Python 整数，逐点截断是
整数到整数的饱和截断，全程无浮点。

## 卷积语义

单层采用深度学习常用的互相关定义：

```
z[y,x] = bias + Σ_{ky,kx} weight[ky][kx]
                        · input_padded[s_row·y − p_top + ky·d_row,
                                       s_col·x − p_left + kx·d_col]
out[y,x] = clip(z[y,x])          # 配置 clip_min/clip_max 时饱和截断
```

- 非对称零填充由四个独立量 `pad_top/pad_bottom/pad_left/pad_right` 描述；
- 步长 `stride_*`、膨胀率 `dilation_*` 为正整数；
- 落在激活网格外的读取一律**按需提供零**，不分配任何临时格；
- 输出尺寸 `out = (H + p_top + p_bottom − ((k−1)·d+1)) // s + 1`。

## 精确坐标推回

所有矩形使用半开全局坐标 `Rect(top, left, bottom, right)`（`bottom/right`
排他）。输出位置 `y` 读取的输入行范围为
`[s·y − p_top, s·y − p_top + (k−1)·d + 1)`；对一块输出矩形取并集得到单一
稠密矩形，再逐层向上推回。推回矩形可能越出本层激活网格，越界部分裁剪掉
（执行时按零提供），裁剪后的矩形面积才是真正驻留的临时格数。

## 临时格峰值与择优

- 条带只沿输出行切分，覆盖整幅输出宽度；
- 执行一个条带时，第 `l` 层输入工作矩形与第 `l+1` 层输出工作矩形**同时驻
  留**，峰值取所有相邻层对面积和的最大值；
- 每个条带的峰值都不得超过 `scratch_budget`；
- 择优键依次为：
  1. 各条带**原图稠密读取面积之和**最小（等价于重复读取最少，因为所有条带
     对原图读取的并集恒等于整图执行的读取范围）；
  2. 条带数最少；
  3. 条带高度序列字典序最小。

规划器用精确动态规划枚举全部可行切分（`tileconv/planner.py`），并附带一个
贪心实现 `plan_strips_greedy` 供交叉验证。

## 公开 API

| 符号 | 说明 |
| --- | --- |
| `Rect(top, left, bottom, right)` | 半开全局坐标矩形，含 `width/height/area/is_empty` |
| `intersect(a, b)` / `clip_rect(rect, h, w)` | 矩形交集 / 裁剪到激活网格 |
| `Conv2DSpec(...)` | 单层卷积参数：权重、步长、膨胀、四向填充、偏置、截断 |
| `Conv2DSpec.output_size(h, w)` | 输出 `(行数, 列数)` |
| `Conv2DSpec.input_read_rect(rect)` | 输出矩形 → 本层输入读取矩形（精确推回） |
| `ChainSpec(input_rows, input_cols, layers)` | 卷积链描述 |
| `analyze_chain(chain)` | 逐层推导各网格尺寸 |
| `plan_strips(chain, scratch_budget)` | DP 求最优水平条带切法，返回 `Plan` |
| `plan_strips_greedy(chain, scratch_budget)` | 贪心切法（验证用） |
| `run_full(chain, image)` | 整图逐层稠密执行（对齐基准） |
| `run_tiled(chain, image, scratch_budget, plan=None)` | 按条带分块执行，返回 `TileRunResult` |
| `diff_outputs(reference, tiled)` | 逐点比较两条执行路径 |
| `PlanningError` / `SpecError` | 预算不可行 / 参数非法 |

网格统一表示为 `dict[(row, col), int]`，只存储工作矩形内的点，可直接按全局
坐标索引与逐点比较。`Plan` 暴露：`strips`（每个 `PlannedStrip` 含
`output_rect`、逐层 `read_rects`/`stored_rects`、`peak_pair_cells`、
`image_read_cells`）、`strip_heights`、`peak_pair_cells`、
`image_read_total`、`image_read_union`、`repeated_image_reads`。

## 目录结构

```
tileconv/
  geometry.py   Rect、交集、裁剪
  layers.py     Conv2DSpec、输出尺寸、单层精确推回、截断
  chain.py      ChainSpec、analyze_chain、back_project、相邻层对峰值
  planner.py    条带 DP 规划、贪心、并集面积、可行性诊断
  executor.py   单点卷积、run_full、run_tiled、对齐辅助
  errors.py     SpecError / PlanningError
scripts/
  sample_run.py 题面样例（连跨两层步长、最后一带不足整带高）
tests/          unittest 测试与独立参考实现
```

## 运行方法

要求 Python 3.11.6，仅用标准库，无需安装任何依赖、无需联网。

```bash
# 题面样例：打印穷举切分、选中条带的逐层实际读入范围、逐输出对齐结果
python3 -I scripts/sample_run.py

# 完整测试套件
python3 -I -m unittest discover -s tests -v
```

> 测试在 `python -I` 隔离模式下运行；每个测试文件在导入被测包前用文件位置
> 把工作区根加入 `sys.path`，因此不依赖 `PYTHONPATH` 或已安装的包。

## 题面样例

`scripts/sample_run.py` 使用一条两层、**两层步长均为 2** 的链：

```
原图 17×9
  → 层0  3×3, stride=2, dilation=4, 填充 (top3,bottom0,left1,right1), 截断[-20,20]
  → 激活 6×2
  → 层1  1×1, stride=2, dilation=4, 填充 (top3,bottom0,left1,right2), 截断[-20,20]
  → 输出 5×3
```

临时格预算 `114` 下，穷举输出 5 行的全部 16 种整数切分可验证高度 `(2, 2, 1)`
是“重复读取原图格数最少”的最优切法，**最后一带只有 1 行高，不足整带高
（2）**。样例打印每个条带各层的原始读取矩形与裁剪后实际驻留矩形，例如第一
条带在层 1 输入侧的读取整体落在上填充区（驻留 0 格，全部按需补零）。最终
分块执行的 15 个输出与整图执行**逐点完全一致**（不一致点数 0）。

## 验证范围

测试套件共 44 个用例（`tests/test_*.py`），覆盖：

- **几何边界**：空矩形、半开坐标、交集、并集面积、越界裁剪；
- **层参数**：非法步长/膨胀/填充/核形状/截断配对校验、核大于填充画布报错、
  非对称填充输出尺寸、膨胀有效核、单点与块的精确推回（含负坐标与越界）；
- **卷积链**：逐层尺寸推导、整幅与部分输出的精确推回、越界裁剪与按需零、
  相邻层对峰值计算、空输出；
- **规划器**：预算非法/过小不可行、条带无缝铺满且不超预算、大预算退化为单
  带且零重复、重复读取账目恒等式、**DP 对穷举全部切分的一致性（12 条随机
  链 × 全部预算档）**、贪心不会优于最优解；
- **执行器**：`run_full` 对**独立参考实现**（显式物化填充画布的朴素双重循
  环，与被测实现零共享代码路径）在 20 条随机链上逐点一致；`run_tiled` 在偏
  紧预算下与 `run_full` 逐点一致、条带输出互不重叠且铺满、越界位置按需补零；
- **题面样例**：锁定 `(2,2,1)` 最优切法、短末带、精确读入范围与 15/15 输出
  对齐，以及重复读取格数 81 的账目。

## 设计与安全说明

- 本实现只做题面规定的防御性整数卷积计算与资源规划，不含任何网络、凭据读
  取或外部目标访问；不生成、不执行任何利用/攻击/规避载荷。
- 所有正确性结论均来自上述实际执行与断言；随机交叉验证使用固定随机种子，
  结果可复现。
