# card-rule-reviewer — 两张透明分享卡的生成规则审查器

> 对应题面：档案室用两张透明分享卡让两位保管员共同读出演练图案；验收方需要一个**生成规则审查器**。
> 对至多 6 个秘密像素与一组允许比较的二值图案，逐项判断**单个保管员观察到的整张卡分布**是否相同；
> 若不同，给出一个观察值及两边的精确概率。两张叠合时，按输入的**套准偏移**与**透明规则**检查
> **公开阈值**能否在每种允许偏移下读回原图。并用“单格边缘分布全相同、共用置换后整卡却有差异”
> 的印刷规则核对审查器的判别力。

本仓库用 **Python 3.11.6 标准库**实现（无第三方依赖、无网络访问），全部概率使用
`fractions.Fraction` 精确有理数，不使用浮点近似做判定。

---

## 1. 形式化语义（实现与测试共同遵循的约定）

- 比特约定：`1 = 不透明黑（墨）`，`0 = 透明`。
- 秘密图案：长度 `N ≤ 6` 的 0/1 序列，按行优先排列；规则给出 `width`（每行像素数），
  `N = width × height`。
- 每个秘密像素在每张卡上展开为 `m` 个微格（`m ≥ 1`，典型 `m = 2`），同一像素的 `m` 个微格
  在印刷栅格中排成一条水平微行；整卡栅格为 `height` 行 × `width·m` 微列。
- **候选表**：每个像素对每种秘密颜色（0 白 / 1 黑）各有一张有限候选表；每个候选
  `Candidate(weight, card_a, card_b)` 给出精确权重（概率，表内权重之和必须**恰好等于 1**，
  接受 `"1/2"`、`[1,2]`、`1`、`Fraction` 等形式）以及该候选下两张卡各自的长度 `m` 微格向量
  （置换前）。
- **随机印刷过程**（对一张规则、一个目标图案）：
  1. 每个像素**独立**按其颜色对应的候选表权重抽取一个候选；
  2. 微格槽位置换：
     - `permutation_mode="shared"`：整批共用**一个**置换 `π`（默认在全部 `m!` 个置换上均匀，
       也可用 `permutations` + `permutation_weights` 给出有限加权置换表），并同时作用于两张卡的
       每个像素块——这会在不同像素之间引入相关；
     - `permutation_mode="independent"`：每个秘密像素独立抽取自己的置换。
- **保管员可见分布**：把该卡所有像素块（置换后）按像素顺序拼接成长度 `N·m` 的**整张卡观察**
  `Observation = tuple[int, ...]`，枚举全部有限随机选择并聚合出
  `dict[Observation, Fraction]`。判定的是**整张卡联合分布**，不是单个微格的边缘分布。
- **分布比对**：对两个图案 X、Y 的同一保管员分布做精确字典相等比较；若不等，选择
  `|P_X(o)-P_Y(o)|` 最大、并列时按观察元组字典序最小的观察作为**见证**，返回该观察的
  比特序列、分块字符串以及两边的精确概率（分子/分母）。同时返回全部差异观察列表与计数。
- **叠合与套准偏移**：`RegistrationOffset(dx, dy, unit)` 表示卡 B 相对卡 A 的平移；
  `unit="microcell"` 时 `(dx,dy)` 为微列/微行位移；`unit="pixel"` 时水平位移换算为
  `dx·m` 个微列（一个秘密像素块宽 `m` 微列），垂直方向一块即一微行。叠合在坐标 `(c,r)`
  处读 A 的 `(c,r)` 与 B 的 `(c-sx, r-sy)`，越界栅格视为透明 `0`。
- **透明规则**：物理透明片用 `transparency="or"`（任一卡为黑则叠合为黑）；另提供
  `"and"` 作为可声明的组合规则。
- **公开阈值** `t`：对原图第 `i` 个像素在 A 的名义 `m` 格窗口内统计叠合黑格数 `k_i`，
  解码为黑当且仅当 `k_i ≥ t`。
- **重建审查是穷尽的**：对每个目标图案、每个输入偏移，枚举规则下所有不同的印刷卡对
  （精确联合分布的支撑），逐一解码并与原图比较；任何失配都产生包含两张完整卡、概率、
  像素下标、期望/解码比特、黑格数与阈值的 `DecodeFailure` 见证。另给出按颜色分组的
  黑格数范围与可行阈值区间 `(max_white_count+1, min_black_count]`。

### 题面要求的关键核对规则（内置夹具）

`card_reviewer.io.mandated_leak_rule()` 构造 `N=2, m=2, shared` 均匀置换
`{id, swap}` 的规则：

