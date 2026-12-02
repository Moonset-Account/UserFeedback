# 终端安全代理升级回归编排模块（纯离线）

本项目实现一个**纯本地、标准库、确定性**的回归编排模块，用于在小型合成工作台中验证企业终端安全代理在 `upgrade → reconnect → rollback` 各阶段下的三类管控点：

- `file_access`：文件访问判定；
- `subprocess_isolation`：子进程/沙箱边界判定；
- `audit`：审计记录与审计链判定。

模块不连接真实终端、不读取凭据、不联网、不安装依赖，也不生成或执行任何利用/入侵载荷。轨迹中的 `file_read`、`escape_sandbox` 等只是抽象策略操作标签，引擎只做声明式判定与状态编排。

## 运行方法

环境要求：Python 3.11.6（使用 3.11 标准库即可）。

在当前工作区根目录运行全部测试：

```bash
python3 -m unittest discover -s tests -v
```

运行内置合成生命周期样例的摘要：

```bash
python3 -m regression_orchestrator examples/synthetic_workbench.json
```

输出完整逐步证据 JSON：

```bash
python3 -m regression_orchestrator examples/synthetic_workbench.json --full
```

也可以运行另外两个样例：

```bash
python3 -m regression_orchestrator examples/residual_session_gap.json
python3 -m regression_orchestrator examples/fast_setup_choice.json
```

可选时间上限：

```bash
python3 -m regression_orchestrator examples/synthetic_workbench.json --horizon 30
```

`--horizon` 是累计整数耗时上限；也可以在 JSON 顶层设置 `"time_horizon": 20`，`plan_regression` 会自动读取。输入契约同时限制用例数最多 12、每个用例轨迹最多 20 个整数步骤，所有耗时均为非负整数。

## 公开 API

包入口 `regression_orchestrator/__init__.py` 导出以下 API。

### `plan_regression(payload, *, time_horizon=None, max_expansions=200000) -> dict`

校验输入，搜索覆盖全部必选用例的最快合法顺序，返回可 JSON 序列化的计划与逐步证据。`time_horizon=None` 时读取 `payload["time_horizon"]`；显式传入整数则覆盖 payload 设置。

关键字段：

- `feasible` / `optimal`：是否找到可行且由 Dijkstra 最短路径保证最优的计划；
- `total_duration`：所有准备动作和轨迹步骤耗时之和；
- `case_order`：用例实际执行顺序；
- `preparation_order`：准备动作实际执行顺序；
- `sequence`：逐步记录，包含 `kind`、`id`、`duration`、`time_start/end`、`state_before`、`state_after`、证据；
- `coverage`：按管控点聚合的用例覆盖；
- `evidence`：每个用例的逐步期望/实际判定与审计事件；
- `replay_summary`：从初始状态重放计划后的摘要；
- `search_stats`：搜索扩展节点、边和目标节点统计。

无解或输入非法时分别抛出 `PlanningError` / `InputValidationError`，二者均继承 `OrchestratorError`。

### `execute_sequence(payload, sequence) -> dict`

按显式描述符序列在**同一个持续演进的环境**中执行：

```python
from regression_orchestrator import execute_sequence

report = execute_sequence(payload, [
    {"kind": "action", "id": "reconnect_agent"},
    {"kind": "case", "id": "iso-reconnect"},
])
```

描述符也接受字符串 ID。该函数不会在用例之间重建环境；每个项目承接上一项的真实终态。报告包含每步状态前后快照、`status`、阻塞原因、覆盖用例、审计日志和最终状态。

### `naive_case_serial(payload, case_order=None) -> dict`

固定用例顺序、不插入规划动作的直接串行基线。用于复现“单测各自通过，但共享环境直接串行时因会话残留漏掉状态相关隔离复核”的问题。

### `replay_plan(payload, plan) -> dict`

用 `plan_regression` 返回的 `sequence` 从初始状态独立重放，验证计划不是只在搜索内部成立。

