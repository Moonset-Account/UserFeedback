# 去标识假名分配模块（deid）

为外部测试组生成**完全虚构**的人员标识假名。模块只依赖 Python 3.11 标准库，
不联网、不读取凭据、不安装第三方依赖。

## 1. 解决的问题

输入：

1. 最多 **12 名**虚构人员的关联表（同一人员可出现在多张表中）；
2. 允许使用的外发号段与保留位（固定数字位置）；
3. 两组带权校验规则（模 `modulus` 加权和，支持自定义校验字符表，如模 11 的 `X`）；
4. 历史已签出的假名（活动签出全局阻塞，已归还的不阻塞）；
5. 一组须在同一批次同时换号的关联人（组内同留同换，支持交叠传递合并）；
6. 内部样本标识集合（任何假名都不得与之重合）。

输出满足：

- 全批假名**互异**，且不与任何内部样本标识、他人活动签出号重合；
- 同一内部稳定编号在所有表中拿到**同一个**假名（映射以人员为键）；
- 每个假名满足号段前缀、保留位与两组校验位；人员可用号段为其出现各表
  允许号段的**交集**；
- **首要目标：最小化换号人数**（合法旧映射尽量保留，同批组整体保留/换号）；
- **次要目标：换号人数相同时，按内部稳定编号字典序选择最小的假名序列**；
- 候选不足时抛出 `InsufficientCandidatesError`，给出一组相互挤占的人员
  （Hall 定理违例子集）及其可用外发号，**不产生半批映射**。

## 2. 目录结构

```
deid/
  __init__.py   公开 API 与合成规划工厂 build_synthetic_plan()
  models.py     不可变数据模型与 NumberPlan 静态校验
  numbers.py    校验位计算、结构校验、候选惰性枚举
  solver.py     并查集、Hall 违例、Kuhn 匹配、字典序最小完美匹配、主入口
tests/
  _synth.py              测试共享工厂（不被 unittest 收集）
  test_checksum.py       校验规则/字符表/拓扑依赖/结构校验
  test_assignment.py     分配、跨表一致、路由、阻塞、暴力穷举交叉验证
  test_retention.py      旧映射保留与最小换号目标
  test_cochange.py       同批换号组并查集语义
  test_failure.py        Hall 违例报告与无半批映射保证
  test_boundary.py       12 人上限、空输入、枚举上限、输入校验
```

## 3. 公开 API

```python
from deid import (
    # 模型
    Segment, ReservedDigit, ChecksumRule, NumberPlan,
    TableRecord, Checkout, AssignmentRequest,
    # 入口与结果
    assign_pseudonyms, AssignmentResult,
    # 异常
    InsufficientCandidatesError, CandidateSpaceOverflow,
    # 工具
    is_structurally_valid, build_candidate_pool, build_synthetic_plan,
)
```

### 3.1 号码结构

- `Segment(code, prefix, length)`：号段前缀与总长度；同规划内前缀不得嵌套。
- `ReservedDigit(position, digit)`：0 基位置上的固定数字。
- `ChecksumRule(name, check_position, weights, positions, modulus,
  alphabet="0123456789")`：

  ```
  check = alphabet[ sum(weights[i] * alphabet.index(chars[positions[i]]))
                    % modulus ]
  ```

  规则可引用其他规则的校验位，构造时按拓扑序计算；循环依赖直接报错。
- `NumberPlan(length, segments, reserved=(), checksum_rules=())` 在构造期
  完成全部静态一致性校验（长度、前缀嵌套、保留位/校验位冲突、位置越界等）。

### 3.2 分配请求与结果

```python
request = AssignmentRequest(
    records=(TableRecord(table="hr", person_id="E-001"), ...),
    plan=plan,
    allowed_segments={"hr": ("A", "B")},   # 表 -> 允许号段；缺省=不限制
    checkouts=(Checkout(person_id="E-001", pseudonym="...", active=True),),
    cochange_groups=(frozenset({"E-001", "E-002"}),),
    internal_samples=frozenset({"109..."}),
    candidate_cap=1_000_000,               # 单号段枚举组合上限
)
result = assign_pseudonyms(request)
result.mapping        # dict[str, str]：人员 -> 假名，全覆盖、互异
result.changed        # frozenset[str]：换号人员
result.retained       # frozenset[str]：保留旧映射人员
result.changed_count  # int：首要优化指标
```

失败时：

