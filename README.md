# mergekit — 约束感知的三向分支合并模块

分析库从同一快照拉出两份可写分支（baseline → left / right）。`mergekit`
实现题面要求的合并模块：

- 行的**稳定编号**（稳定 `rid`，合并身份）与**可改的业务主键**（普通声明列，
  可随分支修改）分开存储；
- 三向合并：单边改动自动带入；两边改到不同列时按列合并；同一列异值、
  或一边删除一边修改时，生成一个**待选项（Conflict）**；
- 对每一种冲突搭配组装**整库候选版本**，同时检查三类全库约束：
  复合唯一键（含业务主键的隐式唯一）、按业务键引用的跨表外键、可空声明；
- 多张表组成的版本队列在**同一版本**上整体判定、整体发布；
- 先回答「是否存在满足全库约束的组合」，再对每个冲突列出**仍能延伸成完整
  可行库的取值**，并给出一组（每个可行组合一组）**样表**；
- 无解时**保留原基线快照**，并返回由实际校验结果计算出的
  **unsat core**：一组互不相容的约束声明与具体改动/待选项及反例证据。

仅使用 Python 3.11 标准库，无第三方依赖、无网络访问。

## 目录结构

```
mergekit/
  model.py        # Schema/TableSchema/ColumnSpec/ForeignKey、Database、快照归一化与记录转换
  merge.py        # 三向合并 -> MergePlan（FixedEntry / ColumnMergeEntry / RowChoiceEntry + Conflict）
  constraints.py  # check_database：NOT NULL / 复合唯一 / 业务键外键，收集全部 Violation
  core.py         # 无解时的最小约束核心（删除法 MUS）+ 全量诊断 + 改动定位
  solver.py       # 枚举冲突搭配、全局校验、可行选项/样表、MergeReport、publish_version
  render.py       # 中文文本报告渲染
  __init__.py     # 公开 API 导出
examples/
  canonical_demo.py   # 可运行的端到端合成演示（题面 2×2 交错例子 + 无解例子）
  demo_output.txt     # 该演示的实际运行输出（证据）
tests/
  canonical_fixture.py     # 共享合成夹具（含题面规定的 2×2 例子）
  test_merge_semantics.py  # 合并规则、边界、删除/插入、输入不可变（12 项）
  test_constraints.py      # 三类约束与 schema 校验（10 项）
  test_canonical_coupling.py # 题面强制的两冲突四搭配只准其一核对（7 项）
  test_unsat_core.py       # 无解保留快照与 unsat core（4 项）
  test_api_io.py           # 公开 API、记录格式、可空边界、多表原子发布、发布助手（7 项）
test_run.log              # 最近一次 `python3 -m unittest discover -s tests -v` 的完整输出
```

## 运行方法

环境：Python 3.11.6（macOS Darwin，实测）。无需安装依赖。

```bash
# 运行全部测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 只跑某个测试模块
python3 -m unittest tests.test_canonical_coupling -v

# 运行本地合成数据端到端演示（不联网、不读凭据）
python3 -I examples/canonical_demo.py
```

最近一次完整测试结果（详见 `test_run.log`）：

```
Ran 40 tests in 0.008s

OK
```

演示脚本退出码为 0，其断言全部通过，完整输出见 `examples/demo_output.txt`。

## 输入数据格式

原生快照是嵌套映射，**外层键即稳定行号**，内层是「业务列 → 值」：

```python
baseline = {
    "department": {
        "D1": {"dcode": "D0", "dname": "Engineering"},  # D1 是稳定 rid；dcode 是可改业务主键
        "D2": {"dcode": "A",  "dname": "Sales"},
    },
    "employee": {
        "E1": {"eno": "E1", "dcode": "D0", "tag": "T", "ename": "Alice"},
    },
}
left  = { ... }   # 从 baseline 拉出的左分支全量表数据（缺失的 rid 视为删除）
right = { ... }   # 右分支
```

也支持扁平记录形式，稳定编号放在保留键 `_rid`（可用 `rid_key` 改名），
经 `database_from_records` 转换后再传入：

```python
from mergekit import database_from_records
snap = database_from_records({"dept": [{"_rid": "stable-1", "dcode": "D1", ...}]})
```