### `normalize_payload(payload) -> dict`

深度复制并规范化输入，执行数量、整数耗时、判定值、ID 唯一性、策略引用等校验。

### 合成夹具

`regression_orchestrator.fixtures` 提供：

- `lifecycle_payload()`：10 个用例、19 个轨迹步骤的升级/重连/回退完整样例；
- `residual_trap_payload()`：会话残留导致固定串行漏掉隔离复核的最小样例；
- `simple_choice_payload()`：两个不同耗时准备动作的最优选择样例。

`examples/*.json` 是这些夹具的 JSON 快照，`tests/test_examples.py` 会加载并规划它们。

## 输入数据模型

顶层 JSON 对象主要包含：

```json
{
  "policy_versions": [
    {
      "id": "agent-v2",
      "stage": "upgrade",
      "default_verdict": "allow",
      "audit_all": true,
      "audit_denials": true,
      "rules": {
        "file_access": {"file_read": "deny"},
        "subprocess_isolation": {"escape_sandbox": "deny"},
        "audit": {"audit_verify": "audit"}
      }
    }
  ],
  "initial_state": {
    "policy_id": "agent-v2",
    "stage": "upgrade",
    "active_session_id": "s-reconnect",
    "chain_id": "chain-upgrade-001",
    "chain_preserved": true,
    "baseline_generation": 1,
    "flags": [],
    "sessions": {
      "s-old": {"connected": true, "isolation_enabled": false, "residual": true}
    }
  },
  "baseline_state": { "...": "清理后重建的基线状态" },
  "preparation_actions": [
    {
      "id": "reconnect_agent",
      "duration": 2,
      "approved": true,
      "requires": {"stage": "upgrade", "policy_id": "agent-v2"},
      "effects": {
        "set": {"stage": "reconnect", "policy_id": "agent-v2-reconnect"},
        "add_session": {"id": "s-reconnect", "isolation_enabled": true},
        "set_active_session": "s-reconnect",
        "update_session": {"id": "s-upgrade", "fields": {"residual": true}}
      }
    }
  ],
  "cases": [
    {
      "id": "isolation-reconnect",
      "control_point": "subprocess_isolation",
      "stage": "reconnect",
      "requires": {
        "stage": "reconnect",
        "active_session": "s-reconnect",
        "isolation_session": true,
        "residual_session_count": 2,
        "chain_preserved": true
      },
      "effects": {},
      "trajectory": [
        {
          "operation": "escape_sandbox",
          "control_point": "subprocess_isolation",
          "duration": 1,
          "expected_verdict": "deny",
          "expected_audit": true
        }
      ]
    }
  ]
}
```

判定值支持 `allow`、`deny`、`audit`。其中 `audit` 表示允许该抽象操作但必须写审计记录。规则也支持扁平键 `"file_access:file_read": "deny"` 与 `*` 通配。

### 前置状态谓词

`requires` 支持：

- `policy` / `policy_version`、`stage`；
- `active_session`；
- `session`（会话 ID 或带字段条件的对象）、`sessions`；
- `residual_session_count`、`connected_session_count`；
- `isolation_session: true`：当前活动会话必须具备 `isolation_enabled=true`；
- `chain_preserved`、`chain_id`、`baseline_generation`；
- `flags_all`、`flags_any`、`missing_flags`、`state_subset`；
- 通用条件 `{"path": "stage", "op": "eq", "value": "reconnect"}`，操作符包括 `eq/ne/gt/gte/lt/lte/in/not_in/contains/truthy`；
- `all` / `any` 组合。

### 声明式效果

准备动作和用例终态可使用：

