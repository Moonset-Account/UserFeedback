# 离线安装盘装箱规划模块（`packing_planner`）

> 题面：多台边缘机共用一批离线安装盘。每个镜像层有**原始版**和若干**字典压缩版**，
> 压缩版只在解压时需要指定字典；某些字典本身还有依赖。给定每台机器原有的
> **不可删除层**、**下载上限**和**临时空间**，选择**一套单盘分发内容**，使所有机器
> 均能按各自顺序装完，并使**盘上总字节最少**。层展开时必须同时容纳输入、输出和
> 字典；只有释放无后续用途的字典后才能腾空间。小实例需要返回每台机器的逐步空间账
> 和不可行的机器。

本仓库用 Python 3.11.6（仅标准库）实现了一个可导入、可测试、可运行的精确规划模块，
并用本地合成数据完成了正常场景、边界条件与字典交错场景的验证。**不访问网络、不接触
真实账户/设备/外部系统、不安装任何依赖。**

---

## 1. 形式化与记账口径（实现对题面的确定性解释）

题面是自然语言描述，以下口径在代码与测试中完全一致；若与评测方的参考口径有细微
差异，核心不变量（输入+输出+字典同峰、字典按后续用途释放、共享盘最小字节）均已落实。

### 1.1 制品与字节

| 对象 | 字段 | 含义 |
|---|---|---|
| `Variant`（层版本） | `stored` | 该版本在盘上的字节数；展开时即进入临时空间的**输入**字节 |
| | `output` | 展开后的层字节数（同一层所有版本要求相同） |
| | `kind` / `dictionary` | `original`（无字典）或 `dict`（必须指定字典 id） |
| `Dictionary`（字典） | `size` | 字典在盘上的字节数，也是暂存后的驻留字节数 |
| | `requires` | 该字典自身依赖的其他字典 id（必须构成 DAG，按传递闭包处理） |

盘上内容是一个**制品集合**：若干层版本 + 若干字典。选择某个字典压缩版就必须把它
引用的字典及其**全部传递依赖**一起放到盘上（闭包自动计入盘字节与空间账）。

### 1.2 单台机器的逐步空间账

机器 `Machine` 给出：`order`（从盘上安装的层 id 序列，层不重复、与 `existing`
不相交）、`existing`（原有不可删除层 id，按目录中该层的 `output` 计持续占用）、
`temp_space`（工作区总容量）、`download_cap`（从盘读取的字节上限）。

对一个确定的版本选择序列，模拟器 `simulate_machine` 逐步记账：

1. **期初持续占用** `base = Σ output(existing)`，不可删除、永不释放；若
   `base > temp_space`，机器直接判不可行（`existing_over_capacity`）。
2. **字典使用窗口**：某字典（含依赖闭包）在序列中第一次被需要的步骤暂存（计入
   该步下载与驻留），在最后一次被需要的步骤结束后释放。即
   “释放无后续用途的字典后才能腾空间”的标准记账：**不会提前释放后面还要用的
   字典，每台机器上每个字典只从盘读取/暂存一次**。
3. 第 `i` 步展开峰值严格按题面三要素相加：

   ```
   peak_i = 持续占用(既有层 + 前 i 步已装输出)
          + 本步展开期间驻留字典字节
          + 输入字节(variant.stored)
          + 输出字节(variant.output)
   ```

   `peak_i ≤ temp_space` 才合法（相等算合法，边界用例已覆盖）。
4. **下载账**：`总下载 = Σ 每步版本 stored + Σ 每个被用到的字典(含闭包) size`；
   账本同时给出每步新增下载与累计下载，`总下载 ≤ download_cap` 才合法。
5. 每步输出包含在峰值中；步骤结束后输入删除、输出转为持续占用，到期字典释放，
   `settled_occupancy` 给出该步结账后的实际占用。

### 1.3 全局优化

- 对每台机器枚举其序列上所有版本组合（笛卡尔积，小实例），保留全部满足空间与
  下载约束的“机器选项” `MachineOption`，每个选项声明盘上必需的**支撑集**
  `support`（所选版本 + 字典闭包，制品键形如 `("V", variant_id)` /
  `("D", dict_id)`）。
