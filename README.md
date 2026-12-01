# 乐观执行内核（Optimistic Execution Kernel）

一个 Time Warp 风格的小型离散事件乐观执行内核。各分区按本地最早事件
乐观推进；较早的远端事件迟到时回滚到检查点状态，对受影响历史派生的
消息发出反消息（撤销消息），重演后再提交不可再回滚的外部输出。

仅使用 Python 3.11 标准库，无第三方依赖；全部数据为本地合成数据，
不访问网络、不读取任何凭据。

## 目录结构

```
optimistic/
  __init__.py      # 公开 API 汇总
  kernel.py        # 内核：消息、轨迹、回滚、反消息配对、GVT、提交、化石回收
  scenarios.py     # 合成链式规则、串行参考执行、三条短轨迹与比对辅助
tests/
  test_cascade_rollback.py      # 三级连锁回滚
  test_anti_first.py            # 撤销先到、配对湮灭、重复消息防御
  test_same_tick.py             # 同拍事件按 (time, mid) 排序与回滚
  test_synchronization.py       # GVT 计算、严格小于提交边界、幂等提交
  test_serial_equivalence.py    # 与串行执行逐条比对
```

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

当前实测：32 个测试全部通过（Python 3.11.6，macOS）。

## 公开 API

### 消息与规则（`optimistic.kernel`）

| 名称 | 说明 |
| --- | --- |
| `Message(mid, time, src, dst, content, instance, is_anti, kind)` | 不可变消息。排序键 `(time, mid)`；`instance` 为分区内单调的派生实例号；`anti()` 返回同身份反消息 |
| `Derived(mid, time, dst, content)` | 规则派生消息模板，内核补 `src` 并分配实例号 |
| `OutputTemplate(oid, time, content)` | 外部输出模板，实例号由内核按处理尝试分配 |
| `Effect(state, derived, outputs)` | 纯函数规则的返回值 |
| `EventRule` | 协议类型：`(state, message) -> Effect`，规则不得修改入参 |
| `KernelError` | 内核不变量被违反时抛出 |

### 传输轨迹步骤

| 名称 | 说明 |
| --- | --- |
| `Send(message)` | 外部注入一条正消息，进入在途表 |
| `Deliver(mid, instance, is_anti=False)` | 把指定在途消息投递给其目的分区 |
| `Synchronize(partition_reports=None)` | 同步截面：计算 GVT、提交输出、化石回收 |

回滚产生的反消息先进入在途表，由后续 `Deliver` 步骤决定收发交错，
因此“撤销先到”和“连锁回滚”都能用确定性短轨迹构造。

### 内核与观测

- `OptimisticKernel(partitions, rule).run(trace)` / `.step(step)`
- 只读观测：`states()`、`state(pid)`、`in_transit()`、`pending_anti(pid)`、
  `committed()`、`committed_events()`、`rollback_count()`、`events(name)`、
  `journal`（结构化审计日志）、`synchronize() -> gvt`

### 场景与参考执行（`optimistic.scenarios`）

- `chain_rule(n)` / `initial_states(n)`：n 分区链式纯函数规则，
  状态为 `{"acc", "log"}`，每跳累加并派生 `+1` 时刻的下游消息
- `serial_execute(initial, rule, seeds)`：按 `(time, mid)` 全序串行执行，
  返回最终状态、逐条外部输出与处理顺序
- `committed_projection(kernel)`：乐观内核的（最终状态, 已提交输出）投影
- `assert_matches_serial(testcase, kernel, ...)`：状态与输出逐条比对
- `cascade_scenario()` / `anti_first_scenario()` / `same_tick_scenario()`：
  三条短轨迹构造器，返回 `(initial, rule, seeds, trace)`

## 关键语义

1. **乐观处理**：分区队列按 `(time, mid)` 堆排序，队首严格早于最后
   已处理事件即先回滚再重演；同拍事件按稳定身份排序。
2. **回滚**：恢复受影响段之前的深拷贝检查点状态；撤销该段全部暂定
   外部输出；对每条派生消息在在途表放置同 `(mid, instance)` 反消息；
   被撤销的正消息重入队重演（反消息指向的原消息直接湮灭、不重演）。
3. **反消息配对**：反消息先到时按 `(mid, instance)` 缓存在目的分区，
   原消息后到立即配对湮灭、永不执行；原消息已处理则触发回滚。
4. **实例区分**：派生消息实例号分区内单调不回收；外部输出实例号取
   分区处理尝试号，重演后内容不同的派生事件与旧实例可区分，审计日志
   保留全部过程（`process` / `rollback` / `annihilate` / `anti_buffered`
   / `sync` / `fossil_collect`）。
5. **GVT 与提交**：同步截面 GVT 取 min（各分区上报进度或 LVT、各分区
   队首时刻、全部在途正反消息时刻）。只有效果时刻**严格早于** GVT 的
   外部输出提交，`(oid, instance)` 全局仅提交一次，重复截面幂等。
   回滚若触碰已提交输出会抛 `KernelError`（GVT 协议保证正常轨迹不发生）。
6. **化石回收**：事件与输出时刻均早于 GVT 的历史被回收，同时保留
   检查点边界，后续回滚仍可恢复状态。

## 验证范围

测试均基于本地合成数据，覆盖题面要求的正常、边界与交错情形：

- **三级连锁回滚**（4 分区链路）：straggler 链引发 4 次本地回滚，
  反消息沿 p1→p2→p3 连锁 3 级；断言回滚次数、湮灭配对、状态恢复、
  重演内容改变而身份稳定、输出只提交一次。
- **撤销先到**：反消息先缓存、原消息后到湮灭且永不执行；重演新实例
  不被缓存反消息误配；对照组覆盖反消息晚于已处理原消息的回滚路径，
  以及重复正消息等防御性报错。
- **同拍事件**：同逻辑时刻身份靠后者先处理，身份靠前事件后到触发
  同拍回滚，最终状态顺序严格等于 `(time, mid)` 全序。
- **同步截面边界**：等值边界不提交（严格小于）、在途正反消息压低
  GVT、分区队首压低 GVT、调用方上报推进 GVT、缺上报报错、
  多次截面幂等、化石回收后仍可继续处理与回滚。
- **串行逐条比对**：三条短轨迹外加无回滚正常链，全部与
  `serial_execute` 的最终状态和外部输出逐条相等；并断言串行执行
  对种子传入顺序不敏感。

## 安全说明

本项目只实现题面规定的防御性判断（不变量校验、反消息配对、
GVT 提交安全），不包含任何利用、入侵、攻击或规避载荷，
也没有任何网络或凭据相关代码。
