# heap_planner — 小堆窄引用搬迁规划器

用 Python 3.11（仅标准库）实现题面描述的小堆搬迁规划：虚拟机把对象引用存成
**相对于某个基区基址的有符号窄偏移**；给定多个可选基区、对象大小与对齐、固定地址
对象和有向引用，规划器为每个对象选定**唯一一个**基区来解释它发出的全部窄引用，
把对象与跳板（trampoline）排布进线性堆，使**总跳板字节数最少**；最后用搬迁后的
字节重建全部引用，按虚拟机的解码路径逐项验证同一对象身份不变。

本仓库全部输入都是本地合成数据，不联网、不访问真实账户/设备、不安装任何依赖。

---

## 1. 语义约定（对题面的可执行解释）

题面是一段自然语言需求，工作区中没有额外规格文件，因此本实现把模型明确固化为
以下约定（测试与 README 都按此约定验收）：

1. **线性堆**：堆是半开字节区间 `[heap_start, heap_start + heap_size)`，所有
   对象与跳板都必须落在区间内。
2. **基区与窄偏移**：每个 `BaseRegion(id, base, bits)` 给出一个绝对基址 `base`
   和窄偏移位宽 `bits ∈ {8,16,32,64}`（必须是 8 的倍数）。窄引用字以二进制补码、
   可配置端序（默认小端）存储；可编码偏移范围为
   `[-2^(bits-1), 2^(bits-1)-1]`，即目标地址必须落在
   `[base - 2^(bits-1), base + 2^(bits-1) - 1]`。
   偏移原点是**基区基址**，与引用槽在源对象内的位置无关（槽位只决定窄字写到
   源对象的哪个字节）。
3. **每对象一个基区**：`base_choices[obj]` 对该对象发出的所有引用生效；规划器
   枚举所有“发出引用的对象”的基区选择，不发引用的对象取第一个基区（其选择不
   影响任何编码）。`check_plan` 会审计同一源对象的每条路由确实使用同一个基区。
4. **对象放置**：每个对象有 `size` 与 2 的幂 `alignment`，起始地址必须是绝对
   对齐地址；对象区间两两不重叠。`fixed_address` 非空的对象被钉在指定地址
   （仍须在堆内、自身对齐、与其他固定对象不重叠）。
5. **直接引用**：若目标对象搬迁后的起始地址相对源对象所选基区的偏移可编码，
   该引用直接存该有符号偏移，零跳板成本。
6. **跳板**：不能直接编码的引用各分配一个**私有跳板单元**
   `TrampolinePolicy(size, alignment, wide_bits, pointer_offset)`：
   - 跳板本身是堆内对齐分配，占用 `size` 字节，与所有对象/其他跳板不重叠；
   - 窄引用改写为“源基区 → 跳板地址”的可编码偏移（跳板地址必须在该源基区
     的窄窗口内）；
   - 跳板单元 `pointer_offset` 处写入一个 `wide_bits` 位无符号宽指针，指向
     目标对象的搬迁后绝对地址；
   - 成本 = 跳板字节数，目标函数为 `Σ trampoline.size`。当前策略所有单元同
     尺寸，故最小化单元数等价于最小化总字节。
7. **身份验证**：`build_relocated_image` 按计划生成整堆字节镜像（写身份 cookie、
   跳板宽指针、全部窄引用字）；`verify_relocation` 只凭镜像字节 + 计划元数据，
   模拟虚拟机走完“读窄字 → 加基址 → （跳板则再读宽指针）→ 地址→对象 id”的
   完整路径，并核对每个对象的身份 cookie。任何一字节被篡改都会使验证失败。

> 说明：题面“有位置和大小成本的跳板”在本模型中体现为——位置（地址）决定窄
> 可达性与可摆放的空隙，大小决定占用堆空间与目标成本；目标函数严格采用题面
> 末句的“总跳板字节最少”。

---

## 2. 目录结构

```
workspace/
├── heap_planner/              # 公开包（纯 Python 标准库）
│   ├── __init__.py            # 公开 API 导出
│   ├── model.py               # 数据模型、错误类型、防御性规格校验
│   ├── codec.py               # 窄/宽编解码、窗口与对齐/重叠几何
│   ├── planner.py             # 精确最优规划器 + 确定性贪心基线
│   ├── verify.py              # 堆镜像重建、字节级身份验证、计划审计
│   └── synthetic.py           # 7 个手工场景 + 随机/紧窗口合成生成器
├── tests/                     # python3 -m unittest discover -s tests
│   ├── test_codec.py          # 编解码端点、溢出、几何
│   ├── test_spec_validation.py# 非法输入的防御性拒绝
│   ├── test_planner_scenarios.py  # 七个场景/边界/交错/确定性/预算
│   ├── test_verify_bytes.py   # 字节重建、往返、篡改检测、计划审计
│   ├── test_optimality_random.py  # 独立暴力 oracle 差分最优性
│   └── test_stress_properties.py  # 中等交错布局与随机 campaign
├── examples/demo.py           # 端到端演示（打印布局与验证结果）
├── verification/              # 实测证据日志
│   ├── unittest_verbose.log   # 62 个测试的完整 -v 输出
│   └── demo_output.txt        # demo 的完整输出
└── README.md
```