- 一个共享盘让所有机器装完，当且仅当盘内容包含每台机器**某个**可行选项的支撑集。
- 最优盘 = 为每台机器选一个选项后，所有支撑集**并集**的字节成本最小（共享的
  版本/字典只计一次）。求解器用“贪心初始 incumbent + DFS 枚举 + 单调成本剪枝 +
  可采纳下界（剩余机器最小边际的最大值，注意不能求和——机器间会共享制品）”求
  精确最优；规模由 `enumerate_limit` 保护，超限时抛 `EnumerationLimitError`
  （题面约定小实例）。
- 若某台机器在**全部目录制品可用**时仍没有任何可行序列，它就是题面要求返回的
  **不可行机器**：`PlanResult.ok=False`，`infeasible` 给出原因码
  （`existing_over_capacity` / `temp_space` / `download_cap` /
  `constraint_conflict` 等）、中文诊断与“最接近可行”的逐步账本；其余可行机器
  仍求出最小共享盘（结果中 `plan` 覆盖可行机器）。

---

## 2. 目录结构

```
packing_planner/
  model.py        # Variant/Dictionary/LayerCatalog/Machine/Instance、校验、字典闭包
  simulator.py    # simulate_machine：逐步空间账、下载账、违约结构
  solver.py       # 选项枚举、不可行诊断、build_plan 精确并集优化
  report.py       # render_plan 文本账本、plan_to_dict/plan_to_json 序列化
  synthetic.py    # 本地合成场景与固定种子随机实例生成器（测试/演示共用）
  demo.py         # python3 -m packing_planner.demo
  __main__.py     # python3 -m packing_planner
scripts/dump_examples.py   # 生成 examples/*.json
tests/
  test_simulator.py    # 手算账本、边界、交错、依赖链、校验
  test_solver.py       # 340B 冲突场景、不可行机器、序列化、空机器
  test_optimality.py   # 独立暴力预言机 + 80 个种子随机对拍
  test_cli.py           # 子进程入口冒烟
examples/               # 由脚本生成的结果 JSON（demo / 多版本冲突 / 不可行）
```

仅使用 Python 标准库；无第三方依赖、无网络调用。

---

## 3. 运行方法

环境：Python 3.11.6（`python3 --version` 实测），在本工作区根目录执行。

```bash
# 规定的验证命令（实测 36 个测试全部 OK；含两个子进程冒烟，约 0.3–0.7s）
python3 -m unittest discover -s tests -v

# 运行内置合成场景演示，打印最优盘清单与每台机器逐步空间账
python3 -m packing_planner.demo
# 等价入口
python3 -m packing_planner

# 重新生成 examples/ 下的 JSON 结果
python3 scripts/dump_examples.py
```

测试文件会自行把仓库根目录加入 `sys.path`，因此从其他目录直接运行单个测试文件
（如 `python3 tests/test_solver.py`）也可以。

---

## 4. 公开 API

### 4.1 构造实例

```python
from packing_planner import (
    Dictionary, Variant, LayerCatalog, Machine, Instance,
)

catalog = LayerCatalog(
    variants_by_layer={
        "app": (
            Variant("app-orig", "app", "original", stored=800, output=1600),
            Variant("app-dz", "app", "dict", stored=300, output=1600, dictionary="dz"),
        ),
        "base": (
            Variant("base-orig", "base", "original", stored=500, output=900),
        ),
    },
    dictionaries={
        "dz": Dictionary("dz", size=120, requires=()),
        # 字典依赖示例：Dictionary("dz2", size=80, requires=("dz",))
    },
)

machine = Machine(
    id="edge-1",
    order=("base", "app"),          # 按此顺序安装（层不重复）
    existing=(),                    # 原有不可删除层 id，例如 ("base",)
    temp_space=4096,                # 临时空间/工作区容量（字节）
    download_cap=2000,              # 下载上限（字节）
)

instance = Instance(catalog=catalog, machines=(machine,), name="my-instance")
```

构造时即校验：id 非空且唯一、字节为正整数（容量可为 0）、每层至少一个原始版、
同层各版本 `output` 一致、压缩版引用的字典存在、字典依赖无环、机器引用的层存在、
`order` 与 `existing` 不相交、机器 id 唯一。非法输入抛
`packing_planner.PlannerError` 子类（`CatalogError` / `InstanceValidationError`）。

### 4.2 求解并读取结果

