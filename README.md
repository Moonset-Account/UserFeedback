# 双面透印印章判定（show-through classifier）

从正反两张已配准的灰度矩阵、纸边给出的镜像方向和一组候选透印系数出发，
判定每个像素的正面墨量是**肯定存在**、**肯定为零**还是**无法判断**；当
不存在任何可行的共同系数对时，指出发生矛盾的校样（单元）。全部输入均为
进程内合成矩阵，仅使用 Python 3.11 标准库，离线运行，无网络、账户或外部
设备访问，也不包含任何攻击/利用/绕过代码。

## 物理与采集模型

对一个已配准单元 `(r, c)`，设正面墨量 `f`、背面墨量 `b`（同一单元的两个
独立变量），纸张白底亮度 `W`，同一张纸共享一对透印系数 `(alpha, beta)`：

```
正面照片真实亮度  F = W - f - alpha * b     （背墨透到正面）
背面照片真实亮度  B = W - b - beta  * f     （正墨透到背面）
```

- **有限色阶**：`f, b` 只能取给定 `levels` 中的值（必须包含 0）。
- **量化取整**：照片按步长 `q` 取整为整数码 `0 .. max_code`，
  普通码 `v` 对应半开区间 `v <= 亮度 < v + q`；负亮度截到 0。
- **饱和下界**：码值达到 `max_code` 的像素只保证 `亮度 >= max_code`
  （高光饱和，无上界），饱和掩码默认由“码值 == max_code”自动生成。
- **镜像配准**：背面相机原图按 `mirror` 翻转后与正面对齐，
  `"h"` 为水平翻转、`"v"` 为垂直翻转、`None` 表示已对齐。

一个候选系数对是**可行的**，当且仅当每个单元都至少存在一组 `(f, b)`
同时满足正反两张量化照片。由于各单元只通过共享系数对耦合、单元内变量
独立，逐单元枚举即可得到整页可行性，无需额外全局约束。

## 判定语义（掩码三分类，互斥且覆盖全页）

- `definite_front`：在所有可行系数对的所有可行分解中，正面墨量恒 `> 0`；
- `definite_blank`：在所有可行分解中正面墨量恒 `== 0`
  （该单元仍可能只有背墨透印，并不代表纸张物理上空白）；
- `unknown`：既有正面无墨、也有正面有墨的整页可行分解。

对任一 `unknown` 单元，返回两个覆盖**整页每个单元**的可行分解见证：
`witness_with_front`（该单元正墨 `> 0`）与 `witness_without_front`
（该单元正墨 `== 0`）。若所有候选对都不可行，`feasible=False`，
`contradictions` 给出每个候选对首个无法解释的单元、对齐到的背页像素、
两侧码值/饱和状态及原因。

## 公开 API（`showthrough.py`）

| 名称 | 作用 |
| --- | --- |
| `quantize_brightness(brightness, q, max_code)` | 采集端量化（含黑位截断与高光饱和） |
| `brightness_matches(brightness, code, q, max_code, saturated)` | 判断真实亮度是否与观测码一致 |
| `mirror_index(r, c, rows, cols, mirror)` | 正面单元对应的背页原图坐标 |
| `flip_matrix(matrix, mirror)` | 按镜像方向翻转整页矩阵 |
| `cell_options(...)` | 单个单元所有可行 `(f, b)` 墨量组合 |
| `pair_feasible(...)` | 一个系数对的整页可行性，返回逐单元选项或 `None` |
| `analyze(front, back, levels, candidates, W, q, max_code, mirror=..., front_sat=..., back_sat=...)` | 主入口，返回 `AnalysisResult`（三张掩码、可行系数对、每单元可能正墨色阶、两个见证、矛盾校样） |
| `make_witness(per_pair_options, feasible_pairs, cell, want_zero)` | 构造一个整页可行分解 |
| `validate_decomposition(decomposition, front, back, W, q, max_code, mirror, ...)` | 独立复核分解是否逐单元重现两张照片（测试预言机） |
| `simulate_page(front_ink, back_ink, alpha, beta, W, q, max_code, mirror)` | 由真值墨量正向渲染合成照片，仅供测试造数 |

`AnalysisResult` 字段：`feasible`、`definite_front`、`definite_blank`、
`unknown`、`feasible_pairs`、`possible_front_levels`、`witness_cell`、
`witness_with_front`、`witness_without_front`、`contradictions`；
`result.mask("definite_front" | "definite_blank" | "unknown")` 可按名取掩码。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

不需要安装任何依赖（仅标准库）。隔离模式下手工运行示例时可用
`python3 -I` 并在脚本内 `sys.path.insert(0, <本目录>)`。

## 验证范围（`tests/test_showthrough.py`，23 个测试）

- **量化边界**：分箱下界包含/上界排除、黑位负值截断、高光饱和只给下界；
- **镜像配准**：`h`/`v`/`None` 坐标映射、翻转往返、正确方向可解而错误
  方向产生矛盾；
- **单元/系数可行性**：量化松弛使两组墨量同时可行、不可行系数对返回
  `None` 并定位矛盾校样；
- **三分类**：确定正面（非对称照片下正墨唯一可解释）、确定空白（只有
  背墨透印）、饱和空白纸在多对系数下仍确定空白、高光饱和掩盖浅墨导致
  `unknown`；
- **多候选交错**：分类取所有可行系数对的交集、单个坏单元否决整页系数对
  且其余单元仍可分类、三张掩码互斥且覆盖全页；
- **见证分解**：两个整页分解覆盖全部单元、在见证单元上正墨一零一正，
  并由独立的 `validate_decomposition` 逐单元复核两张照片；篡改过的分解
  必须被复核器检出；
- **矛盾上报**：无共同系数时为每个候选对给出首个矛盾单元与原因；
- **输入校验**：矩阵形状不一致、色阶不含 0、掩码名非法均抛错。

## 建模约定与局限

- 墨量以“亮度减损”为单位，与 `W/q/max_code` 同量纲；透印系数非负，
  枚举复杂度为 `O(单元数 × 候选对数 × |levels|²)`，适合题面规模与离线
  合成测试，未对超大页面做性能优化。
- 饱和模型只实现题面规定的高光饱和（亮度下界）；未观测到的黑位饱和不
  存在，负亮度统一截 0。
- `definite_blank` 的语义是“正面肯定无墨”，背墨透印的单元也归入此类；
  是否要求“正反两面都无墨”可在调用方结合 `pair_feasible` 的逐单元
  `(f, b)` 选项进一步区分。
