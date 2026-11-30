# 内部维护网隔离变更离线验收器

安全组对内部维护网的一组隔离变更做**离线验收**：给定虚拟区构成的有向连通关系、
允许访问对（必要连通）、必须隔离对，以及预先批准的变更单，判断：

1. 变更单的**所有合法并发完成顺序**；以及
2. 每个步骤的**单步失败回退路径**（回退可与已派发动作同拍完成，按事件偏序处理）

是否在每一个事件之后都仍然维持隔离约束与必要连通。发现违反时输出**最短的内部
变更异常序列**并标注受影响约束；全部满足时输出各场景的穷举结论与代表路径。

本实现仅使用 Python 3.11 标准库，**全程离线**：不联网、不读取凭据、不上传材料、
不安装第三方依赖。安全判断仅为题面规定的防御性可达性校验，不包含任何利用/攻击载荷。

## 目录结构

```
workspace/
├── isolation_acceptance/        # 验收器包
│   ├── __init__.py              # 公开 API 导出
│   ├── model.py                 # 领域模型、JSON 解析与静态校验
│   ├── reachability.py          # 有向图可达性与约束求值
│   ├── engine.py                # 事件偏序构建 + BFS 穷举引擎
│   ├── errors.py                # PlanError
│   └── cli.py                   # 命令行入口
├── tests/
│   ├── helpers.py               # 测试用计划构造工具
│   ├── fixtures/                # CLI 端到端 JSON 夹具
│   ├── test_satisfied.py        # 正常满足场景
│   ├── test_interleaving.py     # 同批并发交错的异常/门控场景
│   ├── test_failure_rollback.py # 单步失败、回退、同拍交错、失败中止
│   ├── test_boundary_validation.py # 边界条件与输入静态校验
│   └── test_cli_and_exhaustive.py  # CLI、状态上限、十条变更穷举
└── README.md
```

## 输入 JSON schema

```json
{
  "zones": ["A", "B", "C"],
  "edges": [["A", "B"], ["B", "C"]],
  "constraints": [
    {"id": "allow-a-c", "kind": "allow",  "src": "A", "dst": "C"},
    {"id": "iso-c-a",    "kind": "forbid", "src": "C", "dst": "A"}
  ],
  "change_order": {
    "batches": [
      {
        "id": "b1",
        "requires": [],
        "steps": [
          {
            "id": "s1",
            "action": "enable",
            "src": "C",
            "dst": "A",
            "requires": [],
            "rollback": []
          }
        ]
      }
    ]
  }
}
```

字段语义：

| 字段 | 含义 |
| --- | --- |
| `zones` | 虚拟区（有向图顶点），不可重复 |
| `edges` | 初始**激活**的有向边 `[src, dst]`；忽略方向后必须弱连通（题面给定连通关系） |
| `constraints[].kind` | `allow`：`src` 必须可达 `dst`（必要连通）；`forbid`：`src` 必须不可达 `dst`（必须隔离） |
| `batches[].steps[].action` | `enable` 启用一条边 / `disable` 停用一条边 |
| `batches[].requires` | 批次级前置回执：引用步骤全部成功完成后该批才可派发（对批内每个步骤生效） |
| `steps[].requires` | 步骤级前置回执 |
| `steps[].rollback` | 该步骤失败时需要回退的**已完成步骤** id 集合；回退动作是目标步骤的反向边操作 |

静态校验（不合法直接抛 `PlanError`，CLI 退出码 2）：未知虚拟区/回执/回退引用、
重复步骤 id、重复约束 id、同一边被多个步骤操作、前置依赖环、初始图非弱连通。

## 事件偏序与验收语义

一次执行被建模为 happens-before DAG 上的事件序列：

- `D:<batch>`：批次原子派发（同批步骤同拍派发；派发本身不改动边）；
- `OK:<step>`：步骤成功完成，应用其 `enable`/`disable` 边效果；
- `FAIL:<step>`：某个步骤单步失败，**不应用**其边效果；
- `RB:<r>:<f>`：失败步骤 `f` 触发、对已完成步骤 `r` 的反向回退动作。

偏序规则：

1. 批次派发先于该批所有 `OK`/`FAIL` 事件；
2. 步骤的有效前置（步骤级 `requires` ∪ 批次级 `requires`）全部 `OK` 后，其批次才可派发；
3. `FAIL(f)` 先于其全部回退事件；失败步骤所属批次及传递前置批次的派发先于 `FAIL(f)`；
4. **失败后不再派发新批次**；已派发（在途）步骤仍可完成，未派发步骤永不执行；
5. 回退事件要求目标步骤已 `OK`，因此可与失败当时仍在途的动作**同拍交错**，
   引擎枚举交错的全部线性化，并且**逐事件**校验约束——只看回退后终态会漏掉瞬时违规。

