# 配置中心发布预检与精确求值模块

面向线程池、积压容量、排队时间等联合配置的发布前预检工具。它接收配置版本、
服务共享布尔开关、带量纲线性等式、区间限制以及各服务读取参数的单位，枚举每个
开关组合，在**精确有理数运算**下区分每个组合的 `unique` / `infeasible` /
`multiple`，并按服务实际读取的参数和可达开关组合决定是否放行。

题面没有预先规定文件路径或函数签名，因此本工作区提供一套完整、可直接运行的
Python 3.11 标准库实现与 `unittest` 测试。包名是 `config_preflight`，不依赖
第三方包。

## 快速运行

环境要求：Python 3.11.6（代码使用 `fractions.Fraction` 做精确运算，Python 3.11
即可）。

```bash
# 运行全部测试（题目指定命令）
python3 -m unittest discover -s tests -v

# 运行本地合成场景验收脚本
python3 scripts/validate_scenarios.py

# 用示例 JSON 运行命令行预检
python3 -m config_preflight --spec examples/normal_release.json
python3 -m config_preflight --spec examples/internal_sum.json
python3 -m config_preflight --spec examples/switch_interleaving.json
```

CLI 退出码：

- `0`：所有声明服务在其可达组合中均通过读取唯一性闸门；
- `3`：规格可解析，但预检发现不可行或读取参数不唯一；
- `1`：JSON/文件/规格校验错误。

也可以把报告写入文件：

```bash
python3 -m config_preflight --spec examples/normal_release.json \
  --output /path/to/report.json
```

## 公开 API

### 高层入口

```python
from config_preflight import preflight

report = preflight(spec_dict)
print(report.version)
print(report.approved)
print(report.combination_status_counts)
print(report.to_json(indent=2))
```

`preflight(spec, *, max_switch_combinations=None)` 接受普通 `dict` 或
`ConfigSpec`，返回 `PreflightReport`。Python 对象中的有理数值是
`fractions.Fraction`；调用 `to_dict()` / `to_json()` 时会序列化为精确字符串
（例如 `"3/2"`、`"101"`），不会引入浮点误差。

也可以使用别名：

```python
from config_preflight import evaluate_config
report = evaluate_config(spec_dict)
```

### 主要对象

- `ConfigSpec.from_dict(data)`：解析并校验规格；参数超过 8 个、未知参数、单位
  量纲冲突、重复约束 ID 等会抛出 `SpecError`。
- `PreflightReport`：
  - `approved`：最终放行结论；
  - `combination_count`、`combination_status_counts`；
  - `combinations`：每个开关组合一份 `CombinationReport`；
  - `services`：每个服务一份 `ServiceReport`；
  - `blockers`：跨服务汇总的阻断项；
  - `warnings`：例如没有声明服务、某个非唯一组合不被任何服务可达。
- `CombinationReport`：
  - `index`、`switches`；
  - `status`：`unique` / `infeasible` / `multiple`；
  - `parameter_status`：每个参数在该组合可行集中的投影状态；
  - `unique_values`：唯一确定参数的精确值（Python API 中为 `Fraction`）；
  - `projections`：每个参数的精确可行区间和端点严格性；
  - `witnesses`：非唯一参数的两组完整可行赋值；
  - `unsat_core`：不可行时的包含极小约束小集。
- `ServiceReport`：
  - `ok`；
  - `reachable_combinations`；
  - `evaluations`：每个可达组合中各读取参数的规范值和服务单位值；
  - `blockers`。
- `UnitRegistry`、`parse_rational`：精确单位换算和有理数解析。
- `ConfigPreflightError`、`SpecError`、`UnitError`：公开异常类型。
- 底层精确求解器：`config_preflight.solver`（Fourier–Motzkin）与
  `config_preflight.boxed_solver`（等式 RREF + 箱区间顶点枚举/FM 回退）。

## 输入规格 Schema

顶层字段：

```json
{
  "version": "release-2026-12-02",
  "switches": ["fast_path", "strict_limits"],
  "units": {
    "my_tick": {"dimension": "duration", "factor": "1/8", "aliases": ["tick"]}
  },
  "parameters": {
    "pool_size": {"unit": "thread", "description": "线程池大小"},
    "queue_delay": {"unit": "ms"}
  },
  "equations": [],
  "ranges": [],
  "services": {}
}
```

### 开关

- `switches` 可以是字符串列表，也可以是开关名到元数据的映射。
- 引擎按声明顺序枚举 `2^m` 个布尔赋值，每个组合恰好评估一次。
- 没有开关时只有一个空赋值组合。
- `max_switch_combinations` 可作为可选防御上限；题目只硬性限制参数最多 8 个。

### 单位与量纲

内置精确单位包括：

- 时间：`ns/us/ms/s/min/h/day` 及常见全称；
- 计数：`count/item/items/thread/threads/worker/connection/request/task` 等；
- 无量纲：`1/unit/ratio/fraction/percent/%/permille`。

