# 封箱证物质量核对 (sealed-box evidence reconciliation)

一个纯 Python 3.11、零依赖的核对模块：给定按箱内成员展开的交接链、各秤的偏差
允许范围与读数精度、若干皮重和少量单件称重，回答两个问题——

1. **整组记录联立是否有解？** 若每次毛重各自都能解释、联立却无解，列出触发冲突的
   称重记录与交接动作。
2. **指定一次出入箱，质量变化是"必然 / 可能 / 无法成立"？**

全程只用整数（以最小计量单位计），不做任何浮点运算。

---

## 快速开始

```bash
# 运行测试（题目要求的入口）
python3 -m unittest discover -s tests -v

# 命令行核对一份记录（纯标准库，无第三方依赖）
python3 -m evidence_recon examples/clean_reseal.json --event BOX-7 PHONE L1 L2
python3 -m evidence_recon examples/joint_conflict.json
```

命令行输出 JSON，进程退出码：`0` 表示联立有解，`1` 表示无解/冲突，`2` 表示输入
格式错误。加 `--event BOX ITEM OUT_LEG IN_LEG` 可同时给一次出入箱的三值结论。

## 公开 API

核心对象与函数均从顶层包导出（`from evidence_recon import ...`）：

### 输入模型（`evidence_recon.models`）

| 名称 | 含义 |
| --- | --- |
| `Scale(scale_id, bias_bounds=((0,0),), precision=1, bias_group=None, remark="")` | 一台秤。`bias_bounds` 是若干闭整数区间（可非凸，如"要么基本为零、要么明显偏置"）；`precision` 是显示分辨率；`bias_group` 把多台秤声明为**共用同一偏差**。 |
| `Tare(tare_id, box_id, mass=None, tolerance=0)` | 一只皮重（空箱）。`mass=None` 表示质量未知、由记录反推；`tolerance` 给已知质量的容差。同一 `tare_id` 可被多次称重复用——这正是"同一封条号复称"的建模方式。 |
| `Weighing(record_id, box_id, seal_id, tare_id, scale_id, reading)` | 一次毛重读数。`seal_id` 允许重复：换内衬后又按同一封条号复称是合法记录，不是错误。 |
| `Leg(leg_id, item_id, direction, qty=None, note="")` | 一次交接动作，`direction` 为 `OUT`（装箱外）或 `IN`（装回箱）。`qty` 若给出，则把该证物质量固定为该值。 |
| `KnownItemMass(item_id, mass, scale_id=None)` | 一次单件称重。`scale_id=None` 时为精确证书值；给出 `scale_id` 时 `mass` 是该秤上的读数，受该秤偏差/精度约束。 |
| `Chain(box_id, seal_id, legs=(), boundaries=(), initial_members=(), base_mass=0)` | 一个箱的交接链。`boundaries` 是 `(已执行动作数, 称重)` 序列，把称重卡在动作之间；`base_mass` 是全程在内、不单列的额外质量（如衬垫）。 |
| `Scenario(scales, tares, known_item_masses, chains)` | 完整记录集，构造时做结构校验。 |
| `ModelError` | 输入结构不自洽时抛出（含具体原因）。 |

### 分析（`evidence_recon`）

| 函数 | 作用 |
| --- | --- |
| `check(scenario) -> ConflictReport` | 判断整组记录是否有解。无解时 `minimal_core` 给出**极小不一致核**（其任一真子集都有解），`triggered_records` 给出"移除即恢复可解"的记录，`implicated_legs` 给出冲突记录所夹住的交接动作，`core_individually_explainable` 说明核内每条记录单独看是否成立。 |
| `evaluate_event(scenario, box_id, item_id, out_leg_id, in_leg_id) -> EventVerdict` | 对一次"取出—放回"给出三值结论，见下节。 |
| `find_solution(scenario) -> Solution \| None` | 给出一个联立可行的具体赋值（各证物质量、皮重、偏差），或 `None`。 |
| `scenario_from_dict` / `scenario_to_dict` | 在 JSON 可表达的字典与 `Scenario` 之间互转（`evidence_recon.io`）。 |
| `SolverLimit` | 搜索超出节点预算时抛出——表示"算不动"，绝不冒充"无解"。 |

## 三值语义：必然 / 可能 / 无法成立

对一次指定的出入箱事件，令 `delta = 放回后质量 − 取出前质量`。模块在**允许该证物
改变质量**的整数模型里求出 `delta` 的精确整数区间 `[lo, hi]`，再据此定性：

| `status` | 中文 | 判定 | 含义 |
| --- | --- | --- | --- |
| `NECESSARY` | 必然 | `lo > 0` 或 `hi < 0`（`0` 不可达） | 任何自洽读法都要求该事件发生质量变化。 |
| `POSSIBLE` | 可能 | `lo ≤ 0 ≤ hi` 且存在非零取值 | 记录允许但**不强制**质量变化。 |
| `IMPOSSIBLE` | 无法成立 | 只有 `0` 可达 | 没有任何自洽读法允许质量变化，无法据此立论。 |
| `INFEASIBLE` | 记录冲突 | 即使允许该证物变化仍无解 | 先解决 `check()` 报出的冲突，才能评价此事件。 |

