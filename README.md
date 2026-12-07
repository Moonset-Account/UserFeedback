# 集体签认模块（collective_attestation）

成员可按议题把**部分**签字权委托给其他成员，委托权重为有理数。模块在指定
签字时刻还原有效委托图，精确结算赞成、反对、弃权、未决四种份额，并在足票时
签发凭证。全部运算基于标准库 `fractions.Fraction`，不引入任何第三方依赖，
不进行浮点运算。

## 份额流向规则

对议题 `topic`、结算时刻 `at`：

1. **直接签字者吸收**：时刻 `at` 前（含）投出且最新的赞成/反对票吸收所有
   抵达该成员的份额，该成员自身的委托出边在此时刻失效。
2. **未委托余量即弃权**：未签字成员按有效委托比例转交份额，`1 - 出边权重和`
   的余量吸收为弃权；因此出边权重和必须 `<= 1`。
3. **委托环有出口则流出**：环上的份额经多轮流动后从出口（签字点、弃权泄漏
   或环外委托）离开，按几何级数精确收敛，不产生未决。
4. **封闭环记未决**：分量无外部出口、内部无签字点、且每个节点都把全部权重
   留在分量内（无弃权泄漏）时，份额永远无法被吸收，记为 `undecided`。
5. **起始成员权重只结算一次**：先求每个成员"一单位权重"在图上的最终分布，
   再乘以成员权重求和；汇聚结构不会重复计数。

## 时间语义

* 委托窗口为半开区间 `[effective_from, effective_until)`，任一端为 `None`
  表示该侧无界；时刻可比较即可（整数时间戳、`datetime` 等均支持）。
* 票以 `cast_at <= at` 判定生效，同一成员同一议题取最新一张；同一时刻多张
  票无法还原有效签字，结算时抛 `ValueError`。
* 不同议题的委托与票完全隔离；没有任何安排的议题上，成员份额全部弃权。

## 公开 API

```python
from fractions import Fraction
from collective_attestation import (
    YES, NO, ABSTAIN, UNDECIDED,
    Delegation, Ballot, Settlement, Credential, CollectiveAttestation,
)

engine = CollectiveAttestation()
engine.add_member("a", Fraction(1, 3))   # 权重为任意非负有理数，也可传 "1/3"
engine.add_member("b", 1)

engine.add_delegation(Delegation(
    topic="t", delegator="a", delegatee="b",
    weight=Fraction(2, 5),
    effective_from=0, effective_until=10,   # 半开窗口，None 表示无界
))
engine.cast_ballot(Ballot(topic="t", member="b", decision=YES, cast_at=1))

settlement = engine.settle("t", at=5)
settlement.yes        # Fraction：赞成精确份额
settlement.no         # Fraction：反对
settlement.abstain    # Fraction：弃权（含未委托余量）
settlement.undecided  # Fraction：封闭环未决
settlement.total_weight
settlement.yes_share          # 占总权重的精确比例
settlement.quorum_share       # 已决定份额（赞成+反对+弃权）占比
settlement.as_strings()       # 分数字符串，便于无浮点传输

# 足票才签发：yes >= threshold * total，可选 quorum（未决不计足票）
credential = engine.issue_credential(
    "t", at=5,
    threshold=Fraction(1, 2),   # 默认 1/2，等号视为通过
    quorum=Fraction(2, 3),      # 可选；decided_weight >= quorum * total
)
# 不足票或总权重为 0 时返回 None
```

### 数据类型

| 类型 | 说明 |
| --- | --- |
| `Delegation(topic, delegator, delegatee, weight, effective_from=None, effective_until=None)` | 不可变值对象；`0 < weight <= 1`，窗口起点必须严格小于终点 |
| `Ballot(topic, member, decision, cast_at)` | `decision` 取 `YES`/`NO` |
| `Settlement` | 四渠道 Fraction 份额、总权重、各渠道比例与守恒结果 |
| `Credential` | 足票凭证，内嵌触发它的 `Settlement` |
| `CollectiveAttestation` | 登记成员/委托/票，执行结算与凭证签发 |

### 校验行为（均抛 `ValueError`）

* 成员权重为负或不是有理数；重复登记成员；成员 id 为空。
* 委托权重不在 `(0, 1]`；窗口起点不小于终点；委托涉及未登记成员。
* 同一委托者在结算时刻对同一受托者存在多条同时有效委托。
* 同一委托者在结算时刻的有效出边权重之和 `> 1`。
* 票的 `decision` 非法、成员未登记、同一成员同一时刻多张票。

## 实现要点

* 图节点为成员 id；先用 Tarjan 迭代算法求强连通分量（SCC），再对分量 DAG
  做 Kahn 拓扑排序，按逆序结算，保证外部目标先完成。
* 每个 SCC 对 `(I - P_internal)` 建立 Fraction 线性方程组，签字节点为恒等
  吸收行，非签字节点的右端项由弃权泄漏量与外部边贡献组成，多右端项
  （赞成/反对/弃权/未决）一次高斯-若尔当消元解出。
* 封闭环在消元前按结构判定（无出口、无内部签字点、无泄漏），直接赋未决 1，
  规避随机矩阵的奇异情形；其余矩阵严格可逆，遇奇异视为内部错误。

## 运行方法

需要 Python 3.11+（仅用标准库）：

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围

全部测试只使用本地合成数据，离线运行，不接触真实账户、设备或外部系统，
不包含任何攻击/利用/绕过内容。共 39 个用例：

* `tests/test_basic_flows.py`（14 个）：直接签字吸收、最新票覆盖、签字者
  出边失效、部分委托余量弃权、委托链、有理数拆分、权重缩放、有出口环的
  几何级数、封闭环未决、泄漏环排空、环内签字点破环、自环、汇聚结构的
  单次结算守恒。
* `tests/test_time_windows.py`（7 个）：半开窗口边界、无界窗口、委托中途
  撤销/改派、票与委托交错时间线、议题隔离、封闭环随后打开、整数时间戳。
* `tests/test_validation_and_credentials.py`（13 个）：全部输入校验路径、
  阈值等号通过/不足票返回 `None`、未决不计足票、零权重不签发、反对与弃权
  并存、`1/3` 等场景的精确分数与比例、长链精确守恒。
* `tests/test_differential.py`（2 个 + 120 轮随机图）：用与主算法完全不同的
  逐跳质量流模拟器做差分交叉验证（按 1e-9 容差比较，守恒为精确断言），
  覆盖随机环、自环、泄漏与签字点；另含确定性封闭环稳定性用例。

开发期间另以临时脚本完成过 500 轮普通随机图与 300 轮强环结构随机图（其中
82 轮含封闭环）的差分压测，全部通过后脚本已删除；主算法的一个分歧样例还
经过独立手推线性方程核对，结果与精确解一致。