| 像素 | 颜色 0 候选 (A,B) | 颜色 1 候选 (A,B) |
|---|---|---|
| 像素 0（两图案中同为白） | `w=1: (10, 01)` | `w=1: (10, 01)` |
| 像素 1（`00` 中为白，`01` 中为黑） | `w=1: (10, 01)` | `w=1: (01, 10)` |

手算的整张卡分布（保管员 A，保管员 B 同构）：

- 图案 `00`：`(10|10)` 概率 `1/2`，`(01|01)` 概率 `1/2`；
- 图案 `01`：`(10|01)` 概率 `1/2`，`(01|10)` 概率 `1/2`。

四个微格位置的边缘 `P(黑)` 在两个图案下**全部等于 `1/2`**，但整张卡分布支撑不相交——
审查器必须判“不同”并给出见证（确定性平局选择 `(0,1,0,1)`：`P(00)=1/2, P(01)=0`）。
把同一组候选表改为 `independent` 置换后，每张卡成为 `{10,01}` 的独立均匀拼接，
两图案分布完全相同——对照测试同时验证了“共用置换”正是差异来源。

另有 `sound_vcs_rule(...)`：标准 (2,2) 可视密码基表（白像素叠合恒为 1 个黑微格、
黑像素恒为 2 个），阈值 `t=2` 在零偏移下对全部 64 个 `N=6` 图案均可读回；
其 `weighted=False, mode="shared"` 变体同时满足“零偏移可读回 + 卡 B 整卡泄漏、
单格边缘全为 1/2”，在 `examples/shared_perm_vcs_request.json` 中端到端复现。

---

## 2. 目录结构

```
workspace/
├── card_reviewer/            # 实现包（仅标准库）
│   ├── __init__.py           # 公开 API 再导出
│   ├── errors.py            # RuleValidationError / RequestValidationError
│   ├── model.py             # Candidate/PixelRule/GenerationRule/Offset/Request + 精确解析
│   ├── distribution.py       # 精确整张卡联合/边缘分布枚举（shared / independent）
│   ├── reconstruction.py     # 叠合几何、阈值解码、穷尽偏移审查与失败见证
│   ├── review.py             # 逐项比对、报告对象、文本报告
│   ├── io.py                 # JSON 请求解析、报告序列化、CLI、内置合成场景
│   └── __main__.py           # python3 -m card_reviewer
├── tests/                    # 61 个 unittest 用例（test_*.py）
│   ├── test_model.py
│   ├── test_distribution.py
│   ├── test_mandated_crosscheck.py   # 题面最后一句的专项核对
│   ├── test_security_review.py
│   ├── test_reconstruction.py
│   ├── test_cli_io.py
│   └── test_boundaries.py
├── examples/                 # 三个可直接运行的 JSON 请求
│   ├── mandated_leak_request.json        # 专项：边缘相同/共用置换整卡不同（仅安全审查）
│   ├── sound_vcs_request.json            # 正常：加权独立 VCS，15 比对 + 16 图案重建，应通过
│   └── shared_perm_vcs_request.json      # 交错：可重建但共用置换使卡 B 泄漏，应拒绝
├── pyproject.toml
├── .gitignore
└── README.md
```

---

## 3. 运行方法

环境：Python 3.11.6（实测 `python3 --version` → `Python 3.11.6`），无需安装任何依赖。
在工作区根目录执行：

```bash
# 题面要求的验收命令
python3 -m unittest discover -s tests -v

# 内置三个合成证据场景（文本摘要；--json 输出完整 JSON）
python3 -m card_reviewer demo
python3 -m card_reviewer demo --json

# 审查一个 JSON 请求（JSON 报告打印到 stdout；--out 写文件）
python3 -m card_reviewer review examples/sound_vcs_request.json
python3 -m card_reviewer review examples/mandated_leak_request.json --text
python3 -m card_reviewer review examples/shared_perm_vcs_request.json --out /tmp/report.json
```

CLI 退出码：`0` = 审查完成且总体验收通过（所有比对分布相同 **且** 所有偏移读回成功）；
`2` = 审查完成但验收不通过（发现分布差异或重建失配）；`1` = 请求/规则输入错误
（错误信息写到 stderr）。

### 实测结果（本机实际执行）

```
$ python3 -m unittest discover -s tests -v
...
----------------------------------------------------------------------
Ran 61 tests in 0.464s

OK
```

`python3 -m card_reviewer demo` 实际输出要点：

- Scenario 1（题面专项规则）：`00 vs 01 -> 不同 ❌`，保管员 A/B 各发现 4 个差异观察；
  见证 `['01','01']`：`P(图案X)=1/2; P(图案Y)=0/1`；总验收“不通过 ❌”。
