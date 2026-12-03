# flagcompiler — 多值特性开关编译器

面向配置中心发布前的影响面分析：输入**有序规则、有限枚举属性、数值属性的整数闭区间与缺失值**，每条规则的条件可以引用**别的开关的最终变体**；按“首个匹配规则决定结果”求值，并在两个版本之间精确统计**哪些租户上下文的旧值/新值如何变化**、给出**最小代表输入**，以及**是否新增了实际可达的引用环**。

- 纯 Python 标准库实现，无第三方依赖，目标运行环境 **Python 3.11.6**（3.10+ 亦可）。
- 上下文组合可以超过 **10 亿**：编译器从不枚举上下文，而是按规则中少量分界点做符号分区，用整数权重精确计数。
- 引用环是**惰性**的：只有某个具体上下文（或某个符号单元代表）真正沿调用栈走进环时才报错/计入环；静态存在但不可达的环不算数。
- 提供对**任意具体上下文**解释“走过了哪些规则、每个条件为何成立/不成立、递归引用了哪些开关”的接口与文本/结构化轨迹。

## 运行方法

```bash
# 在仓库根目录（本 README 所在目录）执行
python3 -m unittest discover -s tests -v

# 只跑某个模块
python3 -m unittest tests.test_cycles -v

# 可运行的合成数据端到端演示（打印解释 + 对比报告）
python3 examples/quickstart.py
```

测试只依赖标准库；在隔离模式 `python3 -I -m unittest discover -s tests` 下同样全部通过。

## 目录结构

```
flagcompiler/
  errors.py        # ConfigError / ContextError / NoMatchingRuleError / ReferenceCycleError
  model.py         # AttributeSpec / Rule / FlagSpec / Version 与 dict 解析
  conditions.py   # 条件 AST、dict DSL、fluent 构造器、谓词真值与文本描述
  context.py       # 上下文校验/归一化、最小代表的全序键
  partition.py     # 分界点符号分区：Atom / Cell / 权重 / 代表值
  engine.py        # 首匹配求值器、惰性环检测、EvaluationTrace 解释轨迹与渲染
  analyze.py       # compare_versions / ComparisonReport / 可达环扫描与环 diff
  serialize.py     # Version 与报告的 JSON(dict/文件) 序列化
  __init__.py      # 公开 API 与 FlagCompiler 门面
tests/             # 70 个 unittest 用例（含暴力枚举 oracle 交叉验证）
examples/quickstart.py  # 合成租户场景的可运行演示
```

## 核心语义

### 1. 属性域

```python
AttributeSpec(name, kind, ..., missing_allowed=True)
```

- `kind="enum"`：`values=("free", "pro", "enterprise")`，元组声明顺序即枚举的标准顺序。
- `kind="int"`：`min_value` / `max_value` 定义**整数闭区间** `[min, max]`。
- `missing_allowed=True`（默认）时，域中额外包含缺失值 `None`；区间/枚举成员谓词都不匹配 `None`，只有 `is_missing` 匹配。

一个上下文是 `dict[str, Any]`：每个属性名对应一个枚举字符串、区间内整数或 `None`。缺失的键在允许缺失时自动补 `None`；未知键、越界值、`bool` 冒充整数等都会抛 `ContextError`。

### 2. 有序规则与首匹配

```python
Rule(when=<条件>, variant="premium", name="可选规则名")
FlagSpec(name="dashboard", rules=[...], default="legacy")
Version(name="release-2026-12", attributes=[...], flags=[...], target="dashboard")
```

- 规则按列表顺序求值，**第一个条件为真的规则**决定该开关的变体；其后的规则不会被求值，也不会出现在轨迹里。
- 全部未命中时使用 `default`；没有 `default` 则抛 `NoMatchingRuleError`（批量对比中归类为 `no_match` 结果，不会中断整体分析）。
- `Version(...)` 构造时做配置校验：属性/开关引用必须存在、操作符与属性类型匹配、枚举常量必须在声明集合内、名字唯一。**循环引用图不在配置期报错**——环按上下文惰性触发。

### 3. 条件 DSL

条件可以用 fluent 构造器，也可以用 JSON 风格 dict（二者可混用，dict 可经 `flagcompiler.parse_condition` 解析）：

