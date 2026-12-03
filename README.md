# 故障生存曲线（按故障编号，整数分钟）

从不完整的恢复记录估算「一次故障在给定时长内被恢复」的概率。实现为纯标准库
Python 3.11.6，无第三方依赖，无网络访问。

## 运行

```bash
python3 -m unittest discover -s tests -v     # 全部测试
python3 examples/demo.py                     # 合成数据演示
```

## 公开 API

```python
from failure_survival import Failure, Observation, fit

Observation(start, end, recovered_at=None, found_recovered=False)
Failure(failure_id, onset, observations)
result = fit(failures)          # build_survival_curve 是同一函数的别名
```

| 类型 | 字段 | 含义 |
| --- | --- | --- |
| `Observation` | `start`, `end` | 闭区间覆盖的整数分钟（含两端），要求 `start < end` |
| | `recovered_at` | 该来源**亲眼看到**故障恢复的分钟，必须落在覆盖区间内 |
| | `found_recovered` | 该来源在 `start` 接入时发现故障**已经**恢复 |
| `Failure` | `failure_id` | 故障编号，同一故障的所有来源都挂在这一条记录上 |
| | `onset` | 故障开始分钟；任何观察不得早于它 |
| | `observations` | 该故障的全部观察来源（至少一个） |

`recovered_at` 与 `found_recovered` 互斥；两者都不给表示该段观察内故障一直未恢复。

`SurvivalResult`：

- `steps`：每步一个 `Step(minute, at_risk, recovered, survival)`，
  `at_risk` / `recovered` 是故障编号元组，`survival` 是 `fractions.Fraction`。
- `interval_censored`：`IntervalCensoredCase(failure_id, lower, upper,
  observed_unresolved_until, source_attach_minute)`，恢复只知落在
  `[lower, upper]` 整数分钟内。
- `right_censored`：`RightCensoredCase(failure_id, last_observed_minute)`。
- `survival_at(minute)`：`P(T > minute)`，恰在该分钟发生的恢复已计入。
- `recovery_probability(duration)`：`P(T <= duration) = 1 - survival_at(duration)`。
- `step_at(minute)`：取某一分钟的更新，缺失时抛 `KeyError`。

`fit`、`reconcile`、`merge_spans`、`gaps_in` 以及 `DataError` 都从包顶层导出。

## 口径

每个**故障编号**是一个单位；同一故障的多个来源、重叠覆盖、重新接入只算一个
风险集成员。

- **风险集**：在某个确切恢复分钟 `t`，只有在 `t` 分钟仍处于观察覆盖内、且
  `t` 之前仍未被判定恢复的故障才计入。观察空档内的故障即使实际上未恢复，也不
  在空档里被计入风险集。
- **同刻退出**：在 `t` 分钟停止观察的故障仍参与 `t` 分钟的更新，更新之后才退出。
  重新接入的故障若在 `t` 之前已被判定恢复（含区间删失），则不参与 `t` 及以后的更新。
- **覆盖合并**：整数分钟是原子单位，`[0,4]` 与 `[5,9]` 之间没有未观察的分钟，
  合并为 `[0,9]`。只有真实的空档才产生 gap。
- **更新**：`S(t) = S(t-) * (1 - d(t)/N(t))`，全部用 `Fraction` 精确计算，不做浮点
  舍入。同一分钟多个恢复只做一次更新。
- **区间删失**：重新接入时发现故障已恢复、且没有其他来源给出确切恢复分钟时，恢复
  被报告为 `[最后见其未恢复的分钟 + 1, 接入前一刻]` 的区间删失，**不会**进入任
  何一步的 `recovered`，也就不会被当成某一分钟的确切恢复。即使区间收缩成单分钟，
  仍按区间删失单列。
- **确切优先**：只要存在 `recovered_at`，该故障即按确切事件处理；与之矛盾的观察
  （在事件分钟后仍未恢复、或在事件分钟前就发现已恢复）抛 `DataError`。

## 校验

以下情况一律抛 `DataError`：非整数/布尔分钟、`start >= end`、`recovered_at` 落在
覆盖区间外、观察早于 `onset`、故障无观察记录、编号为空或重复、多个来源报告互相
冲突的确切恢复时刻、确切事件与其他来源的未恢复观察矛盾、`found_recovered` 的接入
时刻早于或等于 `onset`、在 `found_recovered` 接入后仍有来源观察到未恢复、
`survival_at` 收到负数或非整数分钟。

## 验证范围（实测）

`python3 -m unittest discover -s tests -v` → **55 项测试全部通过**。覆盖：

- `tests/test_estimator.py`：覆盖合并与空档、单故障/同分钟多故障、延迟接入、
  修复前停止观察、同刻退出、空档恢复的区间删失、手算两步曲线（4 分钟时
  3/3→1/3，7 分钟时 2/1→1/6）、生存查询与恢复概率、全部边角与校验分支。
- `tests/test_interleaving.py`：重新接入同一故障、重叠+重接的多来源合并、
  同刻退出与同刻恢复交错、延迟接入恰在事件分钟加入、空档内发生事件时该故障
  的排除、区间删失故障仍可出现在更早的风险集、区间恢复永不变成确切步、
  多故障交错下的逐步风险集（1→3/4→1/4→0）、分数分母保持（4/5·3/4·2/3 = 2/5）。
- `examples/demo.py`：6 个合成故障的输出已实际运行核对——4 分钟风险集 5、
  恢复 2、生存 3/5；9 分钟风险集 2、恢复 1、生存 3/10；18 分钟生存 3/20；
  F-05 区间删失 `[8,15]`，F-06 右删失于 40 分钟。

未做真实数据或外部数据源验证；所有数值断言均来自本地合成数据与实际运行结果。

## 文件

```
failure_survival/model.py      输入模型与校验
failure_survival/estimator.py  覆盖合并、删失归类、Kaplan-Meier 更新
tests/                         unittest 测试
examples/demo.py               合成数据演示
```