- Scenario 2（加权独立 sound VCS，N=4，15 个比对）：两个保管员分布全部相同（支撑 16/16）；
  16 个图案在 `(0,0)` 偏移、`t=2` 下全部读回成功；总验收“通过 (安全且可读回) ✅”。
- Scenario 3（sound 基表 + 共用置换）：保管员 A 分布相同（支撑 2/2），保管员 B 发现
  4 个差异、见证 `['01','01','01','01']` 为 `1/2 vs 0`；两个图案零偏移重建全部通过；
  总验收“不通过 ❌”——精确演示“重建正确”与“单保管员分布不可区分”是两个独立判定。

三个 `examples/*.json` 均经 CLI 与 `run_request` 实际运行；`tests/test_cli_io.py` 还以
子进程方式执行 `python3 -m card_reviewer demo` 并断言输出内容与返回码。

---

## 4. 公开 API

所有概率对象均为 `fractions.Fraction`。核心入口：

```python
from card_reviewer import (
    GenerationRule, PixelRule, Candidate, RegistrationOffset, ComparisonItem,
    review_rule, compare_patterns,
    build_card_distribution, build_joint_card_distribution, position_marginals,
    verify_reconstruction, overlay_decode,
    run_request, load_request, report_to_dict, format_report_text,
)
```

### 4.1 构造规则

```python
from fractions import Fraction
from card_reviewer import GenerationRule, PixelRule

rule = GenerationRule(
    pixel_rules=[
        PixelRule({
            0: [{"weight": "1/2", "card_a": [1, 0], "card_b": [1, 0]},
                {"weight": "1/2", "card_a": [0, 1], "card_b": [0, 1]}],
            1: [{"weight": 1, "card_a": [1, 0], "card_b": [0, 1]}],
        }),
        # ... 每个秘密像素一个 PixelRule，总数 N <= 6
    ],
    width=2,                         # 每行秘密像素数；N 必须能被 width 整除
    permutation_mode="shared",       # 或 "independent"
    permutations=[[0, 1], [1, 0]],   # 可选；缺省为全部 m! 个置换
    permutation_weights=["1/2", "1/2"],  # 可选；缺省均匀，权重和必须为 1
    name="my-rule",
)
```

- `Candidate(weight, card_a, card_b)` 也可直接构造；`weight` 接受 `Fraction`/`int`/
  `"1/2"`/`[1,2]` 等精确形式。
- `PixelRule(tables)` 的键为颜色 `0/1`（或 `"0"/"1"`）；每张颜色表权重和必须**精确为 1**，
  所有候选的微格长度必须一致且为 0/1。
- 校验失败抛 `card_reviewer.errors.RuleValidationError`（它是 `ValueError` 子类）。
- `RegistrationOffset(dx, dy, unit="microcell")`，`unit` 为 `"microcell"` 或 `"pixel"`。

### 4.2 整张卡分布与逐项比对

```python
from card_reviewer import build_card_distribution, compare_patterns, position_marginals

dist_a_x = build_card_distribution(rule, (0, 0, 0, 0), custodian="A")
dist_a_y = build_card_distribution(rule, (0, 1, 0, 0), custodian="A")
result = compare_patterns(rule, (0,0,0,0), (0,1,0,0), custodian="A")

result.equal            # bool：两个整张卡分布是否精确相同
result.difference_count # 不同观察的数量
result.witness          # Difference | None（最大概率差、字典序最小的确定性见证）
result.witness.observation      # 例如 (0,1,0,1,0,1,0,1)
result.witness.probability_x   # Fraction(1, 2)
result.witness.probability_y    # Fraction(0, 1)
result.witness.delta            # Fraction(1, 2)
result.differences      # 全部 Difference，按 (-|delta|, observation) 排序

marginals = position_marginals(dist_a_x, total_cells=8)  # 每个微格 P(黑=1)
```

批量审查（推荐入口）：