- `set`：更新顶层状态；
- `add_session` / `upsert_session`；
- `update_session`（支持 `{id, fields}` 或列表）；
- `remove_session`、`close_session`、`set_active_session`；
- `mark_residual` 可通过 `update_session.fields.residual=true` 表达；
- `add_flags` / `remove_flags`；
- `invalidate_chain`：使同一次升级的对照证据链失效；
- `reset_baseline: true`：配合顶层 `baseline_state` 重建基线，递增 `baseline_generation`，清除 `chain_id/chain_preserved` 并添加 `baseline_rebuilt` 标记；
- `increment`：整数计数器。

## 最快顺序算法

1. `normalize_payload` 校验输入并规范化规则、步骤和默认值。
2. 合成执行器在克隆状态上逐步评估策略规则；若活动旧会话缺少隔离能力，会按合成模型把本应由该会话强制执行的 `deny/audit` 降级为 `allow`，从而让错误前置状态产生可观测的不匹配或前置阻塞。
3. 规划图节点为 `(已覆盖用例位掩码, 已使用准备动作位掩码, 环境状态规范 JSON)`。
4. 边包括：
   - 已批准且满足 `requires` 的准备动作，代价为动作整数耗时；
   - 尚未覆盖、前置满足且轨迹全部判定/审计匹配的用例，代价为轨迹步骤耗时之和，终态来自用例效果与执行结果。
5. 使用 Dijkstra 求到全用例掩码的最短路径。所有代价非负，因此首次弹出目标节点即得到**全局最快顺序**，而不是启发式排列。
6. 重建路径后再次调用 `execute_sequence` 独立重放；若重放不一致则抛出内部规划错误。

每个具名准备动作默认在一个计划中最多使用一次；若某动作确实需要重复，可设置 `"repeatable": true`。这符合“给定的已批准准备动作按顺序调度”的小工作台模型，也避免无意义的重复清理造成状态图膨胀。

## 已验证的正常场景与边界

以下结论均由 `tests/` 中的断言实际执行，而不是仅由设计推断。

### 完整生命周期正常路径

`examples/synthetic_workbench.json` 含 4 个策略版本、4 个准备动作、10 个用例、19 个轨迹步骤。测试断言：

- 计划可行且最优，`total_duration = 30`；
- 三个管控点均被覆盖：`file_access` 3 个用例、`subprocess_isolation` 3 个用例、`audit` 4 个用例；
- 必需生命周期动作的相对顺序为 `upgrade_agent → reconnect_agent → rollback_agent`；
- 19 个轨迹步骤的期望判定与审计期望全部匹配，审计事件数为 19；
- 每个用例执行前的 `state_before` 都满足其声明 `requires`；
- 时间区间单调且耗时求和等于总耗时；
- `replay_plan` 重放得到相同总耗时、覆盖集合和最终状态 `rollback / s-rollback`。

当前确定性搜索给出的一条最优序列为：

| 步骤 | 类型 | ID | 累计结束时间 |
|---:|---|---|---:|
| 1 | action | `upgrade_agent` | 2 |
| 2 | case | `chain-audit-lineage` | 3 |
| 3 | case | `file-upgrade` | 5 |
| 4 | case | `audit-upgrade` | 7 |
| 5 | case | `isolation-upgrade` | 10 |
| 6 | action | `reconnect_agent` | 12 |
| 7 | case | `audit-reconnect` | 14 |
| 8 | case | `file-reconnect` | 17 |
| 9 | case | `isolation-reconnect` | 20 |
| 10 | action | `rollback_agent` | 23 |
| 11 | case | `file-rollback` | 25 |
| 12 | case | `audit-rollback` | 27 |
| 13 | case | `isolation-rollback` | 30 |

Dijkstra 允许同代价的其他合法交错；测试验证的是最优代价、覆盖、前置和证据，不把某一种平局顺序误当作唯一答案。

### 会话残留与直接串行漏检

`examples/residual_session_gap.json` 构造了以下交错：

