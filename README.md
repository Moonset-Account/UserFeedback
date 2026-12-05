# 电网频率录音复核模块（grid_forensics）

取证场景：给定一段录音逐秒估出的电网频率（观测）与基准站当天的同类记录
（基准），定位录音可能对应的起止秒，并判断中间是否存在一次剪接。

- 设备存在**未知但全段固定**的频率偏置；
- 逐点读数有给定误差半径 `tolerance`；
- 缺测点以 `None` 表示，不参与约束；
- 未剪接时两边每秒同进；剪接允许跳过给定闭区间内的一段基准秒数；
- 平坦片段等证据不足的情形**保留全部歧义**，不做唯一性裁决。

仅使用 Python 3.11 标准库，无第三方依赖；全部测试基于本地合成数据，
离线运行，不接触真实账户、设备或外部系统。

## 模型与约定

设观测长度为 `n`、基准长度为 `m`，秒序号均为整数。

- 偏置约定：`bias = 观测值 - 基准值`。
- 观测点 `i` 与基准秒 `t` 配对的可行条件：

  ```
  |obs[i] - (ref[t] + bias)| <= tolerance
  ```

  即该配对要求偏置落在闭区间

  ```
  [obs[i] - ref[t] - tolerance, obs[i] - ref[t] + tolerance]
  ```

  任一侧为 `None` 时该秒不提供约束。
- 一个候选可行，当且仅当它覆盖的全部有效配对的偏置区间**交集非空**，
  从而保证剪接前后两段共用同一个偏置。
- 未剪接映射：`obs[i] -> ref[start + i]`。
- 一次剪接（剪接位于观测秒 `k` 之前，`1 <= k < n`，跳过 `gap` 个基准秒）：

  ```
  obs[i] -> ref[start + i]        i < k
  obs[i] -> ref[start + i + gap]  i >= k
  ```

  其中 `gap` 取自闭区间 `[min_gap, max_gap]` 的整数。
- 输出保留所有可行 `(start, splice_index, gap)` 及其公共偏置区间。

## 公开 API

### `find_alignments(observed, reference, tolerance, min_gap=0, max_gap=0)`

参数：

| 参数 | 说明 |
| --- | --- |
| `observed` | 录音逐秒频率序列，长度 n，缺测秒为 `None` |
| `reference` | 基准站逐秒频率序列，长度 m，缺测秒为 `None` |
| `tolerance` | 非负读数误差半径，与频率同量纲 |
| `min_gap`, `max_gap` | 剪接跳过基准秒数的闭区间；默认均为 0，即只评估未剪接；`max_gap >= 1` 时枚举剪接候选（建议 `min_gap >= 1` 以避免与未剪接候选重复） |

返回 `AlignmentCandidate` 列表，按
`(start, splice_index, skipped_seconds)` 排序。非法入参抛出 `ValueError`；
录音长于基准等无可行解释的情形返回空列表。

### `AlignmentCandidate`（不可变 dataclass）

| 字段/属性 | 含义 |
| --- | --- |
| `start` | 录音第 0 秒对应的基准秒序号 |
| `end` | 录音最后一秒映射到的基准秒序号（含跳过秒数） |
| `splice_index` | 剪接后第一个观测秒索引；`None` 表示未剪接 |
| `skipped_seconds` | 剪接跳过的基准秒数（未剪接为 0） |
| `splice_ref_second` | 剪接后首个基准秒序号；未剪接为 `None` |
| `bias_low`, `bias_high` | 公共偏置闭区间 `[bias_low, bias_high]`；无任何有效配对时为 `(-inf, inf)` |
| `is_spliced` | 是否为剪接候选 |
| `bias_interval` | `(bias_low, bias_high)` 元组 |

### `pair_interval(observed, reference, tolerance)`

返回单个配对对偏置施加的闭区间；任一侧为 `None` 时返回 `None`。

## 使用示例

```python
from grid_forensics import find_alignments

reference = [50.10, 50.12, 50.09, 50.11, 50.13, 50.08, 50.14]
observed = [50.42, 50.39, 50.41, 50.44]  # 设备偏置约 +0.3

# 只查未剪接
for c in find_alignments(observed, reference, tolerance=0.05):
    print(c.start, c.end, c.is_spliced, c.bias_interval)

# 允许一次剪接，跳过 1~3 个基准秒
for c in find_alignments(observed, reference, 0.05, min_gap=1, max_gap=3):
    print(c.start, c.splice_index, c.skipped_seconds, c.bias_interval)
```

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围

`tests/test_frequency_review.py` 含 17 个合成数据用例，覆盖：

1. 变化序列下未剪接对齐的唯一识别、起止秒与偏置区间；
2. 真实剪接数据在“仅查未剪接”时无解、启用剪接枚举后定位
   起点 / 剪接位置 / 跳过秒数；
3. 剪接前后两段必须共用同一偏置（偏置冲突候选被拒绝，一致时通过）；
4. 平坦片段保留全部起点与剪接位置歧义（含精确候选计数）；
5. 平坦区内多个剪接位置交错可行、变化点错配被拒绝；
6. 剪接秒数区间 `[min_gap, max_gap]` 的闭区间边界、起点贴边、
   位置交错，以及录音填满基准时剪接不可行；
7. 全 `None` 录音（偏置无约束为 `(-inf, inf)`）与单侧缺测仍可锚定；
8. 误差半径边界：区间相切可行、略小即不可行；
9. 偏置区间随多证据交叠收窄直至退化为点；
10. 参数校验（空序列、负误差、非法剪接区间）；
11. 固定种子随机噪声合成：真实偏置始终落在候选区间内；
12. 候选不可变、结果确定性排序；
13. 默认不枚举剪接；
14. 针对后缀 off-by-one 的回归测试（剪接后第一个观测点自身的约束
    不得被漏掉）。

此外在开发期用独立编写的朴素三重穷举 oracle（逐点直算区间交集）做了
400 组随机参数（随机/平坦/混合/全缺测数据、不同容差与剪接区间）的
集合级交叉验证，结果与实现完全一致；并用 200 组植入真实剪接的合成数据
确认真实解释总被恢复且其偏置区间覆盖真实偏置。这些交叉验证为一次性
脚本，未固化进仓库；仓库内的实测证据以 `unittest` 套件为准。

## 复杂度

未剪接枚举为 O((m-n+1)·n)。剪接枚举为
O((m-n) · (G·n + n))，其中 `G = max_gap - min_gap + 1`；
前缀交集按起点只计算一次并在各 gap 间复用，后缀按 (起点, gap) 计算，
每个剪接位置的可行性判定为 O(1)。
