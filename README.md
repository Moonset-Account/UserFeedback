# 归档密钥见证独立性校验库

归档密钥启用要求不同岗位的人员共同见证。本库在给定**已验签见证票**、
**岗位门槛**与**签发时点生效的人员/设备/恢复管理员关系**的前提下，
完成三件事：

1. 解析每张票在其签发时刻的设备与恢复控制域（支持分层控制与临时接管）；
2. 在独立性约束下查找代价最低、满足全部岗位门槛的见证集合；
3. 在接管边界上核验旧票据的历史含义与关系漂移。

仅使用 Python 3.11 标准库，无第三方依赖。

## 独立性规则

对最终选中的整个见证集合（跨所有岗位）强制：

- **人员唯一**：同一人可持有多张票，但一次见证至多选用其中一张；
- **设备不共用**：任意两张选中票不能解析到同一台设备；
- **控制域不相交**：任意两张选中票在各自**签发时点**解析出的控制域闭包
  不能有公共节点。

控制域 = 从票据对应的恢复管理员出发，沿"当时生效的分层控制边 +
当时生效的临时接管边"向上做可达闭包（含起点）。因此：

- 分层归属（`RA2 -> RA1`）使两张挂在不同管理员下的票仍可能冲突；
- 临时接管在生效区间内插入一条接管边，接管期间签发的票会把接管方
  并入控制域；接管结束后新签发的票不再包含接管方；
- **旧票的含义在签发时固定**，后续接管变化不追溯修改历史结论。

## 时间模型

全部关系按半开区间 `[start, end)` 生效，`start=None` / `end=None`
表示无界。时刻 `at` 命中当且仅当 `start <= at < end`。同一绑定在重叠
时间段内指向不同目标会在录入时抛出 `OverlappingBindingError`。

## 公开 API

```python
from witness_independence import (
    # 模型
    WitnessTicket,        # ticket_id, person, role, cost, issued_at
    PlannedTicket,        # 选中票 + 解析出的 device / control_domain
    WitnessPlan,          # feasible, selected, total_cost,
                          # satisfied_roles, role_blockages, blocking_domains
    RoleBlockage, Blocker, EvidenceEvaluation,
    # 关系历史
    RelationshipHistory, Interval,
    # 求解与核验
    WitnessSolver, evaluate_evidence, pairwise_independence_report,
    # 异常
    WitnessIndependenceError, DuplicateTicketError,
    OverlappingBindingError, ControlCycleError,
    UnresolvedTicketError, InvalidRequirementError,
)
```

### 关系录入（`RelationshipHistory`）

| 方法 | 含义 |
| --- | --- |
| `add_person_device(person, device, start=None, end=None)` | 人员-设备绑定 |
| `add_device_admin(device, admin, start=None, end=None)` | 设备-恢复管理员绑定 |
| `add_control_edge(child, parent, start=None, end=None)` | 分层控制边（child 向上归并到 parent） |
| `add_takeover(takeover_admin, target_admin, start, end)` | 临时接管，区间内新增 `target_admin -> takeover_admin` 边，必须有明确边界 |
| `resolve_ticket(ticket, at=None)` | 解析为 `(设备, 管理员, 控制域闭包)`，默认用签发时刻 |
| `control_domain(admin, at)` / `device_of(person, at)` / `admin_of(device, at)` | 单点查询 |

### 求解（`WitnessSolver(history).solve(tickets, requirements)`）

- `requirements` 为 `{岗位: 席位门槛}`，门槛必须是非负整数；
- 优化优先级：① 最大化可满足岗位数 → ② 最小化总代价 →
  ③ 选中票号排序元组的字典序（票号小者优先，即"按票号解决同价"）；
- 全部岗位可满足时 `WitnessPlan.feasible=True`；
- 不可行时 `feasible=False`，给出：
  - `satisfied_roles`：最大可满足岗位组合（岗位门槛不可部分满足，
    要么整个岗位达标，要么不计入组合）；
  - `role_blockages`：每个未满足岗位的每个缺额席位的候选票与逐条
    阻断原因（控制域相交节点、共用设备、人员限额）；
  - `blocking_domains`：所有阻断项涉及的控制域节点并集（已排序去重）。

求解采用按岗位分组的分支限界 DFS（可采纳代价下界剪枝），岗位组合
按规模递减枚举以定位最大可行组合。

### 接管边界核验（`evaluate_evidence`）

`evaluate_evidence(history, ticket, as_of, reference_tickets=())` 返回
`EvidenceEvaluation`：

- `independent`：按各票**签发时点**解析，目标票与参照票是否仍相互独立；
- `stale`：当前时刻（`as_of`）的设备/控制域视图与签发视图是否不同；
- `issuance_*` / `current_*`：两个时点的解析结果；
- `notes`：逐条说明（接管导致的域节点增减、设备改绑、具体冲突对象）。

另有 `pairwise_independence_report(history, tickets)` 输出按签发时点
解析的冲突票号对与说明。

## 运行方法

```bash
# 单元测试
python3 -m unittest discover -s tests -v

# 暴力对拍（验证求解最优性与决胜规则，随机种子固定可复现）
python3 scripts/brute_force_crosscheck.py    # 400 组静态随机实例
python3 scripts/temporal_crosscheck.py       # 300 组含接管的时序实例

# 端到端冒烟演示
python3 scripts/smoke_demo.py
```

## 目录结构

```
witness_independence/
  intervals.py     # 半开时间区间
  errors.py        # 异常类型
  models.py        # 见证票与结果数据类
  history.py       # 时序关系图、控制域闭包、票据解析
  solver.py        # 分支限界求解与阻断分析
  verification.py  # 接管边界核验与两两独立性报告
tests/
  test_solver.py       # 求解器：门槛/冲突/决胜/最大组合/阻断域/入参校验
  test_temporal.py     # 区间边界、分层闭包、接管、交错生效、环检测
  test_verification.py # 旧证据含义固定、漂移检测、两两报告
scripts/               # 对拍与冒烟脚本（非库代码）
```

## 验证范围

全部结论均由本地合成数据的实际执行与断言支撑（35 个 unittest 用例 +
700 组暴力枚举对拍）：

- 正常场景：最小代价方案、多席位门槛、同价票号决胜（单票与多票元组）；
- 边界：半开区间左右端点、无界区间、接管起止时刻、空门槛、零候选、
  负代价/负门槛/重复票号等非法入参；
- 交错：同一人多票取一、设备时段切换、接管窗口前后及窗口内签发的票
  混合时冲突结论随签发时点变化、接管结束后旧票保持历史结论并标记漂移；
- 不可行：最大岗位组合、缺额席位阻断原因、阻断控制域并集、共用设备标注；
- 异常路径：重叠绑定拒绝、控制环（含未来才生效的环）检测、缺绑定抛错。

暴力对拍在小规模实例上逐一枚举可行票组，比对求解器的票集合、总代价、
满足岗位与可行性，结果全部一致。库不包含任何攻击/利用代码，仅实现
题面规定的防御性独立性判断。
