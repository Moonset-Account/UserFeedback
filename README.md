# 偏振膜层次序鉴定库（polarization_audit）

根据证件复核室拍摄的多张偏振标记照片，判定封存样片的膜层**先后次序**是否仍能
解释全部观测。全部运算使用标准库 `fractions.Fraction` 精确有理实现，无浮点误差、
无第三方依赖，适用于 Python 3.11。

## 数学模型

每个膜层在某**波段**、某候选**朝向**下给出一个 2×2 有理矩阵（题面“二阶有理
矩阵”）。标记点 `p` 穿过的膜层集合为 `path`，对候选全局次序 `π`（所有膜层的
一个排列），按真实穿过顺序作用——先穿过的层先作用于入射向量，总矩阵为

```
M = M_最后穿过 @ ... @ M_最先穿过
```

平方读数（强度）为

```
I_p = (a_pᵀ M v_p)²
```

其中 `v_p` 为入射向量、`a_p` 为分析片读出向量。所有量均为有理数，`I_p` 精确
可算。

每张照片 `j` 的**全部点共用一个整数曝光倍率** `e_j ∈ [exposure_low, exposure_high]`。
相机截幅区间 `[clip_low, clip_high]` 把读数分成三类：

| 观测值位置 | 分类 | 约束形式 |
| --- | --- | --- |
| `clip_low < value < clip_high` | 精确读数 `EXACT` | 等式 `e·I = value`，且 `e` 必须是整数 |
| `value ≥ clip_high` | 上饱和 `HIGH_SATURATED` | 单侧下界 `e·I ≥ clip_high`，**不反推唯一亮度** |
| `value ≤ clip_low` | 下饱和 `LOW_SATURATED` | 单侧上界 `e·I ≤ clip_low`，**不反推唯一亮度** |

饱和读数只承担单侧约束：库内不存在把截断报告值还原成某个唯一真实亮度的步骤，
可行曝光倍率以整数集合（可能含多个值）返回。

## 公开 API

```python
from polarization_audit import (
    Layer, Point, Photo, Observation, ObservationKind,
    Solution, UndeterminedPair, AuthenticationResult,
    authenticate, feasible_exposures, reading_intensity,
)
```

### 输入数据类

- `Layer(layer_id, matrices)`
  - `matrices = {波段: [朝向0的2×2矩阵, 朝向1的2×2矩阵, ...]}`
  - 矩阵元素接受 `int` / `Fraction` / 分数字符串（如 `"1/2"`）。
  - 同一层的朝向在所有照片（波段）中统一；不同波段的候选数允许不同（同一物理
    朝向在某波段可能不可区分），全局枚举取并集，超出某波段候选数的朝向序号在
    该波段自动判为不可行。
- `Point(point_id, path_layer_ids, observation, incident=None, analyzer=None)`
  - `path_layer_ids` 顺序无关，真实次序由全局排列决定；向量省略时继承照片默认值。
  - `observation` 可传裸有理数（按所属照片截幅区间自动分类）或显式 `Observation`。
- `Photo(photo_id, band, points, exposure_low, exposure_high,
        clip_low=0, clip_high=255, default_incident=None, default_analyzer=None)`

### 主入口

- `authenticate(layers, photos) -> AuthenticationResult`
  - 枚举膜层全排列 × 各层候选朝向；对每张照片以 `Fraction` 区间求交得到可行
    整数曝光集合，任一照片为空即淘汰该候选。
  - `AuthenticationResult` 字段：
    - `feasible_solutions: tuple[Solution, ...]` —— 全部容许的完整解
      （次序 + 每层朝向序号 + 每张照片曝光倍率，取最小可行倍率作代表）；
    - `feasible_orders` —— 去重后的全部容许膜层次序；
    - `determined_relations` —— 所有可行解中一致成立的 `(前, 后)` 膜层对；
    - `undetermined_pairs: tuple[UndeterminedPair, ...]` —— 确定不了先后的
      膜层对，每个附 `solution_a_before_b` 与 `solution_b_before_a` 两个
      **次序相反的完整解**；
    - `feasible` 属性表示是否存在可解释全部观测的次序。
- `feasible_exposures(layers, photo, order, orientations) -> tuple[int, ...]`
  - 查询某候选次序 + 朝向下，单张照片所有点共同容许的全部整数曝光倍率；
    无可行整数时返回空元组。
