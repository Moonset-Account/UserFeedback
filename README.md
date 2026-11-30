# 按索引批作业控制器 (BatchController)

纯 Python 3.11 标准库实现，无第三方依赖。模拟批平台按索引启动容器的作业控制：
索引分组 + 组内成功门槛构成多条成功规则，任一满足即整项作业提前成功；
超过作业级失败上限或所有成功规则不可达时宣布失败。

## 运行方法

```bash
cd <工作区根目录>
python3 -m unittest discover -s tests -v
```

要求 Python 3.11（开发验证环境为 3.11.6）。

## 公开 API（`controller.py`）

### 数据类型

- `ExitRecord(index, generation, outcome, reason="", confirmed=True)`
  容器退出记录。`outcome ∈ {"success", "failure"}`；`generation` 为尝试世代；
  `confirmed` 表示该世代已被控制面确认为有效尝试。
- `SuccessRule(indices, threshold)`：一条成功规则（索引集合 + 组内成功门槛）。
- `JobStatus`：`RUNNING / SUCCEEDED / FAILED`。
- `SnapshotReport(status, cause, settled, pending, counted_failures)`：单次快照结算报告。
- 失败原因常量：`CAUSE_FAILURE_LIMIT`、`CAUSE_UNREACHABLE`。

### `BatchController(indices, groups, job_failure_limit, retry_limit=0, ignored_reasons=())`

- `indices`：作业全部索引。
- `groups`：成功规则列表，每项为 `SuccessRule` 或 `(索引集合, 门槛)`；任一满足即成功。
- `job_failure_limit`：作业级失败上限，计数失败数 **>** 上限时宣布失败。
- `retry_limit`：各索引重试上限；`int` 为统一上限，`dict[index, int]` 按索引指定
  （未列出索引默认 0）。索引的计数失败数 **>** 上限时终止该索引，不再补发。
- `ignored_reasons`：忽略原因集合；命中的失败记录不消耗重试、不计入作业失败上限。

主要方法/属性：

- `apply_snapshot(records) -> SnapshotReport`：结算一次观测快照（先结算已确认有效结果，
  再依次判定成功 / 失败上限 / 全部规则不可达）。
- `pending_dispatches() -> list[int]`：仍需补发的索引（终态下为空）。
- `terminated_reasons() -> dict[int, str]`：每个已终止索引的终止原因
  （成功取退出原因；重试耗尽取最高世代计数失败的原因；作业失败时其余索引记作业级原因）。
- `status` / `cause` / `counted_failures` / `index_failures(i)` /
  `effective_record(i)` / `is_succeeded(i)` / `is_terminated(i)` / `group_progress()`。

## 关键语义约定

- **世代冲突**：同一索引多条记录时，只有 `confirmed=True` 的记录参与结算，
  终态以最高已确认世代的记录为依据（应对替补容器与旧实例同时回报）。
  旧的已确认失败世代仍消耗重试配额并计入作业失败数。
- **未确认记录**：不结算；存在更新世代的未确认记录视为在飞尝试，该索引暂不重复补发。
- **去重与冲突**：记录按 `(index, generation)` 去重；完全重复直接忽略；
  同键冲突时已确认覆盖未确认，都已确认时保留先到者（确定性）。
- **终态锁存**：`SUCCEEDED` / `FAILED` 一旦达成即锁存，后续快照只入账不改判；
  同一快照内成功判定优先于失败判定。
- **回放收敛**：成功数、计数失败数、终止集合均随记录并入单调变化，
  因此乱序快照与重复事件回放后收敛到同一终态（测试以全排列验证）。

## 验证范围（tests/test_controller.py，23 个用例，全部实测通过）

- 正常流程：初始全量待派发、门槛达成即成功、成功后停止派发且终态锁存、
  快照报告只含新结算的有效记录。
- 失败策略：失败上限恰好等于/超过的边界、所有成功规则不可达宣布失败、
  重试耗尽终止索引并记录原因、忽略原因不计数且重新补发、同快照内成功优先于失败。
- 世代与确认：替补与旧实例同时回报取最高已确认世代、后确认成功覆盖先确认失败、
  未确认不结算不补发、未确认被同世代确认覆盖、冲突的已确认重复保留先到者。
- 回放确定性：重复事件幂等、3 快照全排列回放收敛、逐事件全排列回放收敛。
- 题面指定核对场景：成功组互相重叠（共享索引使任一组可达/满足）、
  一个索引耗尽重试被终止但整体仍成功。
- 参数校验：未知索引、空索引/空规则、非法门槛、负上限、非法记录字段均抛 `ValueError`。

未覆盖说明：未实现真实容器运行时与控制面交互（题面只要求控制器判定逻辑）；
终态锁存后到达的冲突证据不会翻案，如需"可撤销失败"语义需另行扩展。