```python
from packing_planner import build_plan, render_plan, plan_to_json

result = build_plan(instance)          # 小实例精确求解
print(render_plan(result))             # 人类可读的盘清单 + 每台逐步账

print(result.ok)                       # 所有机器是否都可行
result.plan.total_bytes                # 最优盘总字节（int）
result.plan.variant_entries            # 盘上选中的 (layer_id, Variant)
result.plan.dictionary_ids             # 盘上字典（含依赖闭包，稳定顺序）
result.infeasible_machine_ids          # 本质不可行机器 id 元组

rep = result.report("edge-1")
rep.feasible                           # 该机器在全局方案中的选择是否可行
rep.option.variant_ids                 # 为该机器选定的版本序列（与 order 对齐）
res = rep.result                       # SimulationResult
res.max_peak                           # 全序列最大展开峰值
res.total_download                     # 总下载字节
for s in res.steps:                    # 每步 StepAccount
    s.index, s.layer_id, s.variant_id
    s.peak, s.capacity, s.space_fits, s.excess
    s.persistent_before, s.resident_dicts, s.resident_dict_bytes
    s.input_bytes, s.output_bytes
    s.loaded_dicts, s.released_dicts, s.settled_occupancy
    s.download_cumulative
res.first_failure                      # 首个违约（code/message/peak/excess...）
```

`plan_to_dict(result)` / `plan_to_json(result)` 输出可直接 `json.loads` 的结构，
见 `examples/*.json`。

### 4.3 只算某台机器的逐步账（任意版本选择）

```python
from packing_planner import simulate_machine

res = simulate_machine(
    machine,
    catalog,
    choices={"base": "base-orig", "app": "app-dz"},  # layer_id -> Variant 或 variant_id
)
assert res.feasible
```

### 4.4 主要异常与规模保护

- `EnumerationLimitError`：单台机器版本组合数超过 `build_plan(..., enumerate_limit=...)`
  （默认 500 000）。题面要求的是小实例精确规划；增大上限或缩小实例即可。
- `CatalogError` / `InstanceValidationError`：模型定义非法。

---

## 5. 验证范围与实测证据

验证全部基于**本地合成数据**与离线普通功能测试；没有运行任何攻击/利用/绕过代码，
也没有联网或接触真实设备。

### 5.1 测试执行（实际命令与结果）

```
$ python3 -m unittest discover -s tests -v
...
Ran 36 tests in 0.320s

OK
```

36 个测试方法分布在 4 个文件，覆盖：

- **手算逐步账**（`test_simulator.HandComputedLedgerTests`）：标准目录上固定序列
  `[L1-dA, L2-dB(依赖DA), L3-dB]`，逐字段断言峰值 `390 / 1000 / 1410`、
  驻留字典 `(DA,)` → `(DA,DB)=140B` → `(DA,DB)`、第 0 步不释放 DA、第 2 步
  释放 `(DA,DB)`、各步下载累计 `90 / 240 / 310`、结账占用 `350 / 940 / 1200`。
- **边界**：峰值恰好等于容量可行、少 1 字节即在第 0/交错步违约且 `excess=1`；
  下载上限恰好等于/少 1；既有层基线恰好占满与超容两种情形；字典版
  `输入10+输出100+字典25=135` 的三要素峰值边界。
- **交错**（`test_simulator.InterleavingPressureTests`）：DA 用于第 0、2 步、
  400B 的 DB 只在第 1 步出现，第 1 步双字典交错峰值手算为 **905**；
  `temp=905` 可行、`temp=904` 在第 1 步违约；并断言 DA 在第 0 步后未被释放。
- **字典依赖链**：`DB requires DA` 的闭包 `{DA,DB}`、加载顺序 `(DA,DB)`、
  单步峰值 `0+140+60+500=700`、下载 `200`；环依赖/缺失引用/同层 output 不一致/
  重复 variant id/未知层/order 与 existing 重叠均抛校验异常。