`EventVerdict.delta_range` 是精确整数区间；`to_dict()` 给出 JSON 友好形式，含
`status_word` 的自然语言说明。**注意**：结论只陈述"记录蕴含什么"，不推断任何人的
动机或是否违规。

## 计量模型

一次毛重读数 `R`（秤 `s`、皮重 `T`、箱内真实内容 `C`）满足

```
R = C + T + b_s + r
```

- `b_s`：该秤的偏差，**整组记录里固定为一个整数**，且同一台秤（或同一 `bias_group`）
  的所有读数共用它——这就是"复称沿用同一台秤的偏差"。
- `r`：该次读数的显示残差，取值于 `[-p//2, p//2]`（`p = precision`）；`p = 1` 即精确。
- 于是 `C = R − T − b_s − r`。皮重、偏差、精度均参与约束。
- 单件称重即 `T = 0` 的同式。

建模后每条称重化为一条整数约束 `lo ≤ 皮重 + Σ(箱内证物质量) + 偏差 ≤ hi`，其中
`lo/hi` 已把 `±p//2` 折入。证物质量对整组记录**不变**（守恒）；只有在评价某事件时，
才把该证物拆成"取出前 / 放回后"两个变量。

## 求解与冲突定位的实现

- **整数约束求解器**（`solver.py`）：区间域上的边界传播 + 分支定界，支持非凸域。
  精确求 `min/max`；对可互换变量（在每条约束里系数完全相同者）做对称归约，显著缩小
  搜索。
- **隐含差分约束**（`build.py` 的 `aux`）：同一箱相邻两次称重之差只涉及其间移动的
  证物与皮重/偏差之差，该式由两条记录约束机械相减得到，**不改变解集**，但让传播极强
  （测试 `test_aux_equivalence.py` 在随机场景上双向交叉验证这一点）。
- **冲突定位**（`conflict.py` + `analysis.py`）：先找最小基数的不可满足记录子集
  （`minimal_inconsistent_core`），再做逐条移除探测确认哪些记录"移除即恢复可解"，
  最后映射回被夹住的交接动作。探测只增删给定记录，绝不臆造数据。

## 运行与依赖

- 仅需 Python 3.11（标准库即可；无第三方依赖，无需安装）。
- 测试入口：`python3 -m unittest discover -s tests -v`。
- 命令行：`python3 -m evidence_recon <records.json> [--event BOX ITEM OUT IN]`。

## 验证范围（依据实际执行与断言）

测试共 96 项，全部通过（`python3 -m unittest discover -s tests`）。覆盖：

- **结构校验**（`test_models.py`）：倒置/重复区间、非整数精度、负质量、未知秤/皮重、
  皮重箱号错配、重复记录、动作方向错误、从箱外取出不存在证物、同一界位两次称重等。
- **求解器**（`test_solver.py`）：整数除法、区间归一/裁剪、非凸域、负系数、极值、
  对称归约保持解、节点预算异常。
- **正常场景与三值判定**（`test_analysis.py`）：精确秤下干净往返 → `IMPOSSIBLE`；
  精度放宽 → `POSSIBLE`；复称偏重/偏轻 → `NECESSARY` 及精确 `delta_range`；
  偏差组、皮重容差、未知皮重反推、单件证书值及其矛盾。
- **冲突定位**（`test_conflict.py`）：两/三记录极小核、核内记录单独可解释标志、
  无关箱不被牵连、不一致集上事件报 `INFEASIBLE`。
- **交错与多箱**（`test_interleaved.py`）：同链多次出入箱分别判定、重叠出入箱
  （单条扰动可归因于任一证物→不判为"无变化"）、同一证物跨两箱共用质量、
  同封条号复用（含换皮重暴露漂移）。
- **交接动作给定质量**（`test_leg_qty.py`）、**随机等价性**（`test_aux_equivalence.py`
  200 组随机场景交叉验证 aux 不改解集）、**规模**（`test_props.py` 十多证物多事件、
  注入冲突的快速定位）、**数据加载/往返/命令行**（`test_io.py`）、
  **随附示例**（`test_examples.py`）。

**未覆盖 / 局限（如实记录）**：没有对真实案件数据验证（全部为本地合成数据）；
搜索为指数级，超大且高度耦合的记录集可能触发 `SolverLimit`（此时如实报"算不动"，
不冒充无解）；"上界"按最大读数加偏差/精度余量估计，极端大质量场景请显式提供
证书值或更紧的容差。

## 目录

```
evidence_recon/   实现（models / solver / build / conflict / analysis / io / __main__）
tests/            96 项单元与集成测试（helpers.py 提供一致记录构造器）
examples/         可直接运行的示例记录（干净复称、联立冲突）
```
