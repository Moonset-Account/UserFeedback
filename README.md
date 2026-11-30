# 低功耗链路测试台 · 接收窗口分析模块

对"一端按周期切换发送频段、另一端分段唤醒监听"的链路做窗口分析：在所有
允许的相位轨迹上求**最晚的首次完整接收时刻**；若存在一直错过的轨迹，则
给出该轨迹的**逐帧相位见证**。纯 Python 3.11 标准库实现，无第三方依赖。

## 模型约定

时间为离散整数时隙 `t = 0 .. T-1`（`T = session_slots`）。

- **发送端**按 `tx_bands` 周期发送：`tx_bands[t % P]`。
- **接收端**按 `rx_bands` 周期监听，表项为频段号或 `None`（睡眠）；时隙 `t`
  使用的表项下标为 `(t + phase) % Q`，`phase` 为相对发送端的相位。
- **初始相位差**：`phase0 ∈ [-max_initial_phase, +max_initial_phase]`。
- **超帧边界微调**：边界为 `t = F, 2F, …`（`F = superframe_slots`，`t < T`）。
  每个边界可选微调 `δ`，`|δ| ≤ max_adjust_per_frame`，自边界时隙（含）起
  生效；整次会话 `Σ|δ| ≤ drift_budget`（总漂移预算，因此不能每一帧都独立
  取最坏偏移）。
- **换频静默**：发送频段在时隙 `u` 相对上一时隙变化（发送表双向周期延拓
  判定，含环绕点）时，时隙 `u .. u+S-1` 静默（`S = switch_silence`）。
- **成功接收**：接收端清醒 ∧ 发送端未静默 ∧ 两端频段一致。
- **前导符**：需 `K = preamble_slots` 个连续成功接收时隙。接收跨越任一
  周期末尾仍可连续累计；接收频段变化（换频）、监听睡眠、发送静默、频段
  失配都会中断累计（清零）。
- **首次完整接收时刻**：连续计数首次达到 `K` 的时隙下标（0 起）。

## 公开 API（`window_analysis.py`）

| 名称 | 说明 |
| --- | --- |
| `LinkConfig` | 会话配置（不可变 dataclass，构造时校验，非法参数抛 `ValueError`）。字段：`tx_bands, rx_bands, max_initial_phase, switch_silence, preamble_slots, superframe_slots, max_adjust_per_frame, drift_budget, session_slots`。 |
| `analyze_session(cfg) -> AnalysisResult` | 核心分析。状态 DP 枚举所有允许轨迹（相位 × 已耗预算 × 连收计数 × 连收频段）。 |
| `AnalysisResult` | `status`（`"completed"` / `"missed"`，见常量 `STATUS_COMPLETED` / `STATUS_MISSED`）、`latest_completion_slot`（completed 时为最晚首次完整接收时隙，否则 `None`）、`witness`（missed 时为 `PhaseWitness`，否则 `None`）。 |
| `PhaseWitness` | 逐帧相位见证：`initial_phase`、`adjustments`（每个超帧边界的 δ）、`frame_phases`（每个超帧实际使用的累计相位）。 |
| `simulate_trajectory(cfg, initial_phase, adjustments) -> int \| None` | 按给定轨迹独立模拟，返回首次完整接收时隙或 `None`（一直错过）。可用于复核见证。 |
| `reception_band_at(cfg, t, phase) -> int \| None` | 单时隙接收判定：成功返回接收频段，否则 `None`。 |
| `boundary_slots(cfg)` / `tx_band_at` / `tx_band_changes_at` / `is_tx_silent` / `rx_band_at` | 边界列表与单点查询辅助函数。 |

### 用法示例

```python
from window_analysis import LinkConfig, analyze_session

cfg = LinkConfig(
    tx_bands=(1, 1, 1, 1),
    rx_bands=(None, None, None, 1),  # 每 4 拍只监听 1 拍
    preamble_slots=1,
    superframe_slots=1,              # 每拍都是超帧边界
    max_adjust_per_frame=1,
    drift_budget=2,                  # 总漂移预算：最多躲避两次
    session_slots=12,
)
res = analyze_session(cfg)
assert res.status == "completed"
assert res.latest_completion_slot == 9   # 预算耗尽后最晚在时隙 9 收齐
```

## 运行方法

```bash
cd <本工作区>
python3 -m unittest discover -s tests -v
```

要求 Python 3.11（开发验证版本 3.11.6），仅使用标准库。

## 验证范围

测试位于 `tests/test_window_analysis.py`，全部使用本地合成数据，共 14 项，
均已实际执行通过：

- **正常场景**：恒定同频段下按时收齐；接收跨越发送/接收表周期末尾（含两端
  周期不同）仍连续累计；前导符恰好在会话最后一个时隙收齐。
- **中断语义**：监听睡眠中断累计；逐拍换频中断累计（对照：同频段停留两拍
  即可收齐）；换频静默（含周期环绕点触发的静默）使成功时隙孤立化。
- **相位与漂移**：最坏初始相位被正确选中；总漂移预算约束下"每帧独立最坏
  偏移"不可行（预算 0 → 时隙 3 收齐，预算 2 → 时隙 9，预算充足 → 一直
  错过）；微调只在超帧边界生效（首次监听拍落在边界之后时，边界处只能
  移动有限拍）。
- **验收边界场景**：频段常常重合一拍（约每两拍一次）但完整前导符始终收
  不到的配置，判定为 `missed` 并给出逐帧相位见证；所需时隙数超过会话
  长度同样判定 `missed`。
- **见证复核**：每个 `missed` 结果的见证都经 `simulate_trajectory` 实际
  重放断言确实一直错过，并校验 |φ0|≤Δ、|δ|≤m、Σ|δ|≤B、逐帧相位与微调
  自洽、帧数/边界数正确。
- **交叉验证**：手算用例与 40 组固定种子随机小配置，与独立暴力枚举
  （遍历全部初始相位 × 全部合法微调序列）的结果逐一比对一致。
- **参数校验**：空表、非法表项、非正 K/F/T、负预算等均抛 `ValueError`。

**未覆盖**：真实硬件/无线环境接入、非周期业务、超大会话规模的性能压测。
状态 DP 复杂度约为 `O(T · (Δ+B) · B · K · 频段数)` 的状态×转移展开，
适合测试台量级的合成配置；超大规模输入未做剪枝优化。
