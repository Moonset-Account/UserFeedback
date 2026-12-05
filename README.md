# shadow_forensics — 档案照片杆影日期核对库

一个纯 Python 3.11（仅标准库）的取证辅助库：利用现场固定直杆在多张档案照片中的
影长与影尖方向，核对照片集的标注日期。相机整组照片的北向标定可能整体偏转一个
未知角 δ，本库对每个候选日期输出**仍可能的首张拍摄分钟**及对应的 **δ 偏转角范围**。

本库只做防御性的日期一致性判断：全部输入由调用方提供（合成或编目数据），
不访问网络、文件、设备或真实账户，不处理真实影像。

## 模型与语义

- 杆高 `h`、影长 `s` 隐含太阳高度角 `α = atan2(h, s)`；候选分钟的编目高度角须
  在 `altitude_tolerance`（默认 0.5°）内与之相符。
- 影尖真实方位 = 太阳方位 + 180°。设相机北向整体偏差为 δ（整组照片共享），则
  相机坐标系下测得方向 `m_i` 满足 `m_i + δ ≡ 方位_i + 180° (mod 360)`。
  每张照片把 δ 约束到圆弧 `c_i ± ε`，其中
  `c_i = (方位_i + 180° − m_i) mod 360`，`ε` 为影尖方向误差。
- 第 i 张照片的拍摄分钟 = 首拍分钟 + `offset_minutes_i`（已知的整分钟差）。
- **仅检查太阳编目中给出的整分钟**，不做插值；某张照片所需分钟缺失则该首拍
  分钟不可行。
- 太阳高度 ≤ 0（地平线以下）时没有可用地面影子，对应分钟一律排除。
- 同一首拍分钟下，所有照片的 δ 圆弧在圆周上求交：
  - 交集为空 → 该分钟排除；
  - 交集跨过 0°/360°（北向）时两侧都参与匹配，结果以回绕区间表示；
  - 交集为两段互斥区间时（宽圆弧可在圆周两侧同时重叠）**分别保留**。

## 公开 API

```python
from shadow_forensics import (
    SunSample,           # (minute, altitude, azimuth) 某候选日某整分钟的太阳位置
    PhotoObservation,    # (offset_minutes, shadow_direction) 相机系影尖方向测量
    AngleInterval,       # (start, end)；start > end 表示跨 0° 回绕；.contains(angle)
    StartCandidate,      # (minute, offset_intervals)
    intersect_offset_arcs,           # 圆周圆弧求交原语
    find_start_candidates,           # 主入口
)
```

### `find_start_candidates(...) -> dict[date, list[StartCandidate]]`

| 参数 | 含义 |
| --- | --- |
| `pole_height` | 现场测得的杆高（任意一致单位，> 0） |
| `shadow_length` | 现场测得的影长（同单位，> 0） |
| `direction_tolerance` | 影尖方向误差 ε（度，圆弧半宽） |
| `sun_by_date` | `{date: [SunSample, ...]}` 各候选日逐分钟太阳高度/方位 |
| `photos` | `[PhotoObservation, ...]`，首张 `offset_minutes=0`，偏移为整分钟且唯一 |
| `altitude_tolerance` | 隐含高度角容差（度，默认 0.5） |

返回每个输入日期（均会出现，可能为空列表）对应的候选首拍分钟列表，按分钟
升序；每个 `StartCandidate.offset_intervals` 为该分钟下仍可能的 δ 区间（互斥
区间分别保留，按 `start` 排序）。

非法输入（非正杆高/影长、负容差、空照片集、重复/负偏移、分钟越界、同一日期
分钟重复等）抛出 `ValueError`。

### 示例

```python
from datetime import date
from shadow_forensics import SunSample, PhotoObservation, find_start_candidates

sun = [SunSample(minute=600 + i, altitude=45.0, azimuth=100.0 + 0.25 * i)
       for i in range(30)]
photos = [PhotoObservation(0, 250.3), PhotoObservation(10, 247.6)]
result = find_start_candidates(
    pole_height=2.0, shadow_length=2.0, direction_tolerance=2.0,
    sun_by_date={date(2024, 6, 1): sun}, photos=photos,
)
for cand in result[date(2024, 6, 1)]:
    print(cand.minute, [(iv.start, iv.end) for iv in cand.offset_intervals])
```

## 运行测试

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围（基于本地合成数据的实测）

`tests/test_shadow_forensics.py` 共 23 个用例，全部通过，覆盖：

- 正常场景：单照片恢复 δ 区间；多照片共享 δ 求交并缩窄区间；多日期独立评估；
  结果按分钟排序。
- 题面要求的边界：太阳在地平线以下（含后续照片落入黑夜分钟）无可用影子；
  影长/隐含高度角不符的过滤；所需整分钟缺失时不做插值直接排除；仅检查编目
  给出的整分钟。
- 题面要求的交错情况：δ 区间跨过 0°/360° 时两侧均匹配（`wraps`/`contains`
  双向验证）；同一分钟两段互斥 δ 区间分别保留；测量方向按模 360 归一化。
- 输入校验：各类非法参数抛出 `ValueError`。

局限：本库只做几何一致性筛选，不处理真实照片成像畸变、地形遮挡、时区/真太阳
时换算等现实因素；`altitude_tolerance` 的取值需按现场测量精度设定。