`merge_branches` 同时接受原生映射与 `Database` 实例；所有输入都会被投影到
声明的列并复制到新结构，**调用方输入不会被修改**（有测试断言深比较不变）。

## 声明 Schema

```python
from mergekit import Schema, TableSchema, ColumnSpec, ForeignKey

schema = Schema((
    TableSchema(
        name="department",
        columns=(
            ColumnSpec("dcode", nullable=False),   # 业务主键列
            ColumnSpec("dname", nullable=True),
        ),
        business_key=("dcode",),                    # 可变业务主键；隐式唯一 + 被 FK 引用
    ),
    TableSchema(
        name="employee",
        columns=(
            ColumnSpec("eno", nullable=False),
            ColumnSpec("dcode", nullable=False),   # 指向 department.dcode 的业务键外键
            ColumnSpec("tag", nullable=False),
            ColumnSpec("ename", nullable=True),
        ),
        business_key=("eno",),
        unique_keys=(("dcode", "tag"),),            # 显式复合唯一键
        foreign_keys=(
            ForeignKey(columns=("dcode",),
                       ref_table="department",
                       ref_columns=("dcode",)),     # 必须是父表的业务键/唯一键
        ),
    ),
))
```

Schema 构造时会校验：列/表存在、唯一键与外键列存在、外键目标列被父表
业务键或某个唯一键覆盖，否则抛 `SchemaError`。

约束检查语义：

- **可空声明**：`nullable=False` 的列出现 `None` 即 `not_null:<表>.<列>` 违规；
- **复合唯一键**：检查所有显式 `unique_keys` 与隐式业务主键唯一
  （`unique:<表>(col1,col2)`）；键中含 `None` 时按 SQL 语义不参与唯一比较
  （NOT NULL 由上一类单独报告）；
- **跨表外键**：子表外键值元组必须存在于父表 `ref_columns` 的键集合中
  （`fk:<子表>(cols)-><父表>(ref_cols)`）；外键含 `None` 时按 SQL
  `MATCH SIMPLE` 跳过。一次检查收集**全部**违规而非遇错即停。

## 公开 API

### 主入口

```python
from mergekit import merge_branches, publish_version

report = merge_branches(schema, baseline, left, right)   # 别名 merge_snapshots(...)
db = publish_version(report, combination_index=0)        # 取某组可行搭配的整库版本
```

`merge_branches` 返回 `MergeReport`：

| 成员 | 含义 |
| --- | --- |
| `report.feasible: bool` | 是否存在满足全库约束的冲突组合（题面要求的第一个结论） |
| `report.leaves_examined: int` | 实际枚举的搭配数 |
| `report.conflicts: tuple[Conflict, ...]` | 全部待选项，按表/rid/列确定性排序 |
| `report.conflict_analyses: list[ConflictAnalysis]` | 每个冲突的可行选项分析 |
| `report.viable_values() -> dict[str, list]` | 每个冲突 id → 仍能延伸成完整可行库的取值 |
| `report.feasible_count` / `report.combinations` | 可行搭配数与 `FeasibleCombination` 列表 |
| `report.samples: list[Database]` | 每组可行搭配对应的**完整多表样表** |
| `report.choose_sample(i=0)` / `publish_version(report, i)` | 取一个可发布的整库版本；无解时抛 `ValueError` |
| `report.unsat_core: UnsatCore \| None` | 无解时的最小约束核心 + 全量诊断 + 改动定位 + 反例 |
| `report.retained_snapshot() -> Database` | 无解时返回未改动的基线快照副本 |
| `report.to_dict()` | 可 `json.dumps` 的纯数据报告 |
| `render_report(report) -> str` | 中文文本报告（demo 即使用它） |

`Conflict` 字段：`id`（如 `employee.E1.dcode`）、`table`、`rid`、
`kind`（`column_value` / `delete_vs_update` / `insert_collision`）、
`column`、`options: tuple[Option, ...]`。`Option` 含 `id`
（列冲突为 `"left"`/`"right"`；删除-修改为 `"delete"`/`"update"`；
插入碰撞为 `"left"`/`"right"`）、`source`、`label`、`value`（列取值）、
`deleted`（行级删除选项）、`row_values`（保留的整行）。

`ConflictAnalysis` 提供 `viable_option_ids`、`viable_options`、
`viable_values`（列冲突即单元格值；删除选项为 `None`；保留行选项为行字典）
与 `feasible_combo_count`。

