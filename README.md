# 中位数准入库（median_gate）

数据室只公布排序位置上的值：研究者轮流询问不同子群的中位数，同一个人可以
同时属于多个子群。本库在**有限值域、公开组成员关系、已答复问题、候选新答复**
给定的条件下，实现一个离线的“准入库”判定器：

1. 把每条中位数答复（偶数人数取**较低中位数**）精确改写为两条计数约束；
2. 判定候选答复与已有答复是否**自洽**（是否存在满足全部约束的人员取值赋值）；
3. 逐人计算**发布前 / 假设发布后**仍可能的取值集合；
4. 若候选答复会把某个“发布前仍有多个可能值的受保护者”锁定为单一值，
   则**拒绝并保留之前的状态**，同时给出发布前的可行赋值证据；
5. 若候选答复本身与历史矛盾（或值不在值域内），返回独立的 `inconsistent`
   结论并单独说明，不与隐私拒绝混淆。

仅使用 Python 3.11 标准库，无第三方依赖、无网络访问；全部验证均为本地
合成数据与普通功能测试。

---

## 1. 运行方法

环境：Python 3.11.6（3.11+ 即可），在本仓库根目录执行：

```bash
# 题面指定的测试命令（35 个测试用例，含 400 组随机差分与 120 段状态序列）
python3 -m unittest discover -s tests -v

# 不带 -v 的等价运行
python3 -m unittest discover -s tests

# 可复现的主场景演示（交错子群 -> 逐步收窄 -> 锁定受保护者 -> 拒绝）
python3 examples/demo.py

# 中等规模（12 人 / 6 值域 / 6 个重叠子群）离线健壮性与计时检查
python3 examples/scale_check.py
```

测试文件：

| 文件 | 覆盖内容 |
| --- | --- |
| `tests/test_solver.py` | 较低中位数位次公式；计数约束与直接排序在 `n≤6、域≤4` 所有形状上逐组合等价；求解枚举与暴力穷举一致；规范字典序；可能集精确 |
| `tests/test_gate_scenarios.py` | 题面主场景的有状态序列、拒绝证据、两条发布前赋值、见证赋值、不自洽分流、越界值、单人组边界、值域大小 1、已唯一的受保护者、仍有歧义、只锁定非受保护者、默认全体受保护、偶数组较低中位数、结构校验、字符串有序域、结果序列化 |
| `tests/test_fuzz_oracle.py` | 固定种子 400 个随机实例与独立暴力 oracle 逐项差分（状态、前后可能集、前两个规范赋值、锁定名单、见证）；120 段多轮 `DataRoom.submit` 交错序列与 oracle 对照及状态不变量；拒绝后插入其他被接受答复再重试 |
| `tests/test_demo_smoke.py` | 以子进程运行 `examples/demo.py`，断言退出码与关键结论 |
| `tests/support.py` | 独立暴力枚举 oracle 与合成实例生成器（测试辅助，非实现） |

最近一次在本机的实测结果：

```
Ran 35 tests in 1.181s

OK
```

`examples/scale_check.py` 最近一次实测（与测试同机）：

```
[1] 字符串有序域检查通过
[2] 单次评估 N=12 D=6: 0.017s status=rejected_privacy locked=('p1',)
[3] 10 轮提交总耗时 3.591s：accepted=1, rejected=1, inconsistent=8；最终历史长度=6
SCALE CHECK OK
```

> 规模说明：求解器是精确的回溯 CSP（带基数约束定点传播），定位为合成验证
> 场景下的小 / 中等体量（测试主体为 2–5 人、域 1–4；额外探针到 12 人、
> 域 6）。最坏情况下不可行证明仍是指数级；大规模真实数据不在本题范围内。

---

## 2. 目录结构

