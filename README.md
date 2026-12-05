# longrpc —— 长连 RPC 双端会话状态机（本地合成实现）

纯 Python 3.11 标准库实现，无第三方依赖、无任何真实网络访问。模拟一条长连
RPC 链路上发送端按对端授予的**累计字节额度**发数据、接收端在解码器切换时
暂停的完整双端会话状态机，重点是三条边界记账、暂停/恢复封口握手、额度小于
历史积压时的“先消化积压”，以及保存-重启-重放后的等价性。

## 目录结构

```
longrpc/
  frames.py     帧定义与 JSON/base64 编解码（不可变 dataclass）
  session.py    SenderSession / ReceiverSession 双端状态机、快照/恢复
  transport.py  Network 本地内存链路：持久帧日志、投递水位、乱序、重放
tests/
  _scenario.py  合成工作负载与检查点脚本（被各 test_* 复用，本身不是测试）
  test_*.py     unittest 测试
```

## 三条记账边界

均为全局累计字节数，跨代延续、偏移不回零：

| 边界 | 所在端 | 含义 |
| --- | --- | --- |
| `sent` | 发送端 | 已经发送：DATA 帧已离开发送端的字节边界 |
| `acked` | 发送端 | 确认已消费：接收端 ACK 回告、对端应用已消费的边界 |
| `recv` | 接收端 | 已经收到：连续、无缺口到达的字节边界 |
| `consumed` | 接收端 | 应用已经取走的字节边界（ACK 回告的就是它） |

恒等关系：稳态下 `sender.sent == receiver.recv`、
`sender.acked == receiver.consumed`，且任何时刻 `sent <= granted`、
`recv <= granted`。

## 代（generation）与封口握手

状态：`OPEN -> PAUSING -> PAUSED ->（恢复）OPEN`，每次恢复代编号 +1。

- 接收端 `pause_request()` 发 `PAUSE`，带本轮 `nonce` 与封口**提议上界**。
- 发送端进入 `PAUSING`，把封口上界以内的旧代数据发完，并回 `SEAL` 确认
  一条精确封口线；握手期间新 `offer` 的旧代数据可在提议上界内延伸封口。
- 接收端把封口线内数据**全部连续收到且应用消费到封口线**后进入 `PAUSED`。
- `resume(window)` 发 `RESUME`，新代从封口线继续编号（偏移不回零）。
- 乱序到达的旧封口线、重复 SEAL 都按“只增不减、不越上界”幂等收敛。

## 累计额度与“先消化积压”

- 代内 `GRANT.granted` 单调不减；发送端始终满足 `sent <= granted`。
- `RESUME` 可把新代额度基线重置为 `consumed + window`，**允许小于发送端
  尚未消费的历史积压上界**。此时发送端置 `drain_first=True`：在
  `sent - acked` 的积压清空之前不允许新增发送，只等 ACK 消化积压；积压
  清空后若额度仍不足，再由追加 GRANT 放行新数据。

## 重放与重启

- 所有 `on_*` 处理对重复帧幂等：重复 DATA 按 SHA-256 摘要校验负载后丢弃，
  重复 ACK/GRANT 取 max 收敛，过期 nonce 的 PAUSE/SEAL/RESUME 安全忽略。
- `Network` 为每个方向维护去重持久日志与投递水位 `delivered_cursor`。
  崩溃保存时同时持久化两端快照与水位；重启后只重放水位之后真正在途的帧，
  水位之前的帧效果已体现在快照记账里。
- 支持双端同时重启或单侧重启；`replay_all` 可无视水位重放整条日志做幂等压测。

## 公开 API

```python
from longrpc import (
    # 帧
    DataFrame, AckFrame, GrantFrame, PauseFrame, SealFrame, ResumeFrame,
    frame_to_dict, frame_from_dict, FrameError,
    # 状态机
    SenderSession, ReceiverSession, State, ProtocolError,
    # 本地链路
    Network,
)

sender = SenderSession(frame_size=1024, initial_grant=0)
receiver = ReceiverSession(frame_size=1024, initial_window=4096)
net = Network(sender, receiver, ordered=True)

net.run_until_idle()          # 投递初始 GRANT
sender.offer(b"...")          # 应用提交待发字节
net.run_until_idle()          # 推动帧投递
receiver.read()               # 应用取走正文，自动回 ACK / 追加 GRANT
receiver.pause_request()      # 解码器请求暂停
receiver.resume(window=8)     # 恢复（window 可小于历史积压）

# 保存 / 重启 / 重放
snap_s, snap_r = sender.snapshot(), receiver.snapshot()
marks = net.watermarks()
net.restart(SenderSession.restore(snap_s),
            ReceiverSession.restore(snap_r), watermarks=marks)
```

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围（全部基于本地合成输入，离线运行）

30 个测试覆盖：

- 正常顺跑：正文完整、顺序正确，三边界与额度不变量逐拍成立。
- 分段读取：`acked/consumed` 同步推进，ready 暂存连续数据。
- 跨代编号：新代 DATA 从封口线偏移继续，不回零。
- 小窗口恢复与 `drain_first`：额度小于历史积压时先消化积压、不新增发送，
  含手工帧交错与完整 Network 链路两个角度。
- 暂停握手：封口线封住在途数据、握手期间纳入新数据、越界数据被拒、
  nonce 关联、未暂停即恢复报错、两端暂停次数一致且重放不重复。
- 重放接口：重复 DATA（含负载不一致检测）、重复 ACK/GRANT、乱序控制帧、
  旧代帧、未来代帧、整条日志双轮重放。
- 保存-重启等价：11 个检查点（含握手各中间态、在途、恢复在途）双端重启，
  以及单侧只重启发送端/接收端，最终正文、流量额度、应用可见暂停次数都与
  一次顺跑逐字段相同。
- 乱序链路：多随机种子下随机投递，含乱序 + 中途重启，仍收敛到顺跑结果。
- 帧编解码：六种帧 JSON/base64 往返、非法帧报错、不可变校验。

## 安全边界

本实现只做协议规定的**防御性状态判断**（边界回退、越界、代不匹配、封口
冲突、重复负载不一致等以 `ProtocolError` 拒绝），不包含任何利用、入侵、
攻击或绕过载荷，不接触真实账户、设备或外部系统。