| 目标 | 操作 | 含义 / 示例 |
| --- | --- | --- |
| 属性 | `between` | 整数闭区间：`{"op":"between","attr":"age","lo":18,"hi":65}` |
| 属性 | `eq` / `ne` | 相等/不等（枚举值或整数） |
| 属性 | `in` | 枚举集合或整数列表：`{"op":"in","attr":"tier","values":["pro","ent"]}` |
| 属性 | `gt/gte/lt/lte` | 数值比较（自动产生分界点） |
| 属性 | `is_missing` / `not_missing` | 缺失值判断 |
| 开关 | `eq` / `ne` / `in` | 引用另一开关的**最终变体**：`{"op":"eq","flag":"plan_variant","value":"enterprise"}` |
| 组合 | `all` / `any` / `not` | 与/或/非；`all`、`any` 按从左到右**短路**，被短路的子节点在轨迹中标记为 `evaluated=False` |
| 常量 | `{"op":"true"}` / `{"op":"false"}` | 也可直接传 `True/False` 或条件列表（列表视为 `all`） |

fluent 等价写法：`attr_between("age", 18, 65)`、`attr_in("tier", ["pro"])`、`attr_is_missing("region")`、`flag_eq("plan_variant", "enterprise")`、`flag_in(...)`、`all_of(...)`、`any_of(...)`、`not_(...)`、`c_true()`。

### 4. 惰性引用环

求值器维护当前开关调用栈。求值 `F` 时若条件引用 `G`，就递归求 `G` 的最终变体；当某个开关在栈上被再次进入时，立即抛 `ReferenceCycleError`，其 `cycle_path` 给出实际走过的链（如 `("a","b","a")`），`cycle` 为去闭合重复的环节点 `("a","b")`。

因此：

- 环的边是静态存在的，但只有**当前上下文走到**那条引用链才报错；前面的规则命中、或 `all` 首子句为假导致引用被短路，都不会触发环。
- 符号分析对每个单元代表跑真实求值并收集环；同一环的不同入口根只做旋转归一化（字典序最小旋转作为环身份）。

## 公开 API

### 构建并求值 / 解释具体上下文

```python
import flagcompiler as fc

attrs = [
    fc.AttributeSpec("plan", "enum", values=("free", "pro", "enterprise")),
    fc.AttributeSpec("seats", "int", min_value=1, max_value=20_000),
]
plan_flag = fc.FlagSpec("plan_variant", [
    fc.Rule(fc.attr_eq("plan", "enterprise"), "enterprise"),
    fc.Rule(fc.attr_eq("plan", "pro"), "pro"),
    fc.Rule(fc.attr_between("seats", 50, 999), "pro"),
], default="free")

dashboard = fc.FlagSpec("dashboard", [
    fc.Rule(fc.all_of(
        fc.attr_between("seats", 1, 500),
        fc.flag_in("plan_variant", ["pro", "enterprise"]),
    ), "new-dashboard"),
    fc.Rule(fc.c_true(), "legacy-dashboard"),
])
version = fc.Version("release-2026-12", attrs, [plan_flag, dashboard],
                     target="dashboard")

# 方式一：门面
compiler = fc.FlagCompiler(version)
trace = compiler.explain("dashboard", {"plan": "pro", "seats": 120})
trace.variant                 # 'new-dashboard'
trace.matched_rule_index      # 0
print(trace.render_text())    # 中文规则树：每条规则命中与否、条件实际值、嵌套引用轨迹
trace.to_dict()               # 结构化、可 json.dumps

# 方式二：函数式
fc.evaluate(version, "dashboard", {"plan": None, "seats": None})
fc.explain(version, "dashboard", {...})

# 也可以直接吃 dict 配置（JSON 风格）
version = fc.version_from_dict({ ... })
fc.dump_version(version, "version.json")
version = fc.load_version("version.json")
```

`EvaluationTrace` 包含 `variant`、`matched_rule_index/name`、`used_default`、`rules: list[RuleTrace]`；每个 `CondTrace` 记录 `kind/ok/label/detail/children/evaluated`，开关谓词节点还带 `reference: EvaluationTrace`（被引用开关的完整轨迹）。