---

## 3. 运行方法

环境：Python 3.11.6（3.11+ 即可），**无第三方依赖、无需联网、无需安装**。

在仓库根目录执行题面指定命令：

```bash
python3 -m unittest discover -s tests -v
```

本次实测结果（见 `verification/unittest_verbose.log`）：

```
Ran 62 tests in 0.496s
OK
```

运行端到端演示（规划全部 7 个场景、重建字节并验证身份）：

```bash
python3 examples/demo.py
```

实测输出保存在 `verification/demo_output.txt`，末行为
`All demo scenarios planned, rebuilt and identity-verified.`

仅做语法编译检查：

```bash
python3 -m py_compile heap_planner/*.py tests/*.py examples/demo.py
```

---

## 4. 公开 API

```python
from heap_planner import (
    # 输入模型
    HeapSpec, BaseRegion, ObjectSpec, RefSpec, TrampolinePolicy,
    # 规划
    plan_heap, plan_heap_greedy,
    # 重建与验证
    build_relocated_image, verify_relocation, relocate_and_verify,
    check_plan, assert_plan_valid,
    # 合成数据
    scenario, SCENARIO_NAMES, random_spec, random_tight_spec,
    # 错误
    HeapPlannerError, SpecError, EncodingError, PlanError,
    NoFeasibleLayout, SearchLimit,
)
```

### 最小用法

```python
from heap_planner import (
    HeapSpec, BaseRegion, ObjectSpec, RefSpec, TrampolinePolicy,
    relocate_and_verify,
)

spec = HeapSpec(
    heap_start=0x1000,
    heap_size=0x1000,
    bases=(BaseRegion("cage0", 0x1000, 16),
           BaseRegion("cage1", 0x1800, 16)),
    objects=(
        ObjectSpec("A", 128, alignment=8, identity=b"A", identity_offset=0),
        ObjectSpec("B", 128, alignment=8),
        ObjectSpec("PIN", 16, alignment=16, fixed_address=0x1F00),
    ),
    refs=(
        RefSpec("r1", "A", "B", slot=16),
        RefSpec("r2", "A", "PIN", slot=16),
    ),
    trampoline=TrampolinePolicy(size=8, alignment=8, wide_bits=64),
    endian="little",
)

result = relocate_and_verify(spec)   # 内部 = plan_heap + 建镜像 + 验证
plan = result.plan

plan.optimal              # True（精确搜索证明最优）
plan.trampoline_bytes     # 0（本例两个引用都可直接编码）
plan.object_addresses     # {"A": 0x1000, "B": 0x10c0, "PIN": 0x1f00, ...}
plan.base_choices         # {"A": "cage0", "B": "cage0", "PIN": "cage0", ...}
plan.trampolines          # list[TrampolinePlan]：id/address/size/target/served_refs...
plan.routes               # list[RefRoute]：每条引用的基区、编码偏移、direct/trampoline
plan.to_dict()            # 纯 JSON 友好字典（json.dumps 可用）
result.report.ok          # True：字节级身份验证全部通过
```

也可以分步使用：

```python
plan = plan_heap(spec, max_nodes=1_000_000)   # 精确规划
assert check_plan(spec, plan) == []            # 独立结构/算术审计
image = build_relocated_image(spec, plan)     # bytearray，长度 == heap_size
report = verify_relocation(spec, plan, image)  # 不传 image 则自动重建
assert report.ok
```

### 关键返回结构

- `Plan.object_addresses: dict[obj_id, int]`：每个对象的搬迁起始地址。
- `Plan.base_choices: dict[obj_id, base_id]`：每个对象选定的唯一基区。
- `Plan.trampolines: list[TrampolinePlan]`：跳板 `id, address, size, alignment,
  target, served_refs, pointer_offset, wide_bits`。
- `Plan.routes: list[RefRoute]`：每条引用的 `mode`（`direct`/`trampoline`）、
  `base_id`、`narrow_bits`、`encoded_offset`（实际写入的有符号偏移）、
  `reach_address`（窄字解析到的地址：目标对象或跳板）、`trampoline_id`。
- `VerificationReport.references: list[RefVerification]`：每条引用的
  原始字节 hex、解码偏移、到达地址、宽指针最终地址、解析出的对象 id 与 `ok`。

### 合成场景

