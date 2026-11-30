# 麦克风物理隐私灯验收器（合成硬件轨迹）

会议终端评审规则：麦克风**真正开始采样前**，物理隐私灯必须已经连续亮足规定的
前置时间；采样**停止后**隐私灯还要继续亮足规定的后置时间。本包只处理**合成硬件
轨迹**，不接触任何真实硬件、驱动或凭据。

## 模型与语义

时间为整数，所有区间采用半开区间 `[start, end)`，单位为合成时间 tick。

一次验收包含六类部件，每个部件有一个**整数时延区间** `DelayInterval(low, high)`：

| 部件 | 含义 |
| --- | --- |
| `power` | 供电域开关边沿的固定时延 |
| `capture` | 采集开关边沿的固定时延 |
| `primary` | 主灯路开关边沿的固定时延 |
| `backup` | 备用灯路开关边沿的固定时延 |
| `debounce` | 消抖门槛（脉冲需稳定至少该时长才生效） |
| `hold` | 亮度保持时长（灯灭沿后仍保持点亮） |

关键规则：

1. **同部件固定时延跨所有边沿沿用**：一次验收（一个 assignment）中，某部件选定
   一个整数时延后，该部件的每条边沿都使用同一个时延。穷举覆盖区间内所有整数组合。
2. **消抖撤销短脉冲**：状态变化必须保持至少 `debounce` 个 tick 才生效；严格短于
   门槛的脉冲被完全撤销（不产生任何边沿）；未成熟的反向边沿会取消挂起变化。
3. **亮度保持**：每个点亮区间尾部延长 `hold`，相邻延长段自动合并（可重触发）。
4. **两路取较亮者**：主灯与备灯的有效亮度取较亮者；在 0/1 亮度模型下即点亮区间
   的并集。
5. **真实采样区间**：供电域与采集同时为 on 的交集。
6. **验收窗口**：每段真实采样 `[s, e)` 扩展为 `[s-lead, e+tail)`；窗口内有效灯
   必须全程点亮，否则窗口减灯区间即为暗段（违例）。
7. **申请先后约束**：采集只能在供电申请 on 之后申请 on；供电只能在采集申请 off
   之后申请 off。`check_ordering` 会拒绝违反该约束的轨迹。

## 信号链

```
请求边沿 -> 部件固定边沿时延 -> 消抖 -> 点亮区间 -> 亮度保持
主灯路与备灯路结果取并集（较亮者胜）
供电 on 区间 ∩ 采集 on 区间 = 真实采样区间
```

## 公开 API

### `privacy_light.intervals`

- `merge_intervals(intervals)`：合并相交/相接区间，丢弃空区间。
- `intersect_interval_sets(a, b)`：区间集交集。
- `subtract_interval_sets(base, cut)`：从 `base` 中扣除 `cut`。
- `intervals_length(intervals)`：覆盖的整数时间点总数。

### `privacy_light.signals`

- `delay_edges(edges, delay)`：用同一固定时延平移全部边沿。
- `debounce_edges(edges, threshold)`：消抖；短脉冲撤销、挂起反向边沿取消。
- `edges_to_intervals(edges)`：闭合 0/1 边沿轨迹转点亮区间。
- `apply_hold(intervals, hold)`：尾部保持并合并。
- `signal_path_intervals(request_edges, delay, debounce, hold)`：单灯路完整信号链。
- `effective_light_intervals(primary, backup)`：两路取较亮者（并集）。
- `real_sampling_intervals(power, capture)`：真实采样区间。
- `light_value_at(intervals, t)`：整数时刻点查询。
- `simulate(...)`：给定一整套固定延时时，重放全部信号链，返回 `SimulationResult`
  （各部件区间、有效灯、采样区间、所需窗口、暗段违例）。

### `privacy_light.verifier`

- `DelayInterval(low, high)`：闭整数时延区间，校验非负、整数、`low <= high`。
- `AcceptanceSpec(...)`：一次验收的全部输入（四条轨迹、六个时延区间、前后余量、
  枚举上限 `max_assignments`）。
- `VerificationResult`：`accepted`、`total_assignments`、`clean_assignments`、
  `shortest_violation`、`conservative_dark_gaps`、`conservative_false_gap`、
  全部 `replays`。
- `Violation`：最短暗段 `interval`/`length`、可重放它的完整 `assignment` 与
  `replay`。
- `verify(spec)`：穷举所有可行固定延时组合并判定验收是否通过；存在缺口时给出
  **最短违例区间**及能复现它的一整套延时。
- `conservative_gap_analysis(spec)`：保守暗段估计。
- `enumerate_assignments(spec)`：按 `COMPONENTS` 规范顺序枚举全部延时组合。
- `validate_trajectory(...)` / `check_ordering(...)`：轨迹与申请先后校验。
- `COMPONENTS`：部件规范顺序元组。

最短违例的确定性选择规则：先比区间长度（最短优先），再比起点、终点，最后按
`COMPONENTS` 顺序比较延时赋值。

## 保守估计的假缺口 vs 真实可能熄灭

- **穷举判定（权威结论）**：`verify` 枚举每个部件区间内的全部整数组合，且一次
  运行内同部件所有边沿共用同一固定延时，因此完整保留跨边沿相关性。
- **保守估计（可能误报）**：`conservative_gap_analysis` 对每条边沿**独立**取最坏
  时延——亮沿取区间上界（最晚点亮）、灭沿取区间下界（最早熄灭），消抖与保持取
  区间下界。这丢弃了“一次运行固定一个延时”的相关性，可能报告真实不可达的暗段。
- 当 `conservative_dark_gaps` 非空但 `accepted` 为真时，`conservative_false_gap`
  为真：这些暗段是保守假缺口，而非真实可能熄灭。

## 运行方法

仅使用 Python 3.11 标准库，无需安装依赖。

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围（测试覆盖）

`tests/` 下 46 个测试，分三个模块：

- `test_intervals.py`：区间合并、相接/相交、扣除拆分、长度。
- `test_signals.py`：
  - 固定时延对所有边沿一致平移；
  - 消抖：稳定脉冲通过、严格短脉冲撤销、等长脉冲存活、零门槛直通、挂起反向边沿
    取消；
  - 保持延长与可重触发合并、完整信号链、两路较亮者并集、真实采样交集、点查询；
  - 单次重放的前后余量窗口、迟到灯前置违例、固定延时保持脉冲宽度。
- `test_verifier.py`：
  - 正常验收（单/多赋值全部通过）；
  - 真实违例：迟到灯最短暗段与可重放 bundle、后置余量缺口；
  - **保守假缺口**：同部件固定延时跨边沿相关，穷举全亮而保守独立极值报暗段；
  - **可变省电门控**：主备灯切换重叠，供电恢复时延两种取值一门控可行、一门控
    真实熄灭，并区分两种门控顺序的重放；
  - 消抖撤销：仅高门槛撤销主灯，且撤销产生最长暗段；
  - 亮度保持区间如何改变验收结论；
  - 两路较亮者兜底；
  - 输入校验：时延区间边界、闭合/交替/单调轨迹、空轨迹、申请先后约束、枚举上限；
  - 边界：全零参数、前置余量使所需窗口早于时间原点、固定延时保持脉冲宽度。

## 设计限制（如实记录）

- 采用穷举，可行赋值数为各区间宽度之积；超过 `max_assignments`（默认 100000）时
  显式抛出 `ValueError`，不做静默截断。
- 亮度模型为 0/1 二值，“较亮者胜”实现为区间并集；未建模多级亮度。
- 所有结论均来自上述测试的实际执行与断言；未连接、读取或上传任何真实目标。