```python
from card_reviewer import ComparisonItem, review_rule
from card_reviewer import RegistrationOffset

report = review_rule(
    rule,
    comparisons=[
        ComparisonItem((0,0), (0,1), name="flip-pixel-2"),
        ((0,0), (1,1)),                       # 也接受裸二元组
        {"x": "0100", "y": "0000"},           # 也接受映射（字符串/列表/rows 均可）
    ],
    offsets=[RegistrationOffset(0, 0)],       # 重建检查的允许偏移
    threshold=2,                              # 公开阈值：黑格数 >= 2 判黑
    transparency="or",                        # 或 "and"
    images=[(0,0), (0,1), (1,0), (1,1)],      # 重建目标；缺省取比对中出现图案的并集
    custodians=("A", "B"),                    # 逐个保管员评估
    check_reconstruction=True,
    name="acceptance-review",
)

report.security_ok        # 所有比对项、所有保管员分布均相同
report.reconstruction_ok # 所有 图案×偏移 检查均读回原图
report.accepted           # 两者同时成立
for item in report.items:
    item.equal                       # 该比对项对所有受检保管员是否都相同
    item.results["A"].equal
    item.results["B"].witness        # 不同时的见证
print(report.to_dict())              # 纯 JSON 可序列化结构（Fraction -> num/den）
from card_reviewer.review import format_report_text
print(format_report_text(report))    # 中文人读摘要
```

### 4.3 叠合/阈值重建（低层纯函数 + 穷尽验证）

```python
from card_reviewer import overlay_decode, verify_reconstruction

decoded, counts = overlay_decode(
    card_a=(1,0,1,0), card_b=(1,0,0,1),
    width=2, microcells=2,
    offset=RegistrationOffset(0, 0), threshold=2, transparency="or",
)
# decoded == (0, 1)，counts == [1, 2]

recon = verify_reconstruction(
    rule, patterns=[(0,0), (0,1)],
    offsets=[RegistrationOffset(0,0), RegistrationOffset(1,0,"microcell")],
    threshold=2,
)
recon.ok
for check in recon.checks:           # 每个 (图案, 偏移) 一个 ReconstructionCheck
    check.ok
    check.outcomes_checked
    check.failures                   # DecodeFailure 列表（含卡面与精确概率）
    check.feasible_threshold_interval
```

### 4.4 JSON 文件 / CLI 接口

```python
from card_reviewer import load_request, run_request, report_to_dict

request = load_request("examples/sound_vcs_request.json")  # -> ReviewRequest
report = run_request("examples/sound_vcs_request.json")    # 路径或 dict 或 ReviewRequest
payload = report_to_dict(report)                          # 可 json.dumps
```

请求 JSON 顶层字段：

| 字段 | 说明 |
|---|---|
| `rule` | 规则对象：`width`、`permutation_mode`、可选 `permutations`/`permutation_weights`、`pixel_rules`（每项 `{"tables": {"0": [候选...], "1": [候选...]}}`；候选为 `{"weight": "1/2", "card_a": [...], "card_b": [...]}`） |
| `patterns` | 可选图案宇宙，供比对按 `x_index`/`y_index` 引用；图案可写 `"1010"`、`[1,0,1,0]` 或 `{"rows": ["10","01"]}` |
| `comparisons` | 非空列表；每项为 `[x, y]`、`{"x": ..., "y": ...}` 或 `{"x_index": i, "y_index": j}`，可带 `name` |
| `offsets` | `[{"dx":0,"dy":0,"unit":"microcell"}]` 或 `[dx, dy, unit]`；启用重建检查时非空 |
| `threshold` | 整数公开阈值（默认 2） |
| `transparency` | `"or"`（默认）/ `"and"` |
| `images` | 重建目标图案列表；元素可为图案规格、`patterns` 的整数下标或 `{"index": i}`；缺省为比对图案并集 |
| `check_reconstruction` | 默认 `true`；专项安全审查可设 `false`（此时不要求 offsets） |
| `name` | 报告名 |

报告 JSON 中概率统一表示为 `{"numerator": n, "denominator": d}`，观察同时给出
`observation_bits` 与按像素分块的 `observation_blocks`（如 `["01","01"]`）。

---

## 5. 验证范围（本地合成数据，全部为实际执行的断言）

测试命令 `python3 -m unittest discover -s tests -v`：**61 个用例全部通过**（约 0.46 s）。