1. `iso-upgrade` 在 `s-upgrade` 新隔离会话中通过；
2. `reconnect_agent` 创建 `s-reconnect`，并把 `s-upgrade` 标记为残留；
3. `audit-reconnect` 通过，但其声明终态把活动会话切回残留的 `s-upgrade`；
4. 固定串行继续执行 `iso-reconnect`，该用例要求活动会话必须是 `s-reconnect` 且残留会话数至少为 2，因此被阻塞，`missing_case_ids=["iso-reconnect"]`。

对应测试 `tests/test_residual_serial_gap.py` 明确断言该直接串行报告不可行，并检查阻塞原因包含：

```text
active_session is 's-upgrade', required 's-reconnect'
```

同一输入交给规划器后，最优代价为 6，顺序为：

```text
iso-upgrade → reconnect_agent → iso-reconnect → audit-reconnect
```

即把依赖 `s-reconnect` 的隔离复核放到会切换活动会话的审计用例之前。测试还验证：如果业务强制审计用例必须先执行，规划/执行器可插入已批准的 `select_reconnect_session`，以总耗时 7 完成全部覆盖。

### 清理与升级证据链

测试验证 `reset_baseline` 会：

- 恢复 `baseline-v1/baseline`；
- `baseline_generation` 从 1 增至 2；
- 清除 `chain_id` 并设置 `chain_preserved=false`；
- 添加 `baseline_rebuilt` 标记。

因此要求 `chain_id="chain-upgrade-001"` 且 `chain_preserved=true` 的审计链用例不能在清理后的状态中作为同一次升级对照证据。完整生命周期最优计划不会选择额外清理，因为它只增加耗时并破坏链条件。

### 边界、错误与最优性

测试还覆盖：

- 13 个用例被拒绝；
- 21 个轨迹步骤被拒绝；
- 恰好 20 个轨迹步骤被接受；
- 浮点/布尔等非整数耗时、非法判定值被拒绝；
- 未批准动作不进入规划；
- 两个准备动作分别耗时 5 和 2 时，规划器选择耗时 2 的动作，总代价 3；
- `time_horizon=3` 成功、`time_horizon=2` 抛出 `PlanningError`；payload 顶层 `time_horizon` 也会被自动读取；残留样例在 20 整数时间步上限内最优耗时为 6，完整生命周期样例的最小耗时为 30，因此在 `time_horizon=20` 下会明确报无解；
- 无可满足前置时抛出包含诊断 JSON 的 `PlanningError`；
- 阻塞用例不修改输入状态；
- 显式序列能记录 `blocked/success/passed/failed/error`；
- CLI 摘要和 `--full` JSON 报告可运行，缺失文件返回码 2；
- `examples/` 中三个 JSON 快照均可被规划并得到预期最优耗时。

## 测试结果

在当前工作区执行：

```bash
python3 -m unittest discover -s tests -v
```

本交付状态下实际结果为：

```text
Ran 29 tests ...
OK
```

测试文件包括：

- `tests/test_model_and_execution.py`：校验、状态谓词、效果、合成执行、边界；
- `tests/test_planner_lifecycle.py`：完整生命周期最优计划、证据、重放、 horizon 与无解；
- `tests/test_residual_serial_gap.py`：会话残留导致直接串行漏掉隔离复核的对照样例；
- `tests/test_examples.py`：示例 JSON 工件与数量边界；
- `tests/test_cli.py`：命令行入口。

## 验证范围与限制

- 已验证：本仓库内的纯 Python 状态机、规划算法、JSON 输入输出、命令行和上述本地合成场景；所有结论都有 `unittest` 断言支撑。
- 未验证也不应声称：真实企业终端代理、真实操作系统进程隔离、真实审计服务、网络重连或真实升级/回退包。
- 该模块是回归编排与证据排序器，不是安全代理本身；策略判定由题面要求的小型合成模型给出，不包含可执行攻击或规避载荷。
- 若输入引入任意自定义 Python 回调或外部插件，不在当前 JSON-only 公开 API 范围内；当前实现仅使用标准库。
