# 差量执行算子（DeltaOperator）

按设备与站点累计整数读数，派生站点活跃设备数与站点告警，支持增、删、更正、
站点更名、设备迁站的差量执行。一批变更在同一个逻辑时刻原子可见。

## 语义模型

1. 整数读数先按设备累计，再按站点累计；
2. 设备累计值 ≥ `device_active_threshold` 即计入所属站点的活跃设备数；
3. 站点累计值 ≥ `site_alarm_threshold` 即触发站点告警；
4. 每个逻辑时刻只发出**真正改变**的告警与活跃数；批内先越过门槛再跌回，
   按整批净变化判定，不产生短暂报警；
5. 站点更名 / 设备迁站是**带原值的新旧记录**：撤回只作用于原站点，
   新增只作用于新站点，撤回绝不扣到新站；记录携带的原值会与当前状态核对，
   不符则整批拒绝；
6. 重复投递按**内容摘要**核对：同批号同内容为幂等重放（状态与逻辑时刻不变），
   同批号不同内容拒绝且状态不变；
7. 支持从任一已提交逻辑时刻取检查点并续跑，已提交批次的核对信息随检查点恢复。

## 公开 API

### 变更记录（`delta_operator.py`）

| 类型 | 字段 | 含义 |
| --- | --- | --- |
| `AddReading` | `device_id, site_id, value` | 新增整数读数 |
| `DeleteReading` | `device_id, site_id, value` | 撤回已提交读数（`value >= 0`） |
| `CorrectReading` | `device_id, site_id, old_value, new_value` | 更正读数，差额作用于设备与站点 |
| `RenameSite` | `old_site, new_site, value` | 站点更名，`value` 为原站点累计原值 |
| `MoveDevice` | `device_id, old_site, new_site, value` | 设备迁站，`value` 为设备累计原值 |

### 输出事件

- `SiteActiveCountChanged(site_id, old, new)`：站点活跃设备数变化；
- `SiteAlarmChanged(site_id, old, new)`：站点告警状态变化。

### `DeltaOperator(device_active_threshold, site_alarm_threshold)`

- `apply_batch(batch_id, changes) -> BatchResult`
  - `status == "applied"`：整批提交，`logical_time` 为新时刻，`events` 为净变化事件；
  - `status == "duplicate"`：同批号同内容，幂等重放，无事件；
  - `status == "rejected"`：校验失败或批号冲突，`reason` 给出原因，状态不变。
- 只读视图：`logical_time`、`device_total(d)`、`device_site(d)`、`site_total(s)`、
  `active_count(s)`、`site_alarm(s)`、`known_batch(batch_id)`。
- `checkpoint() -> Checkpoint`：当前已提交时刻的快照。
- `checkpoint_at(logical_time) -> Checkpoint`：任一已提交时刻的快照
  （算子实例保留全部已提交时刻快照；越界抛 `KeyError`）。
- `DeltaOperator.restore(checkpoint) -> DeltaOperator`：从检查点恢复续跑；
  同一检查点可重复使用，各恢复分支互不影响。
- `content_hash(changes)`：批次内容的确定性摘要（SHA-256），顺序属于内容的一部分。

### 校验规则（违反即整批拒绝，状态不变）

- 设备同一时间只属于一个站点，跨站写入须用 `MoveDevice`；
- 撤回 / 更正要求设备存在且位于记录站点，累计值不得变为负数；
- 更名要求原站点存在、新站点不存在（不允许合并站点）、原值与当前累计一致；
- 迁站要求设备当前位于原站点、设备原值与当前累计一致、新旧站点不同。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

无第三方依赖，Python 3.11.6 实测通过。

## 验证范围（tests/test_delta_operator.py，26 个用例，全部实测通过）

- **正常场景**：读数累计、设备/站点门槛跨越事件、事件不重复发送、
  告警解除、更正更新累计值、零值批次提交无事件；
- **批内净变化**：站点告警与设备活跃在批内先越过再跌回均无短暂报警，
  多次往返只按最终状态发一次事件；
- **更名与迁站**：总量与设备归属整体迁移、撤回未扣到新站（更名后 1000→1050、
  迁站后新站 500→620 均经断言核实）、原值不符/目标站已存在/设备不在原站等拒绝路径；
- **恰好一次与原子性**：同内容重投幂等（含不同对象实例）、同批号不同内容拒绝且
  状态与逻辑时刻不变、批内含非法记录时整批回滚、超量撤回与负更正拒绝、
  逻辑时刻仅在提交时推进；
- **检查点与续跑**：当前时刻与任一历史已提交时刻取点、恢复后续跑、
  恢复后重复投递核对仍生效、同一检查点多分支互不影响、
  恢复分支与原分支对同一批次产生完全一致的结果；
- **交错批次**：单批内多设备多站点混合变更（加读数 + 迁站 + 更名）事件确定有序、
  只含真实变化。

所有测试均使用本地合成数据，未接触任何真实账户、设备或外部系统。
