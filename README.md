# prepmats — 私密乘法一次性预处理材料的分配与恢复

纯 Python 3.11 标准库实现（无第三方依赖、无网络访问），模拟隐私计算工作台中
乘法三元组等一次性预处理材料的**分配、锁定、撤销、耗用与掉电恢复**。

## 领域规则与实现映射

| 题目规则 | 实现位置 |
| --- | --- |
| 公开分支只执行选中一侧 | `graph.Graph.active_instances()` 对 `PublicBranch` 递归剪枝，未选中侧不进入活跃集合、不占材 |
| 私密选择两侧均要占材 | 同一遍历对 `PrivateSelect` 两侧都递归 |
| 同一乘法结果被下游多次引用只消费一次 | 遍历按实例编号去重，`Allocator` 以实例编号为唯一键绑定一份材料 |
| 内容相同但实例编号不同的乘法分配不同材料 | `Allocator.material_owner` 索引 + `ReplayError` 跨实例重用拦截（分配器与发送路径双重防御） |
| 任一方发出轮次消息后，材料在其余参与方也不能改派 | `Workbench.send()` 首个发送信号即把所有方的材料迁移到 `LOCKED`；回执先到同样触发锁定 |
| 只有全部确认尚未发出才能撤销预留 | `Workbench.revoke()` 检查两方发送日志、已确认回执与待处理回执，任一存在即抛 `RevocationError` |
| 掉电后可重发同一实例、同一材料的原消息 | `SendJournal.append_or_replay()` 对（实例, 材料, 载荷摘要）完全相同的重发幂等放行 |
| 跨实例重用必须拦住 | 分配期 `Allocator.bind` 拦截 + 发送期按材料编号反查已发日志拦截 + 重放期事件一致性校验 |
| 回执到达顺序可能不同 | `ReceiptBook` 乱序投递、重复幂等、提前回执进入 pending，预留建立后补处理 |
| 给出每方可用/占用/已耗材料与最早能继续的运算 | `Workbench.status()` 与 `Workbench.earliest()` |

## 材料生命周期（每方独立账本，协调器保证同步迁移）

```
AVAILABLE --reserve--> RESERVED --lock(任一发送/首份回执)--> LOCKED --consume(全回执)--> CONSUMED
RESERVED --revoke(无任何对外信号)--> AVAILABLE
```

## 目录结构

```
prepmats/
  exceptions.py   异常层级 (WorkbenchError 及 5 个具体错误)
  graph.py        Mul / PublicBranch / PrivateSelect / Join / Graph
  store.py        MaterialState / MaterialRange / BatchCommitment / PartyStore
  allocator.py    Allocator: 多方共同可用材料、确定性选号、双向绑定、重用拦截
  engine.py       Workbench 协调器、SendJournal、Receipt/ReceiptBook、
                  事件溯源日志、PartyAgent、PartyStatus、EarliestOp
tests/            50 个 unittest 用例 + _builders.py 合成数据
demo.py           端到端轨迹演示
run_tests.py      隔离模式 (-I) 测试入口
```

## 公开 API 速览

```python
from prepmats import (
    # 图
    Graph, Mul, PublicBranch, PrivateSelect, Join,
    # 存储
    PartyStore, MaterialRange, BatchCommitment, MaterialState,
    # 协调
    Workbench, PartyAgent, Receipt, SendJournal, ReceiptBook,
    Allocator, PartyStatus, EarliestOp,
    # 错误
    WorkbenchError, GraphError, UnknownInstanceError,
    CommitmentMismatchError, ReplayError, RevocationError,
)
```

典型流程：

```python
graph = Graph(roots=[...])
stores = [PartyStore(p, [MaterialRange(1, 20, "B1")],
                     [BatchCommitment("B1", 1, 20, "commit")])
          for p in ("P1", "P2")]
bench = Workbench(graph, stores)

bench.reserve_plan()                          # 为所有活跃乘法预留材料
bench.send("P1", "m1", b"payload")            # 首条发送 -> 全局 LOCKED
bench.deliver_receipt(Receipt(...))           # 回执乱序可达；到齐 -> CONSUMED
bench.revoke("m2")                            # 仅在无任何对外信号时成功

durable = bench.to_durable()                  # 事件日志（掉电持久化的模拟）
restored = Workbench.from_durable(durable, graph, new_stores)
restored.send("P1", "m1", b"payload")         # 同实例同材料同载荷重放：幂等
```

`Workbench.earliest(party)` 返回 `EarliestOp(stage=...)`，阶段取值：

- `awaiting_material`：最早实例尚未分到材料；
- `ready_to_send`：材料已预留且未锁定，可发本方轮次消息；
- `awaiting_confirmations`：材料已锁定，等待各方回执；
- `done`：所有活跃乘法均已耗用。

## 运行方法

```bash
# 标准方式（题目指定）
python3 -m unittest discover -s tests -v

# 隔离模式（不读取环境中的 site-packages，路径由脚本自举）
python3 -I run_tests.py

# 端到端轨迹演示（两方交汇前后重启、台账与最早运算打印）
python3 -I demo.py
```

## 验证范围（50 个用例，均为本地合成数据）

| 测试文件 | 覆盖内容 |
| --- | --- |
| `test_basic_allocation.py` (10) | 确定性最小编号选号、两方同编号绑定、显式绑号、整图规划幂等、非共同材料排除、承诺缺失/越界/区间重叠/材料耗尽、台账分桶 |
| `test_graph_rules.py` (8) | 后序拓扑顺序、多引用去重、公开分支剪枝与换侧、私密选择双侧占材、同内容异实例异材料、重复实例编号/环检测 |
| `test_locking_revocation.py` (8) | 无信号可撤销并回收、单方发送即两方锁定、发送/回执/pending 回执三种阻断撤销、锁定后拒绝改派、撤销后材料可再分配 |
| `test_receipts.py` (7) | 全确认耗用、逆序/随机乱序最终一致（5 轮洗牌）、重复回执幂等、冲突回执拒绝、材料号不符拒绝、提前回执缓冲后补处理 |
| `test_replay_recovery.py` (9) | 原消息幂等重发、改载荷拒绝、跨实例重用多层拦截、事件日志完整重建（绑定/状态/发送日志）、重建后续跑、pending 回执重放、撤销重放、损坏日志检测 |
| `test_restart_trajectory.py` (3) | **两方在分支交汇前后分别重启**：P1 交汇前 crash/recover 重放、P2 交汇后从事件日志在全新 stores 重建、两次独立重建台账逐方一致并各自跑到全部耗用、重启后材料身份不变 |
| `test_earliest_op.py` (5) | 四个阶段的推进、跨耗用实例跳转、全部完成的 done 状态 |

## 安全边界

本模块只实现题面规定的**防御性一致性判断**（承诺核对、状态机合法性、
重放/重用拦截、撤销条件）。不包含任何密码学攻击、利用或规避代码；
承诺字段为不透明字符串，仅做登记值比对。所有数据均为本地合成，
无联网、无凭据读取、无第三方依赖。

## 已知建模说明

- 协调器 `Workbench` 集中保存多方共享视图；`PartyAgent` 提供每方视角并
  显式模拟易失内存的 crash/recover。真实部署中事件日志应在各参与方本地
  持久化，这里以 `to_durable()/from_durable()` 的内存对象等价模拟。
- 批次承诺仅建模为登记值比对，不实现哈希方案本身。