```
workspace/
├── median_gate/            # 准入库包（公开实现）
│   ├── __init__.py         # 公开 API 再导出
│   ├── model.py            # Domain / MedianQuery / 输入规范化 / lower_median_index
│   ├── solver.py           # 基数约束、位掩码 DFS、定点传播、可能集探测、规范枚举
│   └── gate.py             # Status / Decision / LockInfo / evaluate / DataRoom
├── admission.py            # 顶层兼容入口（import admission 即可用同一套 API）
├── examples/
│   ├── demo.py             # 主场景可运行演示（输出中文结论与 JSON）
│   └── scale_check.py      # 中等规模离线检查 / 计时
├── tests/                  # tests/test_*.py + support.py 暴力 oracle
└── README.md
```

---

## 3. 公开 API

### 3.1 纯函数 `evaluate`

```python
from median_gate import evaluate

decision = evaluate(
    domain=[0, 1, 2],                 # 有限有序值域，按低 -> 高给出
    persons=["a", "b", "c", "d"],     # 人员全集（ID 可哈希、唯一）
    groups={                           # 公开组成员关系；同一人可在多组
        "bc":   ("b", "c"),
        "cd":   ("c", "d"),
        "abcd": ("a", "b", "c", "d"),  # 4 人组：较低中位数 = 排序后第 2 个
        "ab":   ("a", "b"),            # 2 人组：较低中位数 = 较小者
    },
    history=[("bc", 0), ("cd", 0), ("abcd", 1)],  # 已答复问题
    candidate=("ab", 2),              # 候选新答复
    protected=["a"],                   # 受保护者；None 表示全体人员
)
```

查询元素支持三种等价写法：

```python
("ab", 2)                                  # (group_id, value)
MedianQuery(group="ab", value=2)          # 数据类
{"group": "ab", "value": 2}                # 映射
```

参数契约错误（未知子群 / 未知人员 / 空值域 / 空组 / 历史答案越界 /
受保护者不在人员集合等）抛出 `MedianGateError(ValueError)`；
**候选语义不自洽不抛异常**，而是返回 `status="inconsistent"` 的 `Decision`。

### 3.2 有状态 `DataRoom`

```python
from median_gate import DataRoom

room = DataRoom(domain=[0, 1, 2], persons=["a", "b", "c", "d"],
                groups=groups, protected=["a"], history=history)

decision = room.submit(("ab", 2))   # 仅 accepted 时追加进 room.history
print(room.answers)                  # 已发布 (group, value) 元组序列
print(room.possible_values())        # 当前历史下逐人可能集
print(room.snapshot())               # 可 JSON 化的状态快照

# 也可以先纯评估不改状态：
preview = room.evaluate(("ab", 2))
```

别名：`AdmissionGate = DataRoom`、`admit(...) = evaluate(...)`；
顶层 `admission` 模块再导出全部公开名字。

### 3.3 `Decision` 结果字段

| 字段 | 含义 |
| --- | --- |
| `status` | `Status.ACCEPTED` / `Status.REJECTED_PRIVACY` / `Status.INCONSISTENT`（均为 `str` 枚举，可直接与字符串比较） |
| `reason_code` | `None`；`protected_person_locked`；`candidate_contradicts_history`；`candidate_value_out_of_domain` |
| `message` | 面向人的中文说明（拒绝 / 不自洽时解释原因） |
| `candidate` | 归一化后的 `MedianQuery` |
| `history` | 评估所依据的发布前历史 |
| `before_possible` | `{person: (域值, ...)}`，发布前（仅历史约束）逐人全部可能值，按值域顺序 |
| `after_possible` | 假设发布候选后的逐人可能集；候选不自洽时为 `None` |
| `locked` | `tuple[LockInfo, ...]`，每个被锁定受保护者一条证据 |
| `locked_protected` | 被锁定受保护者 ID 元组（`locked` 的便捷投影） |
| `before_assignments` | 发布前**规范枚举顺序的前两个可行赋值**（不足两个按实际数量） |
| `.accepted / .rejected / .inconsistent` | 状态布尔便捷属性 |
| `.to_dict()` | JSON 友好的普通字典（`examples/demo.py` 中有完整 JSON 输出） |

`LockInfo` 字段：