```python
try:
    assign_pseudonyms(request)
except InsufficientCandidatesError as err:
    err.blocking_persons        # list[str]：Hall 违例子集 S
    err.available_pseudonyms    # list[str]：S 的邻域 N(S)，|N(S)| < |S|
```

### 3.3 合成规划

`build_synthetic_plan()` 返回 9 位规划（每号段 1000 个合法号码）：

```
位置 0-1 前缀 A=10 / B=20；位置 2 保留 9；位置 3-5 自由位；
位置 6 校验 B=(7d3+3d4+d5) mod 10；
位置 7 校验 A=(d3+2d4+3d5+7d6) mod 10（依赖 B）；位置 8 保留 7。
```

测试另有一个 4 位“迷你规划”（每号段仅 10 个候选），用于与暴力穷举逐位比对。

## 4. 算法要点

1. **候选生成**：按号段固定前缀与保留位，枚举自由位（10 进制笛卡尔积），
   再按拓扑序写校验位；`candidate_cap` 限制组合规模，超限抛
   `CandidateSpaceOverflow`，避免静默截断。
2. **路由交集**：人员候选号段 = 其所有表允许号段的交集；交集为空即零候选。
3. **可保留判定**：旧号必须是本人活动签出、结构合法、号段仍被路由允许、
   且不与内部样本重合。
4. **同批换号**：并查集把交叠的组合并为组件；只有组件内全员可保留时，
   该组件才能整体保留。
5. **最小换号**：枚举可保留组件的保留掩码（≤12 人时至多 4096 个），按保留
   人数降序处理；对每个掩码在“换号者—候选号”二分图上求完美匹配。
6. **字典序最小**：按人员顺序贪心选择当前最小号码，每步用增广路
   （Kuhn）验证剩余图仍可完美匹配。
7. **Hall 报告**：匹配失败时从无法增广的人员出发收集可达人员集 S，
   其邻域 N(S) 即互相挤占的外发号；整个请求以异常终止，无任何部分结果。

## 5. 运行方法

```bash
python3 -m unittest discover -s tests -v
```

预期：`Ran 46 tests ... OK`（本机实测约 0.4 秒）。

## 6. 验证范围与实测证据

全部断言基于实际执行，未使用网络或外部服务。

- **校验规则（10 项）**：加权值手算核对、篡改位/保留位/未知前缀拒绝、
  模 11 自定义 `X` 字符表、规则依赖拓扑序（`759` 手算）、循环依赖拒绝、
  保留位与校验位冲突拒绝、枚举确定性与有序性。
- **分配主流程（8 项）**：与独立暴力穷举（笛卡尔积与排列两种实现）逐位
  比对字典序最小解、跨表同一人员标识一致、路由交集（含空交集）、内部
  样本与活动签出阻塞、已归还签出不阻塞、号段前缀可区分。
- **保留策略（6 项）**：合法旧号保留、损坏旧号不可保留也不可复用、路由
  变更强制换号、与内部样本冲突强制换号、最小换号优先于字典序、同换号数
  下字典序最小。
- **同批换号（5 项）**：全有效则同留、一失效则同换、交叠组传递合并、
  未知人员拒绝、换号后字典序最小。
- **失败处理（5 项）**：Hall 违例的人员与邻域号码正确、零候选人员单独
  成集、活动签出耗尽号段、重复失败不产生部分结果、重复活动签出前置拒绝。
- **边界与校验（12 项）**：12 人可分配、13/14 人拒绝、空输入、枚举上限
  边界（999 拒绝 / 1000 通过）、嵌套前缀、长度不一致、字符表与模数不匹配、
  未知号段/未知表、重复保留位、权重位置长度不一致。
- **随机性质交叉验证（开发期执行，脚本已移除）**：3 个随机种子 × 400 个
  合成场景（共 1200 个），由独立的并查集+掩码+暴力匹配实现重算：可行场景
  的换号人数与字典序结果逐位一致（1066 个），求解器报失败的场景（134 个）
  经独立重算确认确实无解。

## 7. 约束与安全说明

- 模块仅实现题面规定的防御性判断（结构校验、阻塞集合、互异与 Hall 诊断），
  不含任何利用、入侵、攻击或规避载荷。
- 全部数据为本地合成；不发起任何网络请求，不读取环境凭据。
- 输入规模受 12 人上限与 `candidate_cap` 双重约束，防止枚举失控。