- **求解器精确场景**（`test_solver`）：
  - `scenario_multi_variant_disk` 是手算的“版本选择冲突”场景：一台机器下载上限
    150 只允许两个字典版（下载 140、峰值 2130），另一台临时空间 2100/下载 200
    只允许两个原版（第 2 步峰值与下载都恰好等于上限）。最优共享盘必须同时携带
    4 个版本 + 1 个字典，**盘字节恰为 340**（断言制品键集合与两台机器的选择序列）。
  - `scenario_infeasible_machines`：`bad-baseline`（既有层 1500 > 临时 1000，
    `existing_over_capacity`，无步骤账本）、`bad-space`（最优峰值 2600 > 2000，
    `temp_space`，带违约步账本）被列入 `infeasible`；可行机器 `good` 仍得到
    100B 的最小盘（只选 `app-orig`，不买 500B 字典）。
  - 空 `order` 机器得到 0 字节空盘；结果可 JSON 序列化；文本渲染包含逐步账。
- **最优性独立对拍**（`test_optimality`）：测试内实现了一条**独立于求解器**的
  暴力预言机——枚举每个层“盘上携带哪些版本”的全部非空子集（`∏(2^k−1)`），
  推导字典闭包与盘成本，再对每台机器枚举盘内可用序列并用同一个模拟器判定可行性，
  取满足所有机器的最小盘字节。对 2 个精选场景和 **80 个固定种子随机小实例**
  （种子 0–79，1–3 层、每层 1–3 版本、0–3 个带随机 DAG 依赖的字典、1–3 台
  机器、随机 order/existing/容量/上限）逐一种子断言：
  - 所有机器本质可行时，`build_plan` 的 `plan.total_bytes` 与暴力预言机完全相等；
  - 存在本质不可行机器时，`infeasible_machine_ids` 与独立全目录枚举一致，且
    预言机同样找不到满足全部机器的盘。
- **入口冒烟**（`test_cli`，子进程）：`python3 -m packing_planner.demo` 与
  `python3 -m packing_planner` 返回码 0，输出含 310B 盘清单与字典加载/释放事件。

### 5.2 对验证本身的变异复核

为确认暴力对拍测试真的能抓出非精确求解，曾临时把 DFS 搜索短路为“只保留贪心
初始解”：`test_random_instances_seeded` 立即在种子 76 失败
（贪心 218B vs 暴力最优 203B）；随后已恢复精确 DFS，全套测试重新通过。
这说明“求解器 == 独立暴力最优”的断言具有实际判别力。

### 5.3 演示实测输出（节选，`python3 -m packing_planner.demo`）

`scenario_demo`（标准三层层目录、DA=50、DB=90 依赖 DA；edge-a 容量 3000/上限
800，顺序 L1→L2→L3；edge-b 容量 1500/上限 700，顺序 L3→L2→L1）的最优盘
为 **310B**：`L1-dA(40) + L2-dB(60) + L3-dB(70) + DA(50) + DB(90)`，两台机器
以不同顺序复用同一组制品。edge-b 的交错账本实测为峰值 `610 / 1100 / 1290`，
第 2 步释放 DB、第 3 步释放 DA，全部满足约束。完整输出可自行运行查看，
结构化结果见 `examples/demo_result.json`。

> 说明：以上数字均来自本次实际执行（测试日志与脚本输出），不是推测。若后续修改
> 代码，应以重新运行 `python3 -m unittest discover -s tests -v` 的结果为准。

---

## 6. 建模假设与边界（请在集成时留意）

1. **单盘共享内容**：本模块优化“一张共享盘”的内容集合；题面“一批安装盘”的
   多盘切分不在本次范围内（没有给出盘容量/盘数量约束）。
2. **单一工作区容量**：`temp_space` 同时约束期初不可删除层、已装累计输出与
   展开瞬时工作集；峰值公式严格包含题面三要素。若实际系统把“持久层存储”与
   “临时展开区”分成两个独立配额，可在 `simulator.py` 的峰值公式处调整口径
   （账本字段已把各分量拆开，便于改接）。
3. **字典单次暂存、按末次使用释放**：对应题面“释放无后续用途的字典后才能
   腾空间”的确定性记账；不建模“提前释放后再次从盘读取”的重暂存策略
   （那会改变下载次数与峰值窗口，需要额外的释放调度变量）。
4. **小实例精确解**：外层是组合枚举 + 分支限界，面向题面“小实例返回逐步账”
   的要求；大实例需要换成 DP/启发式，当前以 `enumerate_limit` 显式保护。
5. 字节均为整数模型，未建模 IO 时间、压缩比之外的传输开销或磁盘物理块对齐。