```python
LockInfo(
    person="a",
    before_values=(1, 2),          # 发布前可能值（长度 > 1）
    after_value=2,                 # 发布后被锁定到的唯一值
    witness_assignments=(          # 两条发布前可行赋值，分别取最小/最大前可能值
        {"a": 1, "b": 1, "c": 0, "d": 1},
        {"a": 2, "b": 1, "c": 0, "d": 1},
    ),
)
```

### 3.4 其他公开函数 / 类

- `possible_sets(domain, persons, groups, history) -> dict[person, tuple[value, ...]]`
- `lower_median_index(n) -> int`：返回 `(n - 1) // 2`，即偶数取较低中位数的 0-based 位次
- `Domain`：有序有限值域封装（也可直接传 `list/tuple/range`）
- `MedianQuery`、`MedianGateError`
- 求解器层：`median_constraints`、`CardConstraint`、`find_assignments`、
  `possible_ranks`（一般无需直接使用，测试与扩展时可用）

---

## 4. 判定规则与算法

### 4.1 中位数约束的等价改写

对子群 `G`（人数 `n`），较低中位数的排序位次为 `k = (n-1)//2`
（`n=2` 时 `k=0` 即两者较小值；`n=4` 时 `k=1` 即两个中间值中较低者）。
若答复值 `a` 在值域中的位次为 `r`，则“`G` 的 lower-median 等于 `a`”
等价于两条基数约束：

```text
# { p ∈ G : rank(x_p) <  r } <= k      （严格小于答复值的至多 k 人）
# { p ∈ G : rank(x_p) <= r } >= k + 1   （不大于答复值的至少 k+1 人）
```

该改写对 `n` 为奇 / 偶、答复值位于值域端点等情形均精确
（`tests/test_solver.py` 在全部小形状上与直接排序逐组合核对）。

### 4.2 精确求解与可能集

- 每个变量（人）的域用一个 Python 大整数位掩码表示；
- DFS 回溯，节点先做基数约束**定点传播**：把作用域成员分为
  必满足 / 必不满足 / 灵活三类，在 `<= B` 紧界 `cap=0` 时强制灵活成员
  取谓词外的值，在 `>= A` 紧界 `need=f` 时强制灵活成员取谓词内的值；
  传播失败即剪枝；
- 可行性搜索使用 MRV 动态选变量、位次升序；规范枚举使用人员注册顺序；
- 逐人可能集通过“对每个候选位次固定后求一个解”的探测得到，
  因此是**精确集合**而非近似；
- `before_assignments` 是固定人员顺序 + 值域升序下字典序最靠前的至多两个
  可行赋值，与暴力 `itertools.product` 过滤的顺序一致（fuzz 中逐例比对）。

### 4.3 准入流程（严格按题面顺序）

1. 规范化输入并校验结构；历史必须自洽（`DataRoom` 只可能保存已接受答复）。
2. 求发布前约束下的规范前两个可行赋值与逐人可能集 `Before(p)`。
3. 加入候选约束：
   - 若不存在任何可行赋值 → `inconsistent`
     （`candidate_contradicts_history`；候选值越界为
     `candidate_value_out_of_domain`），**单独说明，不做锁定判定，状态不变**。
4. 否则求发布后逐人可能集 `After(p)`。
5. 对每个 `p ∈ protected`，若 `|Before(p)| > 1` 且 `|After(p)| == 1`
   → 记为一个锁定事件。
6. 存在锁定事件 → `rejected_privacy`：返回证据，`DataRoom` 不追加历史；
   否则 → `accepted`：`DataRoom` 追加该答复。

注意：只保护“原本有歧义”的人；发布前已经唯一的受保护者不受此规则约束；
锁定非受保护者不触发拒绝；候选不自洽优先于一切隐私判定。

---

## 5. 主场景（合成数据，可复现）

值域 `[0,1,2]`，人员 `a,b,c,d`，子群：`bc=(b,c)`、`cd=(c,d)`、
`abcd=(a,b,c,d)`（4 人，较低中位数）、`ab=(a,b)`，受保护者 `a`。

