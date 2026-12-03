# rwa_planner：小型光网专线波长规划库

为一批专线申请在同一小型光网中同时开通波长。纯 Python 3.11 标准库实现，无第三方依赖。

## 模型与约束

- 网络由**有向**光纤段构成；一段光纤在**同一方向、同一波长**上只容纳一路专线（反向段相互独立）。
- 每条申请给出起终点与若干**候选简单路径**。
- 普通中继节点必须**沿用入波长**（波长连续性）；因此某条路径每段分别都有空波长，端到端仍可能不可用。
- 配置转换器的节点仅支持**清单列出的有向波长对** `(入波长, 出波长)`，每次转换占用 1 个**转换槽**，整站槽数有上限；已有业务已占用的槽数（`used_slots`）会被保留。
- 已有专线逐段占用 `(链路, 波长)`，规划时必须保留。

## 求解目标（字典序）

1. **最大化**已接入申请的总优先权；
2. 在此前提下**最小化**使用的转换槽总数。

求解器为分支定界精确搜索（先枚举每条申请在各候选路径上所有满足连续性/转换约束且避开已有占用的逐跳波长方案，再做组合优化）。同为最优时按确定性搜索顺序取先找到的方案，同一输入必然得到同一输出。复杂度随申请数与候选方案数指数增长，面向小型网络。

## 公开 API

```python
from rwa_planner import (
    Network, Converter, Request,          # 数据模型
    plan, PlanResult, Lightpath,          # 规划与结果
    replay, ReplayReport,                 # 独立回放校验
    NO_FEASIBLE_PATH, RESOURCE_CONTENTION,  # 拒绝原因代码
    NetworkError,                         # 输入不合法
)
```

### 建网

```python
net = Network(wavelengths=(0, 1, 2))
net.add_link("A", "B")                      # 有向段；bidirectional=True 同时加反向
net.add_converter("B", pairs=[(1, 0)], slots=2, used_slots=0)
net.add_existing(["A", "B", "C"], 0)        # 已有专线：逐段占用波长 0
net.free_wavelengths("A", "B")              # 查询某段剩余波长
```

### 规划

```python
reqs = [Request("r1", "A", "C", priority=5,
                paths=(("A", "B", "C"), ("A", "D", "C")))]
res = plan(net, reqs)
res.admitted["r1"]            # Lightpath(path=(...), wavelengths=(逐跳波长,...))
res.admitted["r1"].conversions  # {节点: (入波长, 出波长)}
res.rejected                  # {rid: "no_feasible_path" | "resource_contention"}
res.total_priority            # 第一目标值
res.total_slots               # 第二目标值
res.slot_usage                # 各转换节点实际占用槽数
```

拒绝原因：`no_feasible_path` 表示即使独占全网资源也没有端到端可行方案；
`resource_contention` 表示单独可行、但在整体最优中因资源竞争未入选。

### 独立回放

`plan` 的输出只含每条已接入线路的逐跳波长，可脱离求解器独立校验：

```python
report = replay(net, reqs, res.admitted)   # 也接受 {rid: (path, wavelengths)}
report.ok            # 全部约束满足
report.violations    # 逐条违规说明（路径不在候选集、与已有/新线路冲突、
                     # 无转换器或转换对不在清单、转换槽超限等）
```

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围（本地合成数据，46 个用例全部实测通过）

- **正常场景**：单申请接入、互不冲突申请全部接入、零跳申请、多候选路径选择。
- **边界**：空申请列表、无候选路径、已有专线占满全部波长（全冲突）——均给出明确结果（空方案 / 逐条拒绝原因，总优先权与槽数为 0）。
- **波长连续性**：每段各自有空波长但无公共波长且无转换器时端到端不可用；加装转换器后可用；有向转换对不可反向使用；槽数为 0 或已被已有业务占满时转换不可用。
- **交错竞争**：同段同向同波长冲突、反向段互不冲突、多申请共用同一转换节点的槽数竞争、多段光纤交错共享时全局最优取舍。
- **目标字典序**：`10 vs 6+6` 验证总优先权最大化；同等接入下选零槽路径；接入更多申请（优先权更高）优先于节省转换槽。
- **独立回放**：合法方案通过；篡改波长（与已有/新线路冲突）、无转换器换波长、未列出转换对、非候选路径、未知申请、波长数不符、未知波长、槽数超限均被逐条检出。
- **输入校验**：重复标识、负优先权、非简单路径、起终点不符、未知光纤段、已有专线重复占用、非法转换器配置等均抛出 `NetworkError`。
- **最优性交叉验证**：`tests/test_bruteforce_crosscheck.py` 用测试内独立实现的暴力穷举，在 2 个手工场景与 8 个固定种子随机小网上核对 `plan` 的目标值与穷举最优一致，并对输出做回放校验。
- **确定性**：同一输入（含不同申请顺序）多次求解结果一致。

## 目录结构

```
rwa_planner/
  __init__.py   公开 API 汇总
  model.py      Network / Converter / Request / Lightpath / PlanResult
  solver.py     plan()：候选枚举 + 分支定界
  replay.py     replay()：独立回放校验
tests/          unittest 测试（合成数据）
```
