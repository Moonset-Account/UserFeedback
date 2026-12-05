# RoPE 键缓存换基模块（rebase_kv）

长上下文推理在切换位置缩放表时，历史键缓存中的成对通道仍按旧角度旋转。
本模块在推理运行时对缓存页执行**换基（re-basing）**：按给定浮点误差把每对
通道旋转到新坐标，未参与旋转的通道原样保留；通过写时复制保证仍在服务的
旧会话继续读到旧键；重复切换到同一版本不会再次旋转。

纯 Python 3.11 标准库实现，无第三方依赖、无网络访问，全部使用本地合成数据。

## 公开 API（`rebase_kv.py`）

### 数据结构

| 名称 | 说明 |
| --- | --- |
| `RowRef` | 物理行引用 `(page_id, row_index)`。 |
| `KeyCache(page_size)` | 分页键缓存。`append_row(row) -> RowRef` 只追加；`read_row(ref)` 读取；`row_count()` 统计物理行数。物理行绝不原地改写。 |
| `SessionView(session_id, refs, version)` | 会话引用表：逻辑位置 -> 物理行，及当前键所处的缩放表版本。 |
| `RewrittenRow(logical_index, old_ref, new_ref)` | 一条实际被改写的记录。 |
| `RebaseResult(view, rewritten, shared, skipped)` | 换基输出：新引用表、实际改写的行、直接复用的逻辑位置、是否被幂等跳过。 |

### 核心函数

```python
rebase_session(cache, view, old_angles, target_positions, new_angles,
               target_version, tol=1e-6, pair_count=None) -> RebaseResult
```

- `old_angles[i][p]`：逻辑位置 `i` 第 `p` 对通道**最初使用的**旋转角度。
- `target_positions[i]`：逻辑位置 `i` 映射到的目标位置（索引 `new_angles`）。
- `new_angles[j][p]`：目标角度表。
- 对每对通道施加差角旋转 `R(new - old)`（二维旋转可交换，故与
  `R(new)·R(-old)` 等价），把键变到新坐标。
- 某位置所有差角绝对值均 `<= tol` 时复用旧物理行（记入 `shared`），否则
  写时复制生成新行（记入 `rewritten`）；旧物理行永不改写，因此不同会话
  可引用同一物理行而映射到不同目标位置，旧会话继续读到旧键。
- `view.version == target_version` 时幂等跳过（`skipped=True`），不会再次旋转。
- `pair_count` 默认取首行维度的一半（向下取整）；其余通道不参与旋转、原样保留。

### 校验辅助

| 函数 | 说明 |
| --- | --- |
| `rotate_key(raw_key, angles, pair_count=None)` | 从原始未旋转键按角度表重算旋转键。 |
| `dot(a, b)` | 点积（`math.fsum` 求和）。 |
| `max_abs_diff(a, b)` | 对应元素绝对差最大值。 |
| `max_score_error(cache, view, raw_keys, target_positions, new_angles, query, pair_count=None)` | 查询向量点积对照：换基后的键 vs 从原始未旋转键重算的键，返回两边注意力分数绝对差的最大值。 |

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

要求 Python 3.11（开发验证版本 3.11.6）。无需安装任何依赖。

## 验证范围（tests/test_rebase_kv.py，18 个用例，全部实测通过）

- **正常场景**
  - 换基后的行与从原始未旋转键按新角度重算的行逐元素一致（误差 ≤ 1e-9）。
  - 未参与旋转的通道原样保留。
  - 查询向量点积对照从原始未旋转键重算的结果（题面要求的校验方式）。
  - 写时复制：换基后旧物理行内容不变。
- **幂等**
  - 重复切换到同一版本：`skipped=True`、无改写、引用表不变、缓存行数不变。
  - 初始版本即目标版本时直接跳过。
- **边界**
  - 差角在 `tol` 内 → 复用旧行不改写但版本推进；刚超过 `tol` → 必须改写；
    `tol=0` 时任何非零差角都触发改写。
  - 空会话；`pair_count` 覆盖全部通道；奇数维度末尾通道保留。
  - 长度不一致、非法目标位置、负 `tol`、非法 `page_size` 均抛出 `ValueError`。
- **交错场景**
  - 两个会话引用同一物理行但映射到不同目标位置（恒等映射 vs 反向映射），
    各自读到正确的新键，旧物理行仍可被旧引用读取，物理行数账目一致。
  - 会话 A 换基期间，未换基的会话 B 点积结果逐分不变。
  - 同一会话逐级切换版本（v0→v1→v2），每级结果与从原始键重算一致，
    且最终版本重复切换幂等。
- **数学基础**：`R(b)·R(a) = R(a+b)` 分步旋转与一次性旋转等价（差角换基
  正确性的依据）。

## 限制与说明

- 单机单线程参考实现，聚焦换基语义正确性；未实现多 GPU/分布式缓存、
  内存回收（旧版本物理行的垃圾回收需由运行时按引用计数另行处理）。
- 旋转约定为逐对 `(x0, x1) -> (x0·cosθ - x1·sinθ, x0·sinθ + x1·cosθ)`，
  与常见 RoPE 实现一致；若目标运行时采用其他通道配对方式（如交错式），
  需在写入缓存前做通道重排，本模块不负责该重排。
