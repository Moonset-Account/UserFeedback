# 离散事件总线内核（逐位仲裁 + 位填充）

模拟多台现场采集节点在共享总线上发帧的排队行为：标识符逐位仲裁（显性 0
覆盖隐性 1）、指定位填充区连续 5 个同值位后插入反位、同标识符不同载荷
按给定错误退避规则重试，并输出每帧真正占线的区间与每次让出位置，支持
由采样轨迹反查排队原因。

纯标准库实现，无第三方依赖，Python 3.11。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

使用示例：

```python
from bus_kernel import BusKernel, Frame

kernel = BusKernel(bit_time=1.0, interframe_gap=3.0, max_retries=3)
frames = [
    Frame(node_id="A", ready_time=0.0, arbitration="001", data="10", frame_id="FA"),
    Frame(node_id="B", ready_time=0.0, arbitration="010", data="01", frame_id="FB"),
]
result = kernel.simulate(frames)

for iv in result.busy_intervals():   # 每帧真正占线的区间
    print(iv)
for y in result.yields:              # 每次仲裁让出的位置
    print(y)
print(result.bus_state_at(1.5))      # 采样轨迹反查
print(result.queue_reasons("FB"))    # FB 排队原因列表
```

## 公开 API

### `Frame`（不可变数据类）
| 字段 | 含义 |
|---|---|
| `node_id` | 节点标识 |
| `ready_time` | 节点就绪时刻 |
| `arbitration` | 二进制仲裁字段，`"0101"` 或 `[0,1,0,1]`，非空，各帧等长 |
| `data` | 数据位，可为空 |
| `frame_id` | 帧标识，缺省自动生成 |

### `BusKernel(bit_time=1.0, interframe_gap=3.0, max_retries=3, backoff_rule=None)`
- `bit_time`：位时长；`interframe_gap`：帧间隔（比特时间倍数，不参与填充）。
- `max_retries`：允许的错误重试次数（首次尝试不计），超限判失败。
- `backoff_rule`：`fn(attempt, node_id) -> 延迟`，`attempt` 为已出错次数
  （从 1 开始）；缺省为二进制指数退避 `2**(attempt-1)` 个比特时间。
- `simulate(frames) -> SimulationResult`。

### `SimulationResult`
- `intervals: list[BusyInterval]` — 每次发送尝试真正占线的区间
  （`start/end/kind('success'|'error')/attempt/stuff_times`），含失败尝试。
- `yields: list[YieldEvent]` — 每次让出：节点、时刻、（填充后）比特下标、
  本轮仲裁起始时刻。
- `failures: list[FailureRecord]` — 重试超限的帧。
- `busy_intervals(frame_id=None)` / `successful(frame_id)` — 区间查询。
- `bus_state_at(t) -> ('busy', frame_id) | ('idle', None)` — 采样时刻状态。
- `queue_reasons(frame_id) -> list[str]` — 按时间排序的排队原因
  （被谁占用、在哪位让出、冲突重试、最终失败），用于反查。

### `apply_bit_stuffing(bits) -> (stream, stuff_indices)`
独立的位填充函数，便于核对填充行为。

## 模型约定

- 同一比特时间总线电平为所有在发节点输出位的最小值（显性 0 覆盖 1）。
- 发 1 读到 0 的节点立即退出本轮仲裁，保留原帧，下一轮重新竞争。
- 填充区 = 仲裁字段 + 数据字段；连续 5 个同值位后插入反位，填充位本身
  作为新游程的第 1 位参与后续计数；帧间隔不填充。
- 仲裁在填充后的比特流上逐位进行，因此填充位会推迟决胜位的位置。
- 仲裁字段相同而载荷不同的节点在数据段发散：该轮按错误处理，总线被
  占用到发散位结束，冲突各方按退避规则重试，超限返回失败。
- 一帧传输中途就绪的节点不能加入本轮仲裁，等待下一轮。
- 仲裁字段（未填充）长度必须一致，否则抛 `ValueError`。

## 验证范围（tests/test_bus_kernel.py，21 个用例，全部实测通过）

- 位填充：不足 5 位不填、满 5 位插入、填充位计入下一游程的级联填充、空输入。
- 单帧：就绪时刻即发、填充延长占线区间、位时长缩放。
- 仲裁：显性 0 胜出与败者下轮重发、多节点在不同位让出、决胜位落在
  填充位之后（交错情形）、迟到节点即使标识符更优先也必须等待。
- 冲突退避：同标识符不同载荷报错并按给定规则退避后各自成功、
  超过重试上限返回失败且失败尝试仍记录占线区间、缺省指数退避序列。
- 轨迹反查：`bus_state_at` 采样、`queue_reasons` 解释让出/占用/失败。
- 输入校验：仲裁长度不一致、非法位、空仲裁字段、非法内核参数。