- `reading_intensity(layers, order, path_layer_ids, incident, analyzer,
                     band, orientations) -> Fraction`
  - 单点正向模型，返回精确平方读数。

## 运行方法

```bash
# 标准运行（题面要求的命令）
python3 -m unittest discover -s tests -v

# 隔离模式（-I 屏蔽用户站点包与脚本目录注入，需显式给出工作区路径）
python3 -I tools/independent_crosscheck.py

# 独立交叉复核（朴素逐次作用向量 + 暴力枚举，与库实现互不从属）
python3 tools/independent_crosscheck.py
```

不需要安装任何依赖；库代码仅使用 `fractions`、`itertools`、`math`、`dataclasses`、
`enum` 等标准库。

## 目录结构

```
polarization_audit/
    __init__.py        # 公开 API 导出
    core.py            # 数据类、正向模型、曝光区间求解、枚举与结论汇总
tests/
    __init__.py
    scenario.py        # 本地合成数据（3 膜层 × 2 波段，含错误朝向候选）
    test_forward_model.py
    test_authenticate_scenario.py
    test_saturation.py
    test_exposure.py
    test_validation_and_edge.py
tools/
    independent_crosscheck.py
```

## 验证范围（本地合成数据，共 44 个断言用例 + 1 个独立交叉复核）

合成场景：膜层 `L0/L1` 为两个方向的剪切矩阵、`L2` 为 90° 旋转矩阵；波段 G 为
R 的 2 倍缩放，并为 `L2` 额外提供零矩阵“错误朝向”。真实封存次序 `(0,2,1)`。
精确读数表先由独立脚本离线生成，再对关键链路人工手算交叉复核（例如
`M1·M2` 链路标量 −2 平方为 4、空路径退化为单位矩阵基线 121）。

已实测覆盖：

1. **正向模型与真实作用次序**
   - 单层强度手算值；两层链路 `(0,1)` 得 4、`(1,0)` 得 9，证明先穿先作用；
   - 路径外层被跳过；空路径按单位矩阵处理；
   - 非整数有理矩阵（`diag(1/2, 2)`）结果为精确 `Fraction(1, 4)`。
2. **正常鉴定场景**
   - 全部 6 个排列枚举后仅 `(0,2,1)` 与 `(2,0,1)` 两个次序仍被容许；
   - 膜层对 `(0,2)` 确定不了，结果中附两个次序相反的完整解；
   - `(0,1)`、`(2,1)` 两对的先后关系被一致确定；
   - 精确点把 R1 曝光唯一锁死为 2、G1 锁死为 1。
3. **饱和单侧约束（题面硬性要求）**
   - 等于截幅端点即判饱和；上/下饱和分别只产生下界/上界；
   - 同一饱和报告值下真实强度 1 与 9 的两个候选都保留，可行倍率为整数集合
     而非单一值，验证没有强行还原唯一亮度；
   - 零强度只接受下饱和/零值精确，正读数或上饱和一律无解。
4. **整数曝光倍率与共用约束**
   - 非整数所需倍率被拒绝；区间外倍率被拒绝；有理边界的 `ceil/floor` 取整；
   - 同照片两点要求不同倍率时无解；不同照片倍率相互独立。
5. **边界与交错情况**
   - 不同点穿过不同层子集时，子路径观测的可行交集正确压缩全局次序，加入全穿
     层点后可唯一化并给出全部三对确定关系；
   - 点级向量覆盖照片默认向量；无解场景返回空结论且不构造带空解的膜层对；
   - 重复 ID、缺失波段矩阵、未知膜层引用、矩阵形状错误、缺失向量等输入校验；
   - 跨波段统一朝向枚举：零矩阵错误朝向被 G 波段精确点排除。
6. **独立交叉复核**（`tools/independent_crosscheck.py`）
   - 用与库无关的“逐次作用向量 + 全暴力枚举 + 逐整数检查”重新计算，可行次序、
     朝向组合、每张照片的曝光集合与库结论逐项断言一致。

## 安全说明

本库只实现题面规定的防御性鉴定判断：输入为膜层矩阵与观测读数，输出为容许次序
与单侧/等式约束结论。不包含、也不生成任何利用、入侵、攻击或规避载荷；不读取
凭据、不发起任何网络访问、不上传材料、不安装依赖。