引擎对每个场景（1 个全成功 + 每个步骤各 1 个单步失败，共 `n+1` 个）做 BFS，
枚举偏序允许的全部合法线性化，每应用一个事件就校验全部约束。BFS 保证首次发现
的违反是**事件数最少**的异常序列；同层按事件 id 字典序展开，并列最短时输出确定。
单场景状态数超过 `state_cap`（默认 200000）时该场景标记 `inconclusive`，
绝不谎报 `satisfied`。十条以内变更默认即可完整穷举。

## 公开 API

```python
from isolation_acceptance import parse_plan, verify_plan, PlanError
from isolation_acceptance.engine import explain_sequence, verify_scenario, DEFAULT_STATE_CAP

plan = parse_plan(data_dict)          # 解析 + 静态校验，非法输入抛 PlanError
result = verify_plan(plan)            # 整体验收，返回 AcceptanceResult
result.status                         # "satisfied" | "anomaly" | "inconclusive"
result.exhausted                      # 全部场景是否未触顶、完整穷举
result.anomaly                        # 最短异常 ScenarioResult（无异常为 None）
result.anomaly.sequence               # 事件 id 元组，如 ("D:b1", "OK:s1")
result.anomaly.violations             # 受影响 Constraint 列表（含 cid/kind/src/dst）
result.scenarios                      # 每个场景的状态数、检查次数、代表路径
result.to_dict()                      # JSON 可序列化结果

explain_sequence(plan, sequence)      # 把事件序列重放为分阶段明细（边集合 + 每阶段违反）
verify_scenario(plan, failed_step="s2")  # 单独验收某个单步失败场景
```

数据类：`Plan`、`Batch`、`Step`、`Constraint`（均为不可变 dataclass）。

## 运行方法

测试（题面指定命令）：

```bash
python3 -m unittest discover -s tests -v
```

CLI：

```bash
python3 -I isolation_acceptance/cli.py tests/fixtures/safe_plan.json
python3 -I isolation_acceptance/cli.py tests/fixtures/anomaly_plan.json --phases
python3 -I isolation_acceptance/cli.py <plan.json> --state-cap 100000
```

退出码：`0` 全部满足；`1` 发现最短异常序列；`2` 输入计划不合法；`3` 触顶未穷举。
`--phases` 附加输出异常序列（或成功代表路径）的分阶段重放明细。也可用
`python3 -m isolation_acceptance.cli` 方式运行。

## 验证范围（实测证据）

共 28 个 unittest 用例，全部通过。覆盖：

- **正常场景**：多批次回执门控下的唯一顺序、同批并发的多线性化穷举、全部 `n+1` 场景满足；
- **交错异常**：同批步骤不同完成顺序下隔离被破坏、必要连通被断开，断言最短序列长度与事件 id；
- **失败与回退**：回退把边恢复到变更前状态（断言终态边集合等于初始边集合）、
  无回退时失败路径残留违规、回退与在途动作同拍交错时的瞬时违规仍被逐事件检出、
  失败后后续批次不派发而在途步骤仍完成；
- **边界**：初始状态零长度异常、空变更单、单区自可达、有向边方向语义；
- **静态校验**：未知区/回执/回退引用、重复步骤 id、同边多步操作、依赖环、非弱连通；
- **十条变更穷举**：10 步严格回执链，11 个场景全部穷举，断言成功路径 20 个事件、
  失败场景的中止边界；
- **状态上限**：极小 `state_cap` 下如实返回 `inconclusive`，不谎报满足；
- **CLI 端到端**：三类夹具的退出码 0/1/2、JSON 结构与 `--phases` 分阶段重放。

### 已知边界（如实记录）

- 穷举复杂度随同批并发步骤数阶乘增长；`state_cap` 触顶时结论为 `inconclusive` 而非反例，
  调用方需据 `exhausted` 字段判断证据完整性，测试中已覆盖该行为。
- 约束按“可达性”求值：`allow` 要求可达、`forbid` 要求不可达；题面未要求的
  “白名单外可达即违规”未纳入，避免超出规定的防御性判断范围。
- 输入假定为本地合成的可信 JSON；解析器只做结构与引用校验，不执行其中任何内容。