`UnsatCore` 提供：

- `minimal_constraint_core`：删除法求出的**包含极小**约束集合
  （逐项把某约束从强制集合中去掉，若仍无解则永久移除）；
- `constraint_items`：所有在至少一种搭配中被违反的约束诊断项
  （含 `violating_combinations` 与 `in_minimal_core` 标记）；
- `change_items`：把违规行映射回合并条目的具体改动
  （自动带入的单侧边改动带基线值/合并值/来源；冲突带全部可选取值）；
- `evidence`：代表性搭配及其完整 `Violation` 记录；
- `summary`：中文结论串。

### 分层 API（便于复用/二次开发）

```python
from mergekit import (
    build_merge_plan,     # 只做三向合并，得到 MergePlan（确定性事实 + 冲突变量）
    build_candidate,      # 按 assignment {conflict_id: option_id} 组装一个整库 Database
    check_database,       # 对任意 Database 跑全部约束，返回 list[Violation]
    analyze_plan,         # 对 MergePlan 做枚举求解，得到 MergeReport
    enumerate_assignments,# 返回 (可行搭配, 叶子数, 每个搭配的违规记录)
)
```

典型自定义流程：`plan = build_merge_plan(schema, base, left, right)`；
对任意赋值 `db = build_candidate(plan, assignment)`；
`violations = check_database(schema, db)`。

### 记录转换与渲染

```python
from mergekit import database_from_records, records_from_database, render_report
nested = database_from_records({"t": [{"_rid": "r1", "code": "C1"}]})
records = records_from_database(report.choose_sample())
print(render_report(report))
```

## 合并规则（与实现一一对应）

| 情形（按稳定 rid） | 处理 |
| --- | --- |
| 基线无此行，仅一边插入 | 自动带入该边插入行（`left_insert`/`right_insert`） |
| 基线无此行，两边同 rid 插入且内容相同 | 带入一份（`both_inserted_identical`） |
| 基线无此行，两边同 rid 插入但内容不同 | 产生 `insert_collision` 行级待选项（左整行 / 右整行） |
| 两边都未改 | 保留基线行 |
| 仅一边改（含改列） | 自动带入该边整行结果，并逐列记台账 |
| 仅一边删除，另一边未改 | 自动删除（单边删除唯一改动） |
| 两边都删除 | 干净移除 |
| 一边删除、另一边修改 | 产生 `delete_vs_update` 待选项：`delete`（接受删除）/ `update`（保留修改方整行） |
| 两边都修改同一行 | 逐列三向合并：仅一边改的列取该边值；两边改成相同值取该值；两边改成不同值则产生 `column_value` 待选项，两选项为左值/右值；无冲突列全部确定性合并 |

同一行可同时有多个列冲突；每个冲突是独立变量，求解时按笛卡尔积组合。

## 题面规定的 2×2 交错核对（已自动化断言）

夹具 `tests/canonical_fixture.py` 构造两张表：

- `department(dcode` 业务主键, `dname)`：基线 `D1=D0`、`D2=A`；
  左分支把 `D1.dcode` 改成 `A`（与未改动的 `D2=A` 撞业务主键唯一），
  右分支改成 `B`；→ 冲突 **C1** 选项 `{A(左), B(右)}`。
- `employee(eno` 业务主键, `dcode`, `tag`, `ename)`，复合唯一键
  `(dcode, tag)`，外键 `dcode -> department(dcode)`：基线 `E1=(E1,D0,T)`、
  `E2=(E2,A,T)`；左分支把 `E1.dcode` 改成 `A`（与 `E2=(A,T)` 撞复合唯一，
  且指向的 `A` 恰好是 D2），右分支改成 `B`；→ 冲突 **C2** 选项 `{A(左), B(右)}`。

四种搭配的实测审计（`test_canonical_coupling.py::test_all_four_combinations_audited_with_expected_failures`）：