| 轮次 | 候选 | 结果 | 关键效果 |
| --- | --- | --- | --- |
| 1 | `bc = 0` | accepted | `a` 不在组内，可能集仍 `{0,1,2}` |
| 2 | `cd = 0` | accepted | `a` 仍 `{0,1,2}` |
| 3 | `abcd = 1` | accepted | `a` 收窄为 `{1,2}`，**仍有歧义** |
| 4 | `ab = 2` | **rejected_privacy** | `min(a,b)=2` 把 `a` 锁为 `2`（发布前 `{1,2}`） |

第 4 轮的真实关键输出：

```text
结论: rejected_privacy | reason: protected_person_locked
发布前 a 的可能值: [1, 2]
发布后 a 的可能值: [2]
发布前规范前两个可行赋值:
   {'a': 1, 'b': 1, 'c': 0, 'd': 1}
   {'a': 1, 'b': 1, 'c': 0, 'd': 2}
被锁定受保护者 'a': [1, 2] -> 2
  一对见证赋值: ({'a': 1, 'b': 1, 'c': 0, 'd': 1},
                {'a': 2, 'b': 1, 'c': 0, 'd': 1})
当前已答复历史: (('bc', 0), ('cd', 0), ('abcd', 1))   # 拒绝后原样保留
```

同状态下再问 `abcd = 2`（与已发布的 `abcd = 1` 矛盾）：

```text
结论: inconsistent | reason: candidate_contradicts_history
```

该场景的手工约束推导与程序结果一致，并且被
`tests/test_gate_scenarios.py` 与 `examples/demo.py` 双重固定。

---

## 6. 验证范围与边界 / 交错覆盖

所有验证只使用本地合成输入与标准库，不接触真实账户、设备或外部系统，
不包含任何攻击 / 利用 / 绕过内容；本库只实现题面规定的防御性准入判断。

已由实际执行断言覆盖的情况：

- **正常场景**：单条 / 多条中位数答复的接受；三种查询输入形式；
  整数域与字符串有序域；结果 JSON 序列化。
- **偶数取较低中位数**：`n=2`（取较小值）、`n=4`（下标 1 而非下标 2）
  的专门用例，并用 `[0,1,2,2]` 这类“较低=1、较高=2”的世界区分两种约定。
- **边界**：单人子群（中位数即本人值）直接锁定受保护者并拒绝；
  值域只有 1 个值时全员发布前已唯一 → 接受；候选值越界 → 不自洽；
  空历史；重复同答案幂等接受；同组矛盾答案 → 不自洽；
  未知组 / 未知人 / 空组 / 空域 / 未知受保护者 / 历史越界 → `MedianGateError`。
- **交错**：同一人属于多个重叠子群（`bc` 与 `abcd` 共享 `b,c` 等）；
  三轮答复累计把受保护者从 3 值收窄到 2 值（仍放行），第四轮锁为 1 值
  （拒绝）；拒绝后重复提交结论一致且状态不变；拒绝后插入另一个被接受的
  答复再重试同一候选，仍按最新状态拒绝。
- **策略边界**：受保护者发布前已唯一不拒绝；受保护者始终多值不拒绝；
  候选只锁定非受保护者时放行；默认受保护集合为全体人员。
- **差分验证**：400 组固定种子随机实例（2–5 人、域 1–4、1–4 个随机
  重叠子群、0–3 条自洽历史、随机/派生候选、随机受保护子集）中，
  状态分类、`before_possible`、`after_possible`、锁定名单、
  规范前两个赋值与独立暴力 oracle **全部一致**；
  120 段随机多轮 `DataRoom.submit` 序列与逐次 oracle 对照，
  且“接受才追加、拒绝/不自洽保持、历史始终存在可行赋值”不变量全部成立。
- **端到端**：`tests/test_demo_smoke.py` 以隔离模式子进程运行演示脚本。

未覆盖 / 如实说明的限制：

- 未做大规模性能基准测试套件；`examples/scale_check.py` 仅为人工复跑的
  中等规模探针（其约 3.6s 的总耗时含一次约 3s 的困难不可行证明，
  随机器负载波动）。
- 未实现持久化 / 并发 / 网络服务；`DataRoom` 是进程内状态。
- 未使用也未安装任何第三方依赖；未读取任何凭据或访问网络。