`scenario(name)` 返回 7 个确定性场景之一（`SCENARIO_NAMES`）：

| 场景 | 设计要点 | 最优跳板字节 |
|---|---|---:|
| `direct_only` | 双 16 位基区覆盖 4 KiB 堆、固定对象、自引用、多槽位 | 0 |
| `boundary8` | 8 位窗口恰好覆盖堆；端点偏移 `-128`/`+127` | 0 |
| `boundary_conflict` | 端点目标 + 恰好越界 1 字节的固定目标；单基区冲突 | 8（1 单元） |
| `interleaved_gaps` | 3 个固定锚点切出空隙；两个发射者各有不可兼得的固定目标；对象与跳板交错 | 16（2 单元），跳板精确落在 `0x20A0`、`0x2140` |
| `alignment_mix` | 对齐 1/2/4/16/64 + 有向环 | 0 |
| `mixed_widths` | 候选基区位宽 8 与 32；窄槽只能选 8 位基区 | 0 |
| `cycle_and_self` | 三环 + 自引用 | 0 |

`random_spec(rng)` 生成宽窗口微型随机规格；`random_tight_spec(rng)` 生成
8 位窗口只覆盖部分堆、强制跳板权衡的紧窗口规格（均带互不重叠且尺寸合适的槽位）。

---

## 5. 规划算法与最优性

`plan_heap` 是对**有限决策空间的精确穷举 + 安全剪枝**，面向题面所说的“小堆”：

1. **基区赋值**：枚举所有发射引用对象的基区组合（`m^emitters`）。
2. **对象放置 DFS**：每个可动对象的候选域是堆内所有满足对齐、尺寸且不与固定
   对象重叠的起始地址；变量按“被引用约束数多、候选域小”优先（MRV）；候选地址
   按“满足的入边直接可达数”降序、地址升序排列，使首个可行解质量高且结果
   确定。
3. **下界剪枝**：部分布局下，凡目标已定位且落在所选基区窗口外、或未定位目标
   的整个候选域都与窗口不交的引用，必占一个跳板单元；该下界超过当前单元预算
   即剪枝（对“每引用一私有单元”的模型是可靠下界）。
4. **跳板放置 CSP**：叶子处确定所有非直接引用的跳板需求，再用 MRV 回溯把
   单元放进“与对象/其他跳板不重叠且在源基区窄窗口内”的对齐空位。
5. **逐层成本搜索**：按跳板单元数预算 `k = 0,1,2,…` 搜索；第一个找到可行布局
   的最小 `k` 即全局最优（所有单元同尺寸，字节数 = `k * size`）。搜索枚举了
   全部基区赋值与全部对齐放置，剪枝只删除不可能优于预算的分支，因此返回的
   `Plan.optimal is True` 是模型意义下的最优解。

确定性 tie-break：基区按输入顺序、对象按 MRV 顺序、地址升序（评分相同时）、
跳板按需求顺序与候选地址升序；同一规格重复运行 `to_dict()` 完全一致（有测试）。

- `max_nodes`（默认 1,000,000）是搜索节点预算；超限抛出 `SearchLimit`，
  不静默返回次优解。
- `plan_heap_greedy` 是确定性首适配启发式（三种对象顺序取最优、逐对象贪心选
  基区、跳板仍走精确 CSP），返回 `optimal=False`；测试保证它可验证且成本不低于
  精确解，可作为更大规模的快速基线。
- 复杂度关于对象数、基区数、候选对齐地址数指数增长，刻意只服务小堆；实测提交
  测试套件（62 个测试方法，其中包含 8 个 ≤6 对象/≤4 基区/堆 ≤2048/≤14 引用
  的中等交错用例，以及 40+24+60+24 个随机/紧窗口 campaign 实例）全程约 0.5 秒。
  开发期探针中 12 个同类中等紧窗口用例优化后单例最坏约 0.1 秒。

---

## 6. 字节重建与身份验证（核心验收闭环）

`verify_relocation` 不调用规划器的结论，而是像 VM 一样从字节重建引用：

1. 在 `source_addr + slot` 读取 `bits/8` 字节，按端序解码有符号窄偏移；
2. `reached = base.base + offset`；
3. 直接路由：要求 `reached == 目标对象搬迁地址`，且该地址在
   `object_addresses` 反查表中解析到规格里的目标 id；
4. 跳板路由：要求 `reached` 是某个计划跳板地址，再在该单元
   `pointer_offset` 处读取宽指针，要求其等于目标对象搬迁地址并解析到目标 id；
5. 若对象带 `identity` cookie，从搬迁后地址读回并逐字节比对；
6. `check_plan` 另外独立审计：堆边界、对齐、固定地址、对象/跳板两两不重叠、
   路由与规格一致、偏移算术与窗口范围、基区选择一致性、跳板 `served_refs`
   覆盖、成本求和、identity 与引用槽不重叠等。