换算因子全部是 `Fraction`。例如 `1500 ms -> 3/2 s`，`1 min -> 60000 ms`。
不同量纲不能相加或换算，例如 `ms` 与 `thread` 会抛出 `UnitError`。自定义单位
必须给出 `dimension` 和相对于该量纲基准单位的有理 `factor`。

求解前会把区间端点、等式偏移和服务读取单位全部换算到每个量纲的规范基准单位
（时间为秒，计数为 `count`）。

### 线性等式

推荐使用“目标参数定义”形式，正好对应绝对设定和有理线性组合加偏移：

```json
{
  "id": "backlog-definition",
  "target": "backlog_capacity",
  "terms": [
    {"parameter": "pool_size", "coefficient": "3/2"}
  ],
  "offset": {"value": 5, "unit": "item"},
  "when": {"fast_path": true}
}
```

它表示：

```text
backlog_capacity = (3/2) * pool_size + 5 item
```

绝对设定就是没有 `terms`：

```json
{"id": "pool-abs", "target": "pool_size", "offset": {"value": 64, "unit": "thread"}}
```

也支持直接等式：

```json
{
  "id": "sum-ten",
  "coeffs": {"x": 1, "y": 1},
  "rhs": {"value": 10, "unit": "count"}
}
```

`coefficient`、`value` 可以是整数、分数字符串（`"3/7"`）、小数字符串或 JSON
数字。普通 JSON 浮点会按最短十进制文本解析为精确分数，避免 `0.1` 变成二进制
噪声。等式可以形成环；求解器不依赖定义顺序或无环依赖图，RREF/消元能处理循环
引用，只要联合系统有唯一可行解就会放行。

### 区间限制

```json
{
  "id": "queue-bounds",
  "parameter": "queue_delay",
  "min": {"value": 100, "unit": "ms"},
  "max": {"value": 10, "unit": "s"},
  "inclusive": true,
  "min_inclusive": true,
  "max_inclusive": true,
  "when": {"strict_limits": true}
}
```

`min/max` 也接受 `[value, unit]`、`"500 ms"` 字符串或裸有理数（裸数按参数
声明单位解释）。支持单侧区间和排除端点的严格区间。`min > max` 不会在解析阶段
偷偷修正，而会作为不可行组合进入报告并给出约束小集。

### 条件谓词

等式、区间和服务可达性都支持 `when` / `reachable_when`：

- 普通映射表示合取：`{"a": true, "b": false}`；
- 嵌套节点：`{"all": [...]}`、`{"any": [...]}`、`{"not": {...}}`；
- 安全布尔表达式：`"a and (not b or c)"`。表达式只允许声明过的开关名和布尔
  运算，不执行任意 Python 代码。

服务还可以用 `reachable` 显式列出可达的开关赋值列表。未声明可达条件时，服务
可达全部开关组合。

### 服务读取单位

```json
{
  "queue-service-seconds": {
    "reads": {"queue_delay": "s"},
    "reachable_when": {"region": false}
  }
}
```

`reads` 中每个参数的读取单位必须与参数量纲一致。报告同时给出规范基准值
`canonical_value` 和换算到服务单位后的 `read_value`。

## 判定算法与放行规则

1. **解析与限界**：校验版本、参数数量（≤ 8）、引用、单位量纲、约束 ID。
2. **精确单位换算**：所有数量转为有理规范单位。
3. **枚举开关组合**：每个布尔组合生成一次；按谓词选出该组合活跃的等式和区间。
4. **精确求解**：
   - 等式用 Gauss–Jordan RREF 化为仿射自由变量形式；
   - 完整、闭合的有限箱区间走最多 8 维的顶点枚举，组合数上限为
     `C(16,8)=12870`，适合题目的 8 参数限制；
   - 单侧/无界/严格区间走精确 Fourier–Motzkin 投影与回溯构造；
   - 所有运算均为 `Fraction`，没有浮点求解器。
5. **区分全局状态和投影状态**：
   - 整个约束系统不可行 → `infeasible`；
   - 所有参数在可行集中都只有一个值 → `unique`；
   - 否则全局为 `multiple`；
   - 但每个参数还会单独计算投影区间。内部参数可自由变化、公开和由它们唯一
     确定时，公开参数仍为 `unique`。
6. **服务闸门**：对每个服务，只检查它读取的参数在该服务**可达**的每个组合中
   是否都唯一且组合可行。只有所有服务通过时 `approved=true`。未被任何服务读取
   的内部自由度不会单独阻止发布。
7. **证据生成**：
   - 不可行时用删除法在精确可行性预言机上提取包含极小不可行约束子集
     （MUS），报告返回约束 ID、归一化等式/区间和谓词；
   - 多解时为非唯一参数构造两组完整可行赋值，并在报告中列出差异参数和对应
     有理数值；顶点路径直接返回两个不同极值顶点，FM 路径返回满足严格边界的
     内部/投影值。

## 目录结构

