# 证物封箱交接链质量核对模块

移送证物时只记录封箱毛重；有的箱子为复查临时取出过一件，换内衬后又按
同一个封条号复称。本模块把交接链记录统一建模为**整数最小计量单位**下
的线性约束，用于核对记录是否自洽，并对指定一次出入箱的质量变化给出
**必然 / 可能 / 无法成立** 的三值判定。

## 模型与假设

- **变量**（均为整数，单位为题面统一的最小计量单位）：
  - `m:证物` —— 每件证物的不变质量；
  - `t:皮重版本` —— 每次有效皮重；换内衬产生新版本，未换则各次称量
    共用同一皮重变量；
  - `d:秤` —— 秤偏差，落在登记的允许范围内；**同一台秤的各次（复）称
    沿用同一个偏差变量**，即复称间偏差相关而非独立。
- **约束**：每次称重记录 `gross`、读数精度 `p` 解释为四舍五入窗口
  `gross - p//2 ≤ Σ(箱内证物质量) + 皮重 + 秤偏差 ≤ gross + (p-1)//2`；
  单件称重同理（可扣除已知容器常量）。
- **判定**：对指定出入箱事件，质量变化定义为出入箱证物质量之和
  （箱内减少记为正）。设其可行值域为 `[dmin, dmax]`，申报值为 `D`：
  - `D` 无可行解 → **无法成立**；
  - `dmin == dmax == D` → **必然**；
  - 否则 → **可能**。
- **冲突定位**：整链不可行时，给出删除极小的冲突约束子集（IIS：子集
  不可行、去掉任意一条即可行），并列出涉及的称重记录、交接动作、
  证物、皮重版本与秤；同时报告每条记录各自是否单独可解释。

## 公开 API

```python
from evidence_reconcile import Reconciliation, Verdict

rec = Reconciliation(precision=1)            # 全局默认读数精度
rec.add_scale("S1", dev_lo=-2, dev_hi=2)     # 秤的允许偏差（可单独给 precision）

ch = rec.chain("BOX-1", tare_id="T1")        # 交接链构建器
ch.weigh("W0", "S1", 20)                     # 空箱称皮重
ch.put_in("A", "ACT-IN-A")                   # 证物入箱
ch.put_in("B", "ACT-IN-B")
ch.weigh("W1", "S1", 100)                    # 封箱毛重
ch.take_out("A", "ACT-OUT-A")                # 复查临时取出
ch.weigh("W2", "S1", 60)
ch.put_in("A", "ACT-BACK-A")
ch.replace_lining("T2", "ACT-RELINE")        # 换内衬 -> 新皮重版本
ch.weigh("W3", "S1", 102)                    # 同一封条号复称

rec.add_item_weighing("IA", "A", "S3", 40)   # 已知单件称重（可给 container）

result = rec.check()                          # 整链自洽性
if not result.feasible:
    c = result.conflict
    c.individually_satisfiable               # 每条记录各自是否都可解释
    c.records                                # 触发冲突的称重记录
    c.actions                                # 被牵连的交接动作
    c.items; c.tares; c.scales               # 涉及的证物/皮重/秤

v = rec.classify_change(["A"], 40)           # 判定一次出入箱的质量变化
v.verdict                                    # Verdict.NECESSARY / POSSIBLE / IMPOSSIBLE
v.delta_min; v.delta_max                     # 该变化的可行值域
```

也可以绕过链构建器，直接按成员展开登记：
`rec.add_weighing(record_id, items, tare_id, scale_id, gross)`；
交接动作可用 `rec.add_action(...)` 单独登记以便冲突报告关联。

主要类型：`Reconciliation`、`BoxChain`、`Verdict`、`CheckResult`、
`ChangeVerdict`、`ConflictReport`、`Scale`、`Action`，以及底层求解器
`IntSolver`（`evidence_reconcile.solver`）。

## 运行方法

```bash
cd <本工作区>
python3 -m unittest discover -s tests -v
```

仅依赖 Python 3.11 标准库，无需安装任何第三方包。

## 验证范围（均经实际执行断言，35 个测试全部通过）

- **正常场景**
  - 同秤复称、未换内衬：出箱单件质量被唯一夹出 → 必然；申报其他值 →
    无法成立（`TestNecessaryChange`）。
  - 两次称重用不同的秤：偏差独立，质量变化只被夹出区间 → 可能；区间
    端点可取、端点外不可取；追加单件称重后转为必然
    （`TestPossibleChange`）。
  - 两箱交错移交、共用同一台秤：移交证物与留存证物质量均被唯一确定
    （`TestInterleavedBoxes`）。
  - 单件称重扣除容器常量（`TestItemWeighingAndValidation`）。
- **边界情况**
  - 读数精度窗口端点：`gross±p/2` 的取舍（91/104 可取，90/105 不可取，
    `TestReadingPrecision`）。
  - 同一批读数：复称沿用同一台秤偏差 → 冲突；改用另一台秤 → 可行，
    直接验证“复称沿用同一台秤偏差”这一输入的语义
    （`TestSameScaleReweigh`）。
  - 空箱（零成员）称量、空约束、单侧约束、重复变量/非法参数拒绝
    （`test_solver.py` 及校验测试）。
- **冲突场景（题面核心）**
  - 复查取出一件、换内衬后同一封条号复称：每条毛重各自可解释、联立
    无解；断言删除极小冲突集恰为 `{W0, W1, W3, W4}`（与冲突无关的
    复查称量 W2 被正确排除），并列出换内衬与证物出入箱等交接动作
    （`TestRelinedResealConflict`）。
  - 记录自相矛盾时 `classify_change` 返回 `feasible=False`、
    `verdict=None` 并附冲突报告。
- **求解器本身**：区间收缩、等式夹界、共享偏差变量对消、不可行判定、
  删除极小冲突集剔除冗余约束（`test_solver.py`）。

## 限制

- 求解器为自研的有界整数区间约束搜索（区间收缩 + 二分分支），完备但
  最坏情况指数级；面向交接链核对的小规模记录设计。
- 冲突集为**删除极小**（1-极小），不保证全局最小；存在多个极小冲突集
  时返回哪一个取决于约束登记顺序。
- 质量变化定义为出入箱证物质量之和；若出入箱与换内衬发生在同一区间，
  皮重差异不计入该变化（皮重由各自的称重记录独立约束）。