### 比较两个版本

```python
report = fc.compare_versions(old_version, new_version, target="dashboard")
# 或 compiler_old.compare(new_version)

report.total_contexts          # 同一属性宇宙的精确上下文总数（Python 大整数）
report.cells_scanned           # 符号分区单元数（通常远小于上下文总数）
report.label_matrix            # {(old_label, new_label): count}
report.matrix                  # {(Outcome(old), Outcome(new)): count}
report.buckets                 # 每个过渡桶：count / representative / region / changed
report.representatives         # {(old_label, new_label): 最小上下文 dict}
report.witness                 # 全局最小的“发生结果变化”代表输入（无变化时为 None）
report.witness_transition      # 该 witness 对应的 (old, new) Outcome
report.changed_context_count    # 结果发生变化的上下文数（含新出现的环/无匹配）
report.has_new_reachable_cycle # bool：新版本是否新增了可达引用环
report.added_cycles            # list[CycleFinding]（含 cycle、affected_context_count、regions/witness）
report.removed_cycles
report.old_cycles / report.new_cycles
report.render_text()           # 人类可读的对比报告
report.to_dict()               # JSON 安全结构；fc.report_to_json(report, "report.json")
```

标签约定：正常变体直接用变体字符串（如 `"premium"`）；环结果标签为 `"cycle:a->b"`；无匹配为 `"no_match"`。`Outcome` 是可哈希的不可变对象，携带 `kind/value/cycle/cycle_path/error`。

`compare_versions(old, new, target=None, scan_cycles=True)`：`target` 缺省取 `new.target` 再取 `old.target`；两版本同名属性的域必须兼容（kind/枚举值/区间/缺失标志一致），否则 `ConfigError`。分区分界点取**两个版本全部条件**的并集，因此新版本引入的边界只会让单元更细，旧版本结果在细单元上仍然恒定。

### 可达环分析（也可单独使用）

```python
findings = fc.find_reachable_cycles(version)
for key, finding in findings.items():       # key = 旋转归一化的环节点元组
    print(key, finding.affected_context_count)
    for occ in finding.occurrences:         # 每个被走到的符号区域一条
        print(occ.region, occ.witness, occ.weight, occ.path)
```

## 计数与“最小代表输入”的定义

1. **符号分区**：对每个数值属性，收集所有区间/比较常量对应的分界坐标（`between [a,b]` 贡献 `a` 与 `b+1`，比较操作贡献各自的真值切换点），与域边界 `min`、`max+1` 一起排序，切成若干极大整数闭区间；枚举属性按“该属性所有谓词在每个枚举值上的真值签名”分组，同签名的值共用一个原子；缺失值是单独的单值原子。
2. **单元权重**：一个 Cell 是各属性一个原子的笛卡尔积，权重 = 各原子大小之积（区间长度、枚举组大小或 1）。单元内所有基础谓词真值恒定，而求值控制流只依赖这些谓词与递归开关结果，故**整个单元的变体/环/无匹配结果一致**（测试用全枚举 oracle 实证）。
3. **精确计数**：每个 Cell 用其坐标最小代表上下文在两个版本上各跑一次真实求值，把 `weight` 累加到 `(旧结果, 新结果)` 桶。计数为任意精度整数；全部桶之和恒等于属性域大小之积。
4. **最小代表**：上下文按属性声明顺序做字典序比较，单属性序为 `缺失 None < 整数升序 / 枚举声明顺序`。每个桶保存其中序键最小的 Cell 代表；`report.witness` 再在所有变化桶中取全局最小。数值区间原子的代表即区间左端点，枚举组代表即声明顺序中最早的成员。

复杂度：单元数取决于规则中分界点/谓词签名的数量级（题面保证分界点很少），与属性组合总量无关；每次求值为规则数 × 引用深度的常数级遍历。

## 验证范围与实测证据

测试位于 `tests/`，共 **70 个用例**，覆盖正常场景与题面要求的边界、交错、懒环与规模要求。执行：

```
$ python3 -m unittest discover -s tests -v
...
Ran 70 tests in 4.643s

OK
```