```text
config_preflight/
  units.py            # 精确单位注册表与换算
  predicates.py       # 开关条件与安全布尔表达式
  errors.py           # 公开异常
  model.py            # dict/JSON 规格解析与校验
  solver.py           # 通用有理线性约束 FM 求解、投影、见证构造
  boxed_solver.py     # 等式+箱区间领域求解器（RREF/顶点/FM 回退）
  preflight.py        # 开关枚举、组合评估、服务闸门、MUS 提取
  report.py           # 报告数据结构与 JSON 序列化
  cli.py              # 命令行入口
  io.py               # JSON 文件加载
examples/
  normal_release.json       # 正常线程池/积压/排队时间联合配置
  internal_sum.json         # 两个内部参数变化、公开和固定为 120
  switch_interleaving.json   # 四组合交错、唯一/多解/不可行
scripts/
  validate_scenarios.py      # 本地合成场景验收脚本
tests/
  test_units.py
  test_predicates.py
  test_solver.py
  test_boxed_solver.py
  test_preflight.py
  test_property.py
  test_cli.py
```

## 已执行的验证范围与证据

以下结果均来自当前工作区实际执行，而不是静态推断。

### 全量单元测试

在 Python 3.11.6 下执行题目指定命令：

```bash
python3 -m unittest discover -s tests -v
```

实际结果：

```text
Ran 35 tests in 13.800s

OK
```

覆盖内容包括：

- 时间/计数/百分比/自定义单位的精确换算、量纲冲突和有理数解析；
- 循环有理方程唯一解（`a=9/5, b=2/5`）、矛盾循环方程、零宽区间把零空间
  钉成唯一解、严格开区间见证、固定值赋值；
- RREF + 顶点路径的端点见证、矛盾箱区间、严格边界 FM 回退、箱式循环方程；
- 谓词合取/嵌套/安全表达式及未知开关、危险表达式拒绝；
- 正常联合配置端到端放行，断言 `pool=64`、`backlog=101`、`queue_delay=3/2 s`，
  服务分别读到 `"3/2"` 秒和 `"1500"` 毫秒；
- 两个开关四个组合按顺序得到
  `["multiple", "unique", "infeasible", "infeasible"]`；
- 额外的单位×开关交错用例使用 `1 s` 与 `1500 ms` 两种等式偏移、
  `100 ms`/`2 s` 基础区间和 `1200 ms` 条件上限，验证换算先于组合分类：
  前三个组合分别得到 `1000 ms`、`1000 ms`、`3/2 s`，最后一个组合因
  `1500 ms > 1200 ms` 不可行，核心为旧版等式与 `tight-max-1200ms`；
- 不可行组合的包含极小核心恰为 `base-x-one` 与 `override-x-two-if-a`，并验证
  删除核心中任一项后恢复可行；
- 冗余约束不会进入 MUS；
- 多解读取参数返回两组满足 `x+y=10` 且 `x` 值不同的完整见证；
- 题面特别要求的内部两参数自由变化、`public_sum=internal_a+internal_b=120`
  版本：公开服务放行，报告中全局状态为 `multiple`、`public_sum` 为 `unique`，
  两组内部见证的公开和均为 `"120"` 且内部值确实不同；内部调试服务读取
  `internal_a` 时被阻断并带见证；
- 服务 `reachable_when` 过滤组合；只到达唯一组合的服务通过，到达不可行组合的
  服务被阻断；
- 恰好 8 个参数可接受，9 个参数抛出 `SpecError`；
- CLI 正常示例输出 JSON 且退出码 0；阻断规格写报告文件且退出码 3；
  `python -m config_preflight` 模块入口可运行；
- `test_property.py` 使用固定随机种子 `0..159` 生成 160 个最多 8 变量的
  等式+闭合区间系统，先用已知可行点校验生成数据，再断言分类、唯一值与已知
  可行值一致、多解见证的两组赋值满足全部等式和区间。

### 合成场景脚本

```bash
python3 scripts/validate_scenarios.py
```

实际输出末尾为：

```text
ALL LOCAL SCENARIO CHECKS PASSED
```

脚本共执行 21 项 `PASS` 断言，覆盖精确单位、正常场景、内部和投影、开关交错、
MUS ID 和两组不同见证。

### 验证边界说明

- 所有测试数据均为本地合成数据；没有访问网络、真实配置中心、凭据或外部服务。
- 实现只包含题面要求的配置校验、求解和发布判定；谓词表达式解析器不执行任意
  代码，也没有生成或运行任何攻击/利用载荷。
- 随机属性测试验证了求解器在大量本地合成线性系统上的赋值正确性和分类一致性；
  它不是形式化证明，但关键路径均有实际断言和执行结果。
- 若后续输入包含任意非线性约束、超过 8 个参数或极多开关组合，应先扩展 schema
  与枚举/求解策略；当前实现的硬限制是参数 ≤ 8，开关组合数量由调用方机器资源
  和可选 `max_switch_combinations` 控制。