测试中包含**篡改检测**：翻转窄引用字节、破坏跳板宽指针低字节、改写身份 cookie、
传入错误长度镜像，验证器都必须报告失败并定位到具体引用。

---

## 7. 测试与验证范围（均为本地实测）

执行 `python3 -m unittest discover -s tests -v`：**62 个测试全部通过**
（日志：`verification/unittest_verbose.log`）。覆盖：

- **编解码与几何（14）**：8/16/32 位端点往返、溢出/宽度严格报错、大小端、
  窗口边界 `-128/+127`、对齐、半开区间重叠、空闲槽查找。
- **防御性校验（12）**：空基区/空对象、重复 id、未知引用端点、非法位宽/对齐/
  堆参数、固定地址越界/不对齐、固定对象重叠、同对象同槽重复、cookie 越界、
  跳板策略非法、端序非法等均抛 `SpecError`。
- **场景与规划（约 20）**：7 个场景的最优成本与结构断言；`interleaved_gaps`
  精确断言两个跳板地址 `0x20A0/0x2140` 及交错邻接关系；边界端点偏移；
  每对象单基区；确定性重复运行；`to_dict` JSON 可序列化；贪心可验证且不优于
  精确解；堆过小/槽宽无基区可用 → `NoFeasibleLayout`；`max_nodes=1` →
  `SearchLimit`；无引用规格。
- **字节验证（11）**：镜像长度/填充、每条窄字与路由编码逐字节一致、跳板宽指针
  一致、身份 cookie 落位、报告解码值（`80`/`7f`）、三类篡改必被检出、
  计划审计捕获重叠/固定地址/成本不一致/槽位-cookie 冲突。
- **最优性差分（3 个测试方法，含 67 个随机/命名实例）**：测试文件内用
  `itertools` 另写了一个**不共享搜索代码**的暴力 oracle，枚举全部基区赋值 ×
  全部对齐对象放置 × 全部跳板打包，求最小跳板字节；40 个宽窗口固定种子随机
  规格、24 个紧窗口固定种子规格（其中至少 3 例最优解含跳板）、3 个小型命名
  场景的规划结果必须与 oracle 成本完全相等，且字节验证通过；oracle 判定无解
  时规划器必须抛 `NoFeasibleLayout`。
- **压力/性质（3）**：8 个确定性中等交错规格（4–6 对象、2–4 个 8 位基区、
  堆 1024–2048、8–14 引用）全部 `optimal` 且验证通过；60 个宽窗口随机
  campaign（至少 40 个可行并验证）；24 个紧窗口 campaign（至少 3 个含跳板）。

开发期还做过未纳入仓库命令的额外探针（如实记录）：修复槽位生成前的首轮
60 例差分暴露了“多引用共用同一槽”的测试数据问题（规划器正确拒绝），随后
生成器改为按源分配互不重叠槽位；修复后 120 个宽随机例与 30 个紧随机例与
独立 oracle **零成本不一致**（其中双方都判定无解的例按一致处理）；40 个更大
紧交错探针在优化前总计约 302 秒、单例最坏约 62 秒（暴露出候选域重复排序的
热点），经“按赋值预排序 + 上下文级可达缓存 + 根下界剪枝”优化后，同序列前
12 例总计约 0.28 秒、单例最坏约 0.1 秒，结果与验证不变。

**未覆盖/边界**：不支持超大堆（万级以上对象/候选地址）的实时精确求解——
此时应使用 `plan_heap_greedy` 或调小 `max_nodes`；模型不实现跳板共享/多级
跳板链/引用槽跨对象；不包含任何真实 VM 字节码或外部目标。

---

## 8. 错误类型

| 异常 | 触发条件 |
|---|---|
| `SpecError` | 输入规格结构/取值非法（见第 7 节校验列表） |
| `EncodingError` | 窄/宽值超出指定位宽范围或字节宽度不符 |
| `PlanError` | 计划未通过 `check_plan` 独立审计或镜像写入越界 |
| `NoFeasibleLayout` | 枚举完整个有限决策空间仍无可行排布（堆放不下、槽宽不兼容、跳板无处可放等） |
| `SearchLimit` | 精确搜索超过 `max_nodes` 预算（不返回未证明最优的结果） |

---

## 9. 合规与安全说明

本任务是离线的本地规划/功能测试：代码只处理内存中的整数地址与字节数组，
不发起任何网络请求、不读取凭据、不接触真实账户或设备、不安装依赖；不生成、
不执行任何攻击、漏洞利用或绕过载荷。所谓“防御性判断”限于题面要求的输入
校验、编码范围严格检查、布局一致性审计与字节级验证。所有测试数据均由
`heap_planner.synthetic` 用固定种子本地合成。
