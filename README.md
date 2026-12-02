# 协同目录移动的离线复制合并模块

多个副本可离线移动目录节点，合并后父子关系必须始终构成一棵树。本模块接收
操作消息集合，按依赖与排序键推导唯一重放顺序，处理重复传输、缺前驱暂存、
撤回与成环跳过，并保证不同副本以不同顺序收受同一组消息后结果完全相同。

## 目录结构

```
replicated_tree/
  __init__.py        # 公开 API 导出
  engine.py          # 消息类型、副本引擎、树判定与一次性合并接口
tests/
  test_replicated_tree.py  # 28 个本地合成数据测试
demo_smoke.py       # 手动冒烟演示（撤回复活场景）
```

无第三方依赖，仅使用 Python 3.11 标准库。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
python3 demo_smoke.py
```

> 说明：`python3 -I`（隔离模式）不会把当前目录加入 `sys.path`，直接跑
> discover 会出现 `No module named 'replicated_tree'`，这是导入路径问题而非
> 代码问题；在普通模式下全部测试通过。

## 公开 API

### 消息类型（frozen dataclass）

- `Move(op_id, node, new_parent, sort_key, deps=())`
  - `op_id`：稳定操作编号，重复传输按它合并。
  - `node` / `new_parent`：被移动节点与新父节点，必须是初始树中的节点编号。
  - `sort_key`：固定排序键，支持可比较的任意类型（int、str 等）。
  - `deps`：所依赖的操作编号可迭代对象，内部存为 `frozenset`。
- `Withdrawal(target_op)`：撤回消息，点名取消某次移动；目标尚未到达也生效。

### 副本引擎

- `Replica(initial_parents)`：以"节点 → 父节点（根为 `None`）"映射构造，
  构造时校验初始结构必须是一棵树，否则抛 `ValueError`。
- `replica.deliver(message)`：收受一条 `Move` 或 `Withdrawal`，重复消息幂等；
  未知节点抛 `ValueError`，错误消息类型抛 `TypeError`。
- `replica.deliver_batch(messages)`：按迭代顺序批量收受。
- `replica.snapshot() -> ReconcileResult`：基于当前消息集合整体推导，不修改
  副本内部状态；内部断言结果始终是一棵树。
- `replica.is_pending(op_id)` / `known_op_ids` / `withdrawn_op_ids`：状态查询。
- `reconcile(initial_parents, messages) -> ReconcileResult`：一次性便利接口。

### 结果类型

- `ReconcileResult.parents`：各节点当前父级字典（根为 `None`）。
- `ReconcileResult.outcomes`：`op_id -> Outcome(op_id, status, reason)`，
  每项移动的生效结论与人类可读原因。
- `ReconcileResult.replay_order`：实际进入重放的操作编号，按唯一顺序排列。
- `ReconcileResult.withdrawals`：已生效撤回的目标编号集合。
- `is_tree(parent_map)`：公开的树结构判定（单根、无环、父节点均存在）。

### 移动状态码（`replicated_tree.engine`）

| 状态码 | 含义 |
| --- | --- |
| `applied` | 已重放并生效 |
| `skipped_cycle` | 会造成环（新父是自身或现存子孙），跳过，树不变 |
| `pending` | 缺前驱暂存（含依赖链上的传递暂存） |
| `withdrawn` | 已被撤回，不参与重放 |
| `blocked_dep_cycle` | 依赖图自身成环（如自依赖），无法就绪 |

## 合并规则

1. **去重**：移动按操作编号合并，同编号只保留先到的一份；撤回按目标编号
   幂等记录。撤回先于移动到达时，移动一旦到达即标记为撤回。
2. **就绪与暂存**：依赖编号对应已知移动、或已被撤回才算满足；依赖一个暂存
   移动同样暂存（传递闭包）。暂存移动不重放、不改树。
3. **唯一重放顺序**：在就绪移动的依赖图上做 Kahn 拓扑排序，就绪堆按
   `(sort_key, op_id)` 弹出——先依赖、再排序键，操作编号字典序兜底，
   保证顺序唯一且与收受顺序无关。
4. **成环跳过**：新父为节点自身或其现存子孙时跳过该移动，后续依赖它的移动
   照常重放（跳过不等于消失）。
5. **撤回复活**：撤回只改变参与重放的操作集合；每次 `snapshot()` 从初始树
   整体重放，因此后到撤回可以让先前因环被跳过的移动变为有效。
6. **收敛性**：快照是"初始树 + 消息集合"的纯函数，三个副本以任意顺序收受
   同一组消息（含重复消息、撤回先到/后到），父级、状态、原因、重放顺序均
   一致。

## 验证范围（28 个测试，均已实际执行通过）

- 初始树校验：合法树、森林、环、未知父、空树（5 项）。
- 重放顺序：基本生效；依赖优先于排序键；排序键次序与同键时操作编号兜底；
  字符串排序键（4 项）。
- 暂存：缺前驱暂存与前驱到达后释放；传递性暂存；依赖被撤回的操作不阻塞（3 项）。
- 撤回：撤回先于移动到达；**后到撤回使先前因环跳过的移动复活（题面核心交错）**；
  撤回在移动之间穿插到达；重复撤回幂等（4 项）。
- 成环跳过：自挂、祖先挂到子孙下、被跳过移动不阻塞其依赖者（3 项）。
- 去重与校验：重复移动合并、未知节点、错误消息类型、非法字段（4 项）。
- 依赖环：循环依赖与自依赖标记为 `blocked_dep_cycle`（2 项）。
- 三副本收敛：固定随机种子生成不同收受顺序，逐步断言每个中间快照都是树，
  最终父级/状态/原因/重放顺序/撤回集合完全一致；并与一次性 `reconcile`
  结果比对（2 项）。
- 不变量模糊测试：8 条含环、撤回、缺前驱的消息打乱收受，每一步快照均为
  合法树（1 项）。

实测证据：`Ran 28 tests ... OK`；`demo_smoke.py` 实际输出展示 `m2` 由
`skipped_cycle` 在撤回 `m1` 后变为 `applied`，父级从 `a→b` 翻转为 `b→a`。