| 测试文件 | 覆盖内容 |
|---|---|
| `tests/test_model.py` | 精确权重多种写法/非法输入；图案字符串/序列/rows 解析与长度校验；候选权重区间、长度一致、颜色表齐全、权重和严格为 1；跨像素微格数一致；`width` 整除 N；置换合法性与权重和；偏移单位换算 |
| `tests/test_distribution.py` | 题面专项规则的**手算分布逐键相等**（含 `Fraction` 类型与质量归一）；卡 A/卡 B 均泄漏；四个微格边缘全为 `1/2`；同表 `independent` 孪生规则分布相同且均匀；N=1 时两种模式一致；非均匀权重 `1/3,2/3` 的精确传播；N=6 加权独立 sound 规则对全部 64 图案两卡分布均与全白相同（每卡 64 个等概率支撑） |
| `tests/test_mandated_crosscheck.py` | 端到端 `review_rule` 判定共用置换泄漏、见证确定性取值 `(0,1,0,1)=1/2 vs 0`；见证概率与原始分布字典一致；独立孪生通过；三个示例 JSON 的加载/运行/序列化；`shared_perm_vcs_request.json`“重建通过但卡 B 泄漏”；额外 `1/3,2/3` 加权共用置换规则的见证精确值 `5/18 vs 2/9`（已独立手算复核） |
| `tests/test_security_review.py` | 相同图案相等；偏权见证两边概率 `2/3 vs 1/3`；`ComparisonItem`/元组/字典三种比对形式；非法参数；`accepted` 要求安全与重建同时成立；N=6 的 63 个“全白 vs 其余”比对全通过 |
| `tests/test_reconstruction.py` | 叠合几何的手算断言：零偏移 OR 计数 `[1,2]` 与阈值边界 `t=1/2/3`；1 微格移位、1 宏块移位、`pixel` 单位换算等价、垂直移位越界；`and` 规则；sound 加权规则 N=4 全部 16 图案零偏移通过且白/黑计数恒为 1/2、可行阈值区间 `(2,2)`；N=6 全部 64 图案；确定性共用规则零偏移通过；`dx=1 pixel` 错配被检出且见证像素#1 `期望1/解码0/黑格数1/概率1/2`；好坏偏移混合列表；阈值过低（`t=1` 白像素误判黑）与过高（`t=3` 黑像素误判白）均被检出；空偏移报错 |
| `tests/test_cli_io.py` | 三个示例全部解析运行；sound 示例 `accepted=true`；专项示例见证精确分数；缺失/坏 JSON 报错；`x_index/y_index` 引用；`main(["review",...])` 的 JSON 落盘与退出码 0/2；子进程运行 `python3 -m card_reviewer demo` 并断言关键中文输出与返回码；`demo --json` 可解析 |
| `tests/test_boundaries.py` | N=7 被题面边界拒绝、N=6 允许；`m=1` 默认恒等置换与分布；启用重建但缺 offsets 报 `RequestValidationError`；仅安全审查无 offsets 合法；CLI 缺文件返回 1 且 stderr 有 `error:` |

正常场景：标准 (2,2) 可视密码规则（加权候选 + 独立置换）在 N=4/N=6 下对所有图案
分布不可区分且阈值 2 零偏移读回。边界：N=1、N=6、N=7（拒绝）、m=1、阈值 0/1/2/3、
负向/越界偏移、缺失输入、非法权重。交错/相关场景：批次共用置换造成的跨像素整卡相关
（专项规则与 sound 变体）、偏移导致相邻像素块微格交错（手算几何 + 端到端失配见证）、
加权候选与置换两层随机化的组合。

复核依据均为上述真实运行与断言；本环境未联网、未安装任何依赖、未读取任何凭据。

---

## 6. 设计说明与复杂度边界

- 为什么必须枚举**整张卡**：共用置换是一次抽取、作用于所有像素，使各像素块的朝向相关；
  单格边缘（乃至单像素块边缘）可以完全相同而联合分布不同（见第 1 节数值）。因此实现不做
  任何“按格独立”的近似，而是枚举完整随机结果并聚合到整卡观察。
- 精确性：权重、概率、差值全部用 `Fraction`；JSON 输出同时给出分子/分母；测试用
  `Fraction` 相等断言而非浮点容差。
- 枚举规模：`shared` 模式原始结果数为 `(Π_i K_i) · |P|`（`K_i` 为第 i 像素该颜色候选数，
  `|P|` 为置换表大小，默认 `m!`）；`independent` 模式按像素做分布卷积，规模为
  `Π_i |block_support_i|`。题面限定 `N ≤ 6` 且合成候选表很小（测试中 `m ≤ 2`、候选 ≤ 2），
  毫秒级完成全套 61 个测试；若输入巨大候选表或 `m` 很大，枚举时间/内存会相应增长
  （`GenerationRule` 对 `N > 6` 直接拒绝）。
- 独立性假设：不同像素的候选抽取相互独立；置换分布按模式在“整批一个”与“每像素一个”之间
  选择；同一候选对中的卡 A/卡 B 模式联合抽取，叠合审查使用同一候选结果与同一置换实现，
  保证零偏移下两卡块槽位对齐。
- 本工具是**防御性的规则审查器**：只实现题面规定的分布等价判定与阈值读回核查，
  不包含、也不生成任何攻击/利用/规避载荷。

## 7. 复现实验的一行命令

```bash
python3 -m unittest discover -s tests -v && python3 -m card_reviewer demo
```
