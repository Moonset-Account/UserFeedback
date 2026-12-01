# 离线专网公告接收端（哈希链延迟披露）

实现题面描述的离线接收模块：公告分组先带认证标签到达并缓存，发送端隔若干
时隙才公布密钥；接收端只依据**到达当时**的可信时钟上界决定是否纳入候验，
随后用单向摘要链补证，向应用有序释放已认证消息，并对越过保留窗口的缺口
形成带原因的缺失记录。

纯 Python 3.11 标准库实现（`hashlib` / `hmac`），无第三方依赖、无网络访问。

## 目录结构

```
receiver/
  __init__.py     公开 API 再导出
  primitives.py   SHA-256 摘要链、MAC 密钥派生、HMAC 标签、规范化 AAD
  models.py       数据模型、事件类型与判定原因常量
  receiver.py     OfflineReceiver 核心状态机
tests/
  sender_helper.py        本地合成发送端（造链、造分组/密钥/交接）
  test_primitives.py      密码原语与链校验
  test_admission.py       严格到达边界、时钟收窄不追认、密钥先披露拒绝
  test_key_disclosure.py  乱序/重复/跳格披露、坏密钥、保留窗口、时钟单调
  test_handover.py        换链绑定、未确认世代拒绝、有序跨链释放
  test_replay_trajectories.py  迟到披露 与 跨链同序号 重放轨迹
  test_end_to_end.py      单时间线全要素交错场景
demo_replay_trace.py     可运行的两类重放轨迹演示
```

## 公开 API

### 配置与数据（`receiver.models`）

- `ChainConfig(generation, commitment, slot_length_ms, disclosure_delay,
  retention_window, max_slot)`：一条链的静态参数。
  - 披露时刻：`disclosure_time_ms(s) = (s + d) * T`
  - 关闭时刻：`close_time(s) = (s + d + W) * T`
- `Packet(generation, slot, payload, tag, arrival_lower_ms, arrival_upper_ms)`
- `KeyPacket(generation, slot, key)`：一次密钥公布。
- `HandoverPacket(old_generation, anchor_slot, new_generation,
  new_commitment, new_max_slot, new_disclosure_delay,
  new_retention_window, tag)`：换链交接。
- 输出：`Release(generation, slot, payload)`、
  `MissingRecord(generation, slot, reason)`，以及各类事件
  （`RejectedEvent` / `ReplayEvent` / `KeyEvent` /
  `HandoverConfirmedEvent` / `GenerationSwitchedEvent` / `ClockEvent`）。

### 接收端（`receiver.receiver.OfflineReceiver`）

以首链配置构造：`OfflineReceiver(initial_config)`，四个入口方法均返回本次
调用产生的事件列表，并把全量事件累积在 `rx.events`：

| 方法 | 作用 |
| --- | --- |
| `handle_packet(packet)` | 分组到达：安全准入判断、候验、密钥已就绪时即时认证 |
| `handle_key(key_packet, observed_at_ms)` | 密钥公布：链校验、乱序/重复/跳格处理、补证候验 |
| `handle_handover(handover, observed_at_ms)` | 换链交接：旧链 MAC 认证并绑定新承诺/世代 |
| `advance_clock(upper_bound_ms)` | 显式推进可信时钟，触发保留窗口关闭 |

结果视图：`rx.releases`（有序已认证消息）、`rx.missing`（带原因缺失记录）、
`rx.events`（全量事件）、`rx.active_generation`、`rx.clock_high_water_ms`、
`rx.known_keys(generation)`、`rx.is_closed(generation, slot)`。

## 核心安全判断（仅防御性，不含任何攻击载荷）

1. **严格早到准入**：仅当 `arrival_upper_ms < (slot + d) * T` 才纳入候验；
   上界恰好等于披露时刻即拒绝（`late_arrival`）。