| C1 `department.D1.dcode` | C2 `employee.E1.dcode` | 是否可行 | 实测违规约束 id |
| --- | --- | --- | --- |
| A（左） | A（左） | 否 | `unique:department(dcode)`；`unique:employee(dcode,tag)` |
| A（左） | B（右） | 否 | `unique:department(dcode)`；`fk:employee(dcode)->department(dcode)`（父键集合只剩 `{A}`，`B` 悬空） |
| B（右） | A（左） | 否 | `unique:employee(dcode,tag)`（`E1/E2` 同为 `(A,T)`） |
| **B（右）** | **B（右）** | **是** | 无 |

因此 `report.feasible is True`、`feasible_count == 1`、`leaves_examined == 4`；
每个冲突「仍能延伸成完整可行库的取值」都只有 `["B"]`；唯一样表为
两边取右值的整库（`department: D1=B,D2=A`；`employee: E1=(B,T),E2=(A,T)`）。
该例同时用到了业务主键隐式唯一、显式复合唯一、业务键外键与 NOT NULL 四类检查。

## 无解路径与核心定位（已自动化断言）

- `test_fk_break_locates_constraint_and_change_and_retains_baseline`：
  左分支单边把 `emp.e1.dcode` 从 `D1` 改成不存在的 `D9`，右分支不动 →
  无冲突、唯一搭配即违规；`feasible=False`，最小核心恰为
  `fk:emp(dcode)->dept(dcode)`，`change_items` 定位到
  `change:emp:e1`（基线 `{'dcode':'D1'}` → 合并值 `{'dcode':'D9'}`，
  来源 `left_only_change`）；`retained_snapshot()` 回到基线 `D1`，
  且返回副本与报告内部状态独立。
- `test_two_independent_defects_are_both_diagnosed`：同一单边合并同时造成
  外键悬空（`e1.dcode=D9`）与业务主键重复（`e2.eno=E1` 撞 `e1`）；
  最小核心是其中任一单独约束（单搭配下任一缺陷都足以无解，删除法返回一个
  包含极核心），而 `constraint_items`/`change_items` 完整列出两处缺陷。
- `test_conflicts_present_but_no_combo_works_core_points_at_fixed_notnull`：
  在上述 2×2 例子上再加一个左分支单边把 `employee.E2.badge`（NOT NULL）
  置空的固定改动；四种搭配全部无解，两个冲突的可行取值均为空；最小核心为
  `not_null:employee.badge`，诊断中仍能看到三处交错约束违规，基线快照
  （`badge=B-E2`、`E1.dcode=D0`）被保留。

## 验证范围与诚实声明

已用本地合成数据（`tests/` 与 `examples/`，全部为虚构表名/键值）实际执行：

- `python3 -m unittest discover -s tests -v`：**40 个测试全部通过**
  （Python 3.11.6），覆盖：正常单边带入、异列合并、同值合并、同列异值、
  双方删除、单边删除对方未改、删除/修改冲突及外键裁剪、双向插入与同 rid
  插入碰撞、输入不可变；三类约束的正/反例与 SQL NULL 语义、Schema 校验；
  题面 2×2 交错例子的完整四搭配审计与可行选项/样表断言；三种无解场景的
  unsat core 与基线保留；记录格式往返、`Database` 入参、JSON 序列化、
  NOT NULL 冲突选项裁剪、可空选项放行、多表同版本、`publish_version`
  成功发布与无解拒绝发布。
- `python3 -I examples/canonical_demo.py`：退出码 0，两个场景的内置断言通过，
  输出留存于 `examples/demo_output.txt`；测试详细输出留存于 `test_run.log`。

未做/限制：

- 求解器对冲突搭配做**精确穷举**（每个冲突 2 个选项，复杂度约
  `O(2^k · 校验成本)`），面向分支合并中少量待选项的场景；题面规定的核对
  规模（2 冲突 × 2 选项 = 4 搭配）与全部测试均在此范围。计划/组装/校验
  已分层，若未来冲突数很大，可在 `build_merge_plan` 之上替换为带剪枝的
  CSP 求解器，报告结构无需改变。
- 快照按「全量表导出」语义处理：某表中缺失的稳定 rid 即该边删除了该行；
  不支持增量操作日志/版本向量。
- 值比较使用 Python 原生相等（因此 `True == 1`、`0 == 0.0` 会视为相同）；
  不做列类型强制。
- 本模块只实现题面规定的合并与防御性约束判断，不包含任何网络、凭据或
  攻击/利用相关代码；运行过程不访问外部服务、不安装依赖。
