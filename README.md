# 证物嵌套袋保全状态模块

纯 Python 3.11 标准库实现，无第三方依赖。维护一件证物“外袋 → 内袋 →
可独立抽取见证片”的嵌套谱系上的开封许可、在场人签认、封条更换回执与
见证片出入登记，并对每次操作给出操作前后各层的可打开状态与已用次数。

## 保全规则（模块强制保证的不变量）

1. **许可按层独立计次**。每份许可绑定“授权对象 × 袋层 × 次数”。
   开外袋只消耗外袋那一层的许可，不会顺带消耗内袋的开封许可；
   不同授权对象在同一层的许可也互不影响。
2. **封条与许可相互独立**。封条更换回执只改变对应袋层的封条状态，
   不增加、不重置、不撤销任何许可；换封条本身不消耗开封许可。
3. **祖先门控**。打开一个袋层前，其全部祖先袋层必须处于拆开状态；
   取出见证片前，它经过的整条袋层路径都必须已拆开。
4. **见证片出入登记路径**。临时取出登记它实际经过的袋层（根袋→父袋）；
   归袋时由内向外逐层重新加封，每层一张独立回执，每张回执只作用于
   对应一层。
5. **撤销不可复活**。许可撤销后保持撤销状态；之后到达的迟到重复回执
   按回执编号幂等忽略，绝不恢复许可。错配旧封条的迟到回执直接拒绝。
6. **封条不可复用**。新封条编号不得与任何袋层的既往封条编号重复。
7. **每次操作留痕**。所有变更操作记录审计日志，含操作前后完整快照；
   被规则拒绝的操作不产生状态变更、不入日志。

## 公开 API

入口：`from custody_state import CustodyLedger`（数据模型与异常同包导出）。

### 构造

| 签名 | 说明 |
| --- | --- |
| `CustodyLedger(lineage, registered_persons=None)` | `lineage` 为 `[{"node_id", "parent_id", "kind"}]`，`kind` 取 `bag`（默认）或 `witness_slide`；须恰好一个根、无断链、无环 |
| `CustodyLedger.from_spec(spec)` | 字典规格构造，`spec` 含 `lineage`、可选 `persons` 与 `grants` |
| `register_person(subject)` | 补登记授权/签认人员 |

### 授权

| 方法 | 说明 |
| --- | --- |
| `grant(grant_id, subject, node_id, limit) -> dict` | 登记某对象对某袋层的 `limit` 次开封许可 |
| `revoke_grant(grant_id) -> dict` | 撤销许可，重复撤销幂等（`already_revoked` 标识） |

### 操作

| 方法 | 说明 |
| --- | --- |
| `open_layer(node_id, subject, signoffs, grant_id=None)` | 拆开袋层当前封条并消耗一次许可；`signoffs` 为非空、不重复的已登记在场人列表；`grant_id` 省略时自动取该对象该层最早的有效许可 |
| `replace_seal(node_id, receipt_id, new_seal, old_seal=None, signoffs=None)` | 登记封条更换回执；重复 `receipt_id` 幂等返回 `duplicate=True`；`old_seal` 给出时须与实际破坏的封条一致 |
| `remove_witness_slide(slide_id, subject, signoffs)` | 临时取出见证片，返回 `traversed_layers`（外→内） |
| `return_witness_slide(slide_id, subject, signoffs, new_seals, receipt_ids)` | 归袋并逐层加封；两个字典以袋层编号为键，须完整覆盖途经路径 |

### 查询

| 方法 | 说明 |
| --- | --- |
| `snapshot() -> dict` | 各袋层物理状态（`sealed`/`current_seal`/`last_broken_seal`/`used_seal_ids`/`usage_by_subject`）、全部许可的 `used/remaining/status`、回执清单，以及每个授权对象对每个袋层的 `openable` 判断与阻断 `reasons` |
| `explain_grant(grant_id) -> dict` | 基于审计日志逐条核对的许可解释：`sufficient/exhausted/revoked`、已用/剩余次数、每次消耗对应的日志序号与被破坏封条、结论文案 |
| `history() -> list[dict]` | 完整审计记录，每条含 `before`/`after` 快照 |

异常：`InvalidLineageError`（谱系非法）、`OperationError`（操作被规则
拒绝），均继承 `CustodyError`。

## 运行方法

```bash
# 单元测试（38 个）
python3 -m unittest discover -s tests -v

# 端到端合成数据演示
python3 -I demo/demo_custody.py
```

## 验证范围

`tests/` 下 5 个测试模块、38 个用例，全部基于本地合成数据：

- `test_lineage.py`（11）：三层谱系初始状态、空谱系/重名/断父/多根/
  成环/见证片为根或挂子节点/未知类型等谱系边界，以及授权入参校验、
  `from_spec` 构造。
- `test_opening.py`（8）：**开外袋不消耗内袋许可**、祖先加封时内袋
  不可开、许可用尽阻断后续开封、签认缺失/未登记/重复、对已拆开袋层
  重复开封、指定与自动选择许可、许可对象/层不匹配、日志前后快照。
- `test_seals.py`（8）：**换封条只影响对应一层且不动许可次数**、
  错配旧封条的迟到回执被拒、重复回执编号幂等、**撤销后迟到重复回执
  不能复活许可**、撤销幂等、同层/跨层封条复用被拒、加封状态拒绝换条、
  完整开封-换条周期内许可与封条互不干扰。
- `test_slides.py`（7）：取出登记途经袋层且不额外耗许可、路径加封时
  阻断取出、重复取出、归袋由内向外逐层加封且回执分层绑定、归袋缺层/
  多层报错且无副作用、未取出即归袋被拒、签认要求。
- `test_explain.py`（4）：**两次部分拆封记录分别解释外袋许可用尽、
  内袋许可仍足额**（消耗记录可与封条/回执交叉核对）、未知许可报错、
  多授权对象独立计数、同对象多许可的按人用量聚合。

实测结果：`python3 -m unittest discover -s tests` → `Ran 38 tests ... OK`；
`python3 -I demo/demo_custody.py` 正常输出全过程，演示脚本内含审计快照
自检断言。所有验证均在本地完成，未联网、未安装依赖、未读取任何凭据。