2. **时钟收窄不追认**：拒绝结论与当时观测值一起固化在内部 `_rejected` 中；
   同一时隙之后以更窄区间重投，只产生 `rejected_redelivery` 重放轨迹，
   结论不可翻转。时钟高水位只增不减。
3. **密钥先披露拒绝**：准入时若该时隙可信密钥已在握，按 TESLA 规则拒绝
   （`key_already_known`），防止“先披露后到达”的伪造。
4. **摘要链校验**：链关系 `K_{i-1} = H(K_i)`，承诺 `C = K_0`；密钥通过
   链校验才接受。接受高点密钥即沿链补出中间所有时隙密钥（覆盖跳格公布）；
   重复公布幂等（`key_duplicate`），冲突公布保留已确认密钥
   （`key_conflict`），过不了链的密钥拒绝（`bad_key`）。
5. **换链绑定**：交接分组必须在旧链锚点时隙通过 HMAC 认证，且显式绑定
   新世代号与新承诺；锚点密钥未到则缓存待证。未确认换链前的新世代分组
   一律拒绝（`unknown_generation`）。
6. **保留窗口与有序释放**：时隙在时钟越过关闭时刻后关闭。已认证消息按
   “世代 → 时隙”严格有序释放；未关闭且无结论的时隙保序等待；缺口越过
   保留窗口才记账，原因取 `no_packet` / `key_undisclosed` /
   `late_arrival` / `bad_tag` 等。

## 两类重放轨迹（见 `demo_replay_trace.py`）

- **迟到披露 `late_disclosure`**：时隙关闭后密钥才到。链验证仍通过
  （`key_late`），但密钥不入证、不改写既有缺失记录，只留重放轨迹。
- **跨链同序号 `cross_chain_same_slot`**：新世代出现与旧链相同时隙号。
  合法的新链消息独立成轨、正常认证；若分组载荷与标签逐字节照搬旧链
  （仅改世代号），标记为跨链重放副本，其 MAC 在新链密钥下必然失败。

## 运行方法

```bash
# 全量测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 隔离模式（忽略环境变量/用户站点，防止工作目录植入模块干扰）
python3 -I -m unittest discover -s tests -v

# 重放轨迹演示
python3 -I demo_replay_trace.py
```

## 验证范围（基于实际执行的断言）

24 个测试全部通过（普通模式与 `python3 -I` 隔离模式均实测 OK），覆盖：

- 密码原语：链承诺/密钥校验、错误密钥失败、AAD 规范化防歧义、HMAC 往返与篡改。
- 准入边界：上界等于披露时刻拒绝、早一毫秒准入；密钥已披露后到达拒绝；
  篡改分组在密钥到达时 MAC 失败；时钟收窄后重投不可追认。
- 密钥公布：乱序高点密钥沿链补证、重复幂等、冲突保留、坏密钥拒绝、
  时钟只增不减、跳格缺口在窗口关闭后记 `no_packet`、未披露记
  `key_undisclosed`。
- 换链：未确认世代拒绝、交接缓存与补确认、坏标签交接拒绝、重复交接幂等、
  旧链排空后才切换世代、跨链严格保序释放。
- 重放轨迹：迟到披露不改写缺失、关闭后迟到分组拒绝并重投留痕、
  跨链同序号并存与重放副本 MAC 失败。
- 端到端：单条时间线上交错乱序披露、跳格、窗口关闭、换链、重复/迟到
  披露与跨链同序号，断言完整的释放序列、缺失原因与全局有序性。

## 边界与约定

- 时间为整数毫秒；时隙号即公告序号，从 0 开始。
- 关闭判定采用 `floor(clock / T) - d - W`，因此时钟恰好落在关闭时刻
  整数倍上的当刻即关闭（测试中对 299/300 毫秒边界有专门断言）。
- 本模块只实现题面规定的防御性判断，不生成、不执行任何利用或规避载荷；
  所有测试数据均由 `tests/sender_helper.py` 在本机内存合成。