（上述结果为本工作区最终代码上实际执行所得；`python3 -I -m unittest discover -s tests` 隔离模式同样 `Ran 70 tests ... OK`。）

| 测试文件 | 用例数 | 验证内容 |
| --- | --- | --- |
| `tests/test_boundaries.py` | 19 | 闭区间端点 `17/18/65/66` 与域端点、缺失值不匹配区间、枚举成员/缺失、首匹配与规则重排、default/无匹配、上下文校验、配置校验、dict DSL 端到端、`all/any` 短路与跳过标记 |
| `tests/test_partition_counts.py` | 10 | 分区权重覆盖全域、数值原子边界、多区间交错切分、枚举签名分组、缺失原子；**符号矩阵与小域全枚举 oracle 逐桶一致**；每桶代表确为桶内最小；**1,010,000,000 组合（10^7 年龄 × 101 枚举）手算矩阵精确吻合且仅 8 个单元**；`10^30` 权重任意精度 |
| `tests/test_references.py` | 6 | 开关链 `top→middle→base` 最终变体、`eq/ne/in`、合取/析取中的引用、同一开关被多条规则引用、嵌套轨迹与 JSON、中文渲染 |
| `tests/test_cycles.py` | 13 | 直接自环与双开关环的路径/类型/上下文；环只在守卫区域内触发、区域外短路安全；可达环扫描的 witness/区域/计数；**环扫描与全枚举逐环计数一致**（三种守卫区间）；旧版静态不可达环不报；对比新增可达环的布尔信号、矩阵环桶计数与 witness；同版本对比无新环；新增但不可达的静态环不报警；可关闭环扫描 |
| `tests/test_compare.py` | 9 | 边界 `5→6` 移动的手算矩阵与最小 witness、同版本对比、互斥规则重排函数等价但解释路径不同、**两属性缺失值交错（12 上下文）的完整交叉表与字典序最小 witness**、target 缺省/显式、门面对比与文本/JSON、`count_for`、schema 冲突拒绝、`no_match` 作为报告结果类别 |
| `tests/test_explain.py` | 5 | 门面/函数入口一致、轨迹只含实际走过的规则、失败条件携带嵌套引用轨迹、渲染文本关键行、结构化契约与 JSON、未知开关报错 |
| `tests/test_serialize.py` | 3 | 富 DSL（between/in/比较/all/any/not/flag 引用）dict 往返后决策一致、JSON 文件读写、报告写文件、非法配置抛 `ConfigError` |
| `tests/test_integration.py` | 5 | 复刻 `examples/quickstart.py` 的集成场景（两属性+缺失、派生开关、边界移动、新增自环）：**80,004 个上下文全枚举与符号矩阵逐桶完全一致**、环计数与 oracle 一致（12）、解释正确、demo 脚本子进程退出码 0 |

额外的独立复核（非测试套件内）：对 `examples/quickstart.py` 的两个版本用 `tests/_support.py` 的暴力枚举器核对，7 个 `(old,new)` 桶计数与 `compare_versions` 输出**完全相等**，新版可达环 `("dashboard",)` 影响 12 个上下文与全枚举一致，旧版无环。

合成数据均为本地构造（租户等级、座位数、年龄区间等），不涉及任何网络访问、真实凭据或外部目标。

## 设计取舍与限制

- 对比要求两个版本共享同一上下文属性宇宙；同名属性域不一致会显式报错（新版本新增属性时，合并宇宙中每个引擎只接收自身 schema 的键，旧版本结果与新属性无关）。
- 环按“实际走到”语义处理：对比矩阵中命中环的目标上下文以 `cycle:<环>` 桶参与精确计数，同时 `has_new_reachable_cycle` 与 `added_cycles` 给出发布门禁所需的环 diff；若希望环直接使对比失败，可对报告中 `new_cycles` 非空自行判断，或直接调用 `Engine.explain` 让 `ReferenceCycleError` 抛出。
- 符号分区的单元数随规则中不同分界点/谓词签名增长；题面“分界点很少”正是该方案的适用前提。枚举属性即使有成百上千个值，也按签名分组，单元数不随枚举基数线性膨胀。
- 本实现只做题面规定的编译、计数、解释与防御性环判断，不包含任何攻击/利用载荷。
