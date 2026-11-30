# capacity-bounds — SRE 灾备容量判定库

灾备演练只测出了若干故障域的**边缘失效率**和**部分联合失效率**（上游共用设施使各域可能相关）。
本库在"所有满足观测的场景概率分布"上，对整体请求成功率给出**精确、可证明**的上下界，
并附上分别达到两端的概率表；观测彼此不相容时，返回一组容量团队可单独复算的极小冲突观测。

全程使用 `fractions.Fraction` 精确有理数运算（自实现两阶段单纯形法 + Bland 规则），
无任何第三方依赖，无浮点误差。

## 模型

- **场景**：至多 8 个明示的联合故障场景（`MAX_SCENARIOS = 8`），外加一个无故障基线场景
  （其概率为残差 `1 − Σp_s`，由库自动引入）。每个场景自带**路由选择顺序**与**后端实例承载上限**。
- **重放**：请求按优先级（大者先，平级保持输入顺序，稳定排序）依次尝试场景内可用路由，
  落到第一个剩余容量足够的后端；路由可共用同一后端（挤占同一容量池）。请求不可拆分。
- **观测**：`Observation(domains, lower, upper)`，单域为边缘失效率、多域为联合失效率，
  区间用分数给出（`Fraction` / `int` / `"3/10"`、`"0.25"` 等字符串；**拒绝 float** 以保证精确性）。
- **界**：以场景概率为变量、观测区间为线性约束，成功率是线性目标，最优值在顶点取得，
  由精确单纯形法求出；返回达到下界与上界的两张概率表（`BoundCertificate`）。
- **冲突**：观测不相容时返回删除过滤法求得的极小冲突子集——去掉其中任意一条即可恢复相容，
  可将该子集重新喂给 `analyze` 独立复算。
- 同样的边缘失效率、不同的联合观测会产生不同的可证保障值（见测试
  `test_same_marginals_different_provable_guarantees`）。

## 公开 API

```python
from capacity_bounds import (
    Route, Request, Scenario, Observation,   # 输入模型
    replay, ScenarioReplay,                  # 单场景重放
    analyze, AnalysisResult, BoundCertificate, MAX_SCENARIOS,
)
```

- `Route(name, backend)`：候选路由，`backend` 相同的路由共用容量。
- `Request(name, priority: int, demand)`：`demand` 为正的精确有理数。
- `Scenario(name, failed_domains, routes, capacities)`：`routes` 为偏好顺序的 `Route` 元组，
  `capacities` 为 `{后端名: 上限}`。
- `Observation(domains, lower, upper, label="")`：域集合上的失效率区间，`0 ≤ lower ≤ upper ≤ 1`。
- `replay(scenario, requests) -> ScenarioReplay`：含 `served_volume`、`success_ratio`、
  `placements`（请求→路由）、`unserved_requests`。
- `analyze(baseline, scenarios, requests, observations=()) -> AnalysisResult`：
  - `feasible=True`：`replay`（基线在前）、`lower` / `upper`（`BoundCertificate`，
    含 `success_rate` 与 `probabilities` 概率表，`as_dict()` 可取字典）；
  - `feasible=False`：`conflicts` 为极小冲突观测子集，`lower`/`upper` 为 `None`。

### 最小示例

```python
from fractions import Fraction
from capacity_bounds import Request, Route, Scenario, Observation, analyze

baseline = Scenario("baseline", frozenset(),
                    (Route("r1", "alpha"), Route("r2", "beta")),
                    {"alpha": 10, "beta": 6})
s1 = Scenario("s1", frozenset({"dc-power"}), (Route("r2", "beta"),), {"beta": 6})
requests = [Request("q1", 3, 4), Request("q2", 2, 4), Request("q3", 1, 4)]
obs = [Observation(("dc-power",), Fraction(1, 4), Fraction(1, 4))]

result = analyze(baseline, [s1], requests, obs)
if result.feasible:
    print(result.lower.success_rate, result.lower.as_dict())
    print(result.upper.success_rate, result.upper.as_dict())
else:
    for o in result.conflicts:
        print("conflict:", o.describe())
```

## 运行方法

```bash
cd <本工作区>
python3 -m unittest discover -s tests -v
```

要求 Python 3.11（开发验证版本 3.11.6），仅使用标准库。

## 验证范围（均基于实际执行与断言）

- **重放**（`tests/test_replay.py`）：优先级顺序与平级稳定性、路由回退、
  共用后端挤占、容量耗尽后的未服务请求、**优先级与后端交错**场景
  （低优先级请求虽先输入仍被挤出）、分数需求/容量、非法输入拒绝
  （未知后端、负容量、非正需求、float）。
- **精确 LP**（`tests/test_simplex.py`）：已知最优解的精确分数值、等式约束对、
  不可行/无界/退化/空约束；并以 120 个固定种子随机小型 LP 与**暴力顶点枚举**
  逐一对拍，最优值精确相等且返回顶点可行。
- **端到端界**（`tests/test_bounds.py`）：四场景合成算例的精确上下界
  （`[5/6, 7/8]`）与达到两端的概率表；校验概率表归一、非负、满足全部观测、
  且点乘权重确实取得证书值；同边缘不同联合 → 不同保障值；联合区间收紧 →
  界嵌套收窄；无观测时界退化为场景比值全距；0 与 8 场景边界、9 场景拒绝；
  字符串分数输入；基线必须无故障域；空请求拒绝。
- **冲突**（`tests/test_conflicts.py`）：三向不相容（两个 4/5 边缘 + 联合 ≤ 1/10）
  返回全部三条且任意真子集相容；矛盾边缘对 + 无关观测时只返回矛盾对；
  返回的冲突子集重新喂入 `analyze` 仍为不可行（可独立复算）。

## 设计说明与限制

- 界是关于"所有满足观测的联合分布"的 Fréchet 式精确界：观测为线性约束、
  目标为线性函数，最优在顶点取得，单纯形法给出精确顶点与概率表。
- 冲突集为**极小**（irreducible）不可行子集，不保证全局最小；多条冲突时的
  具体子集可能依赖观测顺序。
- 请求放置为整体放置（不拆分）；场景内路由列表即"可用路由及顺序"，由输入显式给出。
- 仅标准库；未做网络访问、未安装任何依赖。
