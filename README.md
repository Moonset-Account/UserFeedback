# eink_clear —— 电子纸涉密阅览器清屏策略模块

面向“涉密阅览器交接给下一位使用者”的场景：电子纸看似全白，翻页却可能显出
上一份文件的残影。本模块把题面抽象为一个**确定性有限状态策略问题**，用纯
Python 标准库实现：

1. 输入若干种可能的整屏初态（屏幕 ≤ 3 个电极组，每组 ≤ 6 个余电状态，
   每状态有颜色读数与确定转移表）；
2. 求**总耗时最短**的同一串擦屏指令，使交接时各组全白，且此后任意连续使用
   公开翻页键时，逐组看到的颜色都与原初态无关；
3. 有限状态空间内穷尽搜索，**无解可判定**；
4. 对一串**已经采用**的擦屏动作，若交接后仍能区分两种初态，返回这两种初态
   与**最短公开按键序列**。

题面验收结论由本模块实测复现：

- 单组面板 `甲白 / 乙白 / 黑`（甲白、乙白同读“白”）；`快擦` 耗时 1
  （两白不变，黑→乙白），`深刷` 耗时 3（一律→甲白）；唯一翻页键令
  甲白不变、乙白与黑→黑。
- 单次 `快擦` 后按一次 `翻页` 即暴露甲白/乙白差异；
- 安全交接的最低耗时为 **3**，最优序列为 **`深刷`**。

---

## 目录结构

```
workspace/
├── eink_clear/                 # 策略模块（仅依赖 Python 标准库）
│   ├── __init__.py             # 公开 API 导出
│   ├── model.py                # 数据模型、规格校验、dict/JSON 装载、动作串解析
│   ├── automata.py             # 颜色可观察等价划分、最短区分键词 BFS、颜色轨迹
│   ├── planner.py              # 加权 Dijkstra 求最优擦屏序列 + 独立复核
│   ├── diagnose.py             # 已采用擦屏串的可区分性诊断
│   ├── scenarios.py            # 题面验收面板工厂
│   └── __main__.py             # `python3 -m eink_clear` 命令行
├── examples/
│   └── acceptance_spec.json    # 题面验收场景的 JSON 规格（可直接喂给 CLI）
├── tests/
│   ├── helpers.py              # 测试专用独立枚举/预言机（非 test_*，不被收集）
│   ├── synthetic.py            # 本地合成规格：边界、无解、加权、多组交错、随机
│   ├── test_acceptance.py      # 题面验收逐字断言 + JSON 示例 + 代价下界枚举
│   ├── test_planner.py         # 规划器：正常/边界/无解/加权/交错/规模/校验
│   ├── test_diagnose.py        # 诊断：1 次/2 次/0 次按键、指定初态对、预言机对拍
│   ├── test_properties.py      # 固定种子随机规格：求解器↔暴力、诊断↔BFS 对拍
│   └── test_cli.py            # 子进程端到端 CLI 测试
└── README.md
```

## 运行方法

环境：**Python 3.11.6**（开发与实测版本），无需安装任何第三方依赖。

```bash
# 1) 运行全部验收测试（题面指定命令，在仓库根目录执行）
python3 -m unittest discover -s tests -v

# 2) 运行内置题面验收演示（打印最优序列、复核与快擦诊断）
python3 -m eink_clear

# 3) 对自定义 JSON 规格求最优擦屏序列（JSON 输出）
python3 -m eink_clear examples/acceptance_spec.json

# 4) 诊断一串已采用的擦屏动作（动作可用逗号/空格/箭头分隔，或直接拼接）
python3 -m eink_clear examples/acceptance_spec.json --diagnose "快擦"
```

最近一次在本机 Python 3.11.6 上的实测结果：

```
$ python3 -m unittest discover -s tests -v
...
Ran 31 tests in 0.448s

OK
```

`python3 -I -m unittest discover -s tests`（隔离模式）同样为
`Ran 31 tests in 0.366s — OK`。31 个测试方法内部还包含大量 `subTest`
断言（例如 24 个随机种子的求解器对拍、16 个种子 × 3 个已采用动作串的
诊断对拍、代价上界内全词枚举等）。

---

## 公开 API

所有核心类型与函数均从 `eink_clear` 顶层导出：

```python
import eink_clear as ec

problem = ec.acceptance_problem()          # 题面验收面板

# 1) 求最短耗时安全擦屏序列
result = ec.find_clearance(problem)
result.ok          # True
result.actions     # ("深刷",)
result.cost        # 3
result.explored_nodes / result.reachable_nodes
result.reason      # 中文说明

# 2) 独立复核任意擦屏序列（逐初态、逐组模拟）
report = ec.evaluate_sequence(problem, ("深刷",))
report.safe                 # True
report.cost                 # 3
report.final_states         # (("甲白",), ("甲白",))
report.white_ok             # (True,)
report.equivalent_ok        # (True,)
ec.is_safe_sequence(problem, ("快擦",))   # False

# 3) 诊断已采用的擦屏串
d = ec.diagnose(problem, ("快擦",))
d.initial_a, d.initial_b   # (("甲白",), ("乙白",))
d.keys                      # ("翻页",)
d.key_count                 # 1
d.trace_a, d.trace_b        # ("白","白") vs ("白","黑")

# 指定两个 initial_states 下标做诊断
ec.distinguish_initial_pair(problem, ("快擦",), 0, 1)

# 4) 从 dict/JSON 装载规格
problem = ec.problem_from_dict(spec_dict)
ec.parse_action_sequence("快擦, 深刷", problem)   # ("快擦", "深刷")

# 自动机工具
ec.equivalence_map(group, problem.page_keys)   # 状态 -> 颜色等价类编号
ec.shortest_key_word(group, keys, "乙白", "甲白")
ec.color_trace(group, keys, start_state)
```

### 数据模型

- `EraseCommand(name: str, cost: int)`：广播指令；`cost` 必须是正整数。
  指令对三组同时生效，总耗时按指令计一次（不按组倍增）——与题面
  “快擦耗时 1、深刷耗时 3，安全最低耗时 3”一致。
- `GroupSpec(name, states, colors, erase, page, white_color="白")`：
  - `states`：组内全部状态 ID（题面 ≤ 6，唯一非空字符串）；
  - `colors`：`状态 -> 颜色读数`，覆盖全部状态；不同状态可同色
    （甲白/乙白都为 `"白"`）；
  - `erase`：`指令名 -> (状态 -> 后继)` 的全函数转移表；
  - `page`：`公开键名 -> (状态 -> 后继)` 的全函数转移表；
  - `white_color`：交接要求的白色读数记号，必须出现在 `colors` 的值中
    （合成测试也使用 `"white"` 等记号，证明白色记号可配置）。
- `PanelProblem(groups, initial_states, commands, page_keys)`：
  - `groups`：1–3 个 `GroupSpec`；
  - `initial_states`：所列可能整屏初态，每个是长度等于组数的状态元组；
  - `commands`：共享擦屏指令字母表；
  - `page_keys`：公开翻页键字母表（可为空，表示没有任何按键；此时
    等价判据退化为“当前颜色相同”）。
- 规格不合法（缺转移表、目标状态不存在、初态分量越界、耗时非正等）抛
  `eink_clear.SpecError`。

### `ClearanceResult`

| 字段 | 含义 |
| --- | --- |
| `ok` | 是否存在满足条件的序列 |
| `actions` | 最优指令名元组；无解为 `()`；初态本身已安全时为 `()` 且 `cost=0`（合法最优） |
| `cost` | 最优总耗时；无解为 `None` |
| `explored_nodes` | Dijkstra 实际弹出检查的节点数 |
| `reachable_nodes` | 距离表中出现的全部可达节点数 |
| `reason` | 中文结论/无解说明 |

### `Distinction`

| 字段 | 含义 |
| --- | --- |
| `initial_a / initial_b` | 输入中列出的两种整屏初态 |
| `group_name / group_index` | 首次出现颜色差异的电极组 |
| `post_state_a / post_state_b` | 两初态经给定擦屏串后在该组的终态 |
| `keys` | 最短公开按键序列（交接当下已异色时为 `()`） |
| `trace_a / trace_b` | 含交接当下的逐键颜色轨迹，长度 `len(keys)+1`，末项首次分叉 |
| `key_count` / `first_diff_step()` | 按键数 / 首次差异发生在第几步 |

## 输入规格 schema（dict / JSON）

```json
{
  "white_color": "白",
  "page_keys": ["翻页"],
  "commands": [
    {"name": "快擦", "cost": 1},
    {"name": "深刷", "cost": 3}
  ],
  "groups": [
    {
      "name": "验收单组面板",
      "states": ["甲白", "乙白", "黑"],
      "colors": {"甲白": "白", "乙白": "白", "黑": "黑"},
      "white_color": "白",
      "erase": {
        "快擦": {"甲白": "甲白", "乙白": "乙白", "黑": "乙白"},
        "深刷": {"甲白": "甲白", "乙白": "甲白", "黑": "甲白"}
      },
      "page": {
        "翻页": {"甲白": "甲白", "乙白": "黑", "黑": "黑"}
      }
    }
  ],
  "initial_states": [["甲白"], ["乙白"]]
}
```

完整可运行示例见 `examples/acceptance_spec.json`。

## 算法与正确性要点

1. **颜色可观察等价**（`automata.equivalence_map`）：把每个组视为以颜色为
   输出、公开键为输入的 Moore 机，用分区求精求最粗等价划分：初始按颜色
   分块，反复按 `(当前块, 各公开键后继所在块)` 签名细分，直到划分稳定。
   两状态同块 ⇔ 任意公开键序列下颜色轨迹完全一致。验收面板上甲白、乙白
   虽同色，但翻页后分别到甲白（白）与黑（黑），故属于不同等价类。
2. **安全判据**：擦屏词 `w` 后，对每个组 `g`，所有候选初态的终态集合
   `R_g(w)` 必须 (a) 颜色全为 `white_color`；(b) 全部落在同一个等价类。
   (a)+(b) 正是“交接全白且此后逐组颜色与原初态无关”的充要条件。
3. **最优擦屏序列**（`planner.find_clearance`）：搜索节点为
   `(frozenset(R_0(w)), ..., frozenset(R_{G-1}(w)))`；同一指令对所有组
   同步作用，边权为指令正整数耗时。在该有限图上跑加权 Dijkstra，首个
   弹出的目标节点即总耗时最短解；堆耗尽即证明无解。题面规模下节点上界
   `∏_g 2^{n_g} ≤ 64³ = 262144`。求解结果还会经 `evaluate_sequence`
   独立复核（保留每种整屏初态的具体轨迹）。
4. **诊断**（`diagnose`）：先把给定擦屏词施加到每种整屏初态；再对每个组、
   每对实际出现的组内终态，在有序状态对乘积自动机上 BFS 求首个颜色不同
   的键词（按 `page_keys` 顺序展开，同长确定性）；最后在所有组/初态对中
   取按键数最小者，并把组内终态映射回输入列表中的两种整屏初态。
   `tests/helpers.py` 另有一个在**整屏颜色向量对**上做多源 BFS 的独立
   预言机，用于对拍诊断长度。

## 测试与验证范围

所有验证均在本机用**本地合成数据**与题面验收面板完成，未访问网络、未连接
真实硬件、未安装依赖。

| 测试文件 | 覆盖内容 |
| --- | --- |
| `tests/test_acceptance.py` | 逐字核对题面转移表/耗时/初态；断言最优为 `("深刷",)`、`cost=3`；枚举 `cost≤2` 全部词及 0–7 次快擦均不安全；深刷后 0–4 次翻页轨迹全白；`快擦` 诊断返回甲白/乙白 + `("翻页",)` + 轨迹 `(白,白)/(白,黑)`；深刷及 `快擦+深刷` 等不可区分；JSON 示例与工厂一致 |
| `tests/test_planner.py` | 空序列最优（互换等价白，cost 0）；单态面板；**无解判定**（唯一恒等指令，可达节点仅 1 个，暴力 cap=6 无安全词）；**加权取舍**（廉价两步 `u→v` cost2 精确优于 `deep` cost5，暴力确认唯一最优）；**两组顺序交错**（G1 需 `xy` 链、G2 需 `yx` 链，共享最优 `xyx`/`yxy` cost3，暴力枚举确认最优词集合，`xy`/`yx` 均失败）；**3 组×6 状态×4 指令×2 键**上限规模 30s 内完成且结果复核通过、与 cap=4 暴力最优一致；规格校验与动作串解析 |
| `tests/test_diagnose.py` | **两次按键才分叉**的链（断言 `("p","p")` 与轨迹 `white/white/black` vs `white/white/white`，并枚举长度 0–1 所有键词确认无更短区分）；交接当下已异色返回空键序列；多组交错规格上 6 个已采用词的诊断长度与独立整屏向量 BFS 完全一致，并枚举所有短于返回长度的键词确认全局最短；返回初态确为所列整屏初态；`distinguish_initial_pair` 指定对/同下标/越界 |
| `tests/test_properties.py` | 24 个固定种子随机规格（1–3 组、2–6 态、1–3 指令、1–2 键，含 cost=4 全归白 reset）：求解器代价 == cap=4 独立暴力最小代价，计划通过复核且诊断为不可区分；16 种子 × 3 随机已采用动作串：诊断按键数 == 整屏向量 BFS 预言机长度，且返回键词实测造成颜色差异 |
| `tests/test_cli.py` | 子进程真实执行 `python3 -m eink_clear`（无参数演示含“序列: 深刷 / 总耗时: 3 / ('翻页',)”）、JSON 文件求解、`--diagnose 快擦` 与 `--diagnose 深刷`（不可区分） |

测试辅助 `tests/helpers.py` 提供：按代价上界枚举全部擦屏词的 DFS、
独立暴力最小安全代价、按长度枚举键词、以及诊断的整屏向量 BFS 预言机。
`tests/synthetic.py` 提供上述全部合成规格与可复现随机生成器。

## 边界与语义约定

- **空擦屏序列**是合法答案：若所列初态在不擦除时已全白且翻页行为等价，
  `find_clearance` 返回 `actions=()`、`cost=0`。
- 诊断中的“最短公开按键序列”按**按键次数**最短（BFS 长度）；空序列表示
  交接当下颜色已经不同。若业务上键也有耗时，可在规格中扩展键代价后把
  BFS 换成 Dijkstra（当前题面只为擦屏动作给出耗时）。
- 同长最优词/同长区分词可能不止一个；模块按指令/键的声明顺序与确定性
  堆序号返回其中一个，最优**值**（耗时/按键数）不受平局影响，测试用暴力
  枚举校验最优值与可行集合。
- 模块只实现题面规定的防御性状态判定与策略求解，不包含任何攻击、利用或
  规避载荷；所有“区分”仅用于判断清屏是否安全。

## 验证局限（如实说明）

- 证据来自上述自动化测试的实际执行与断言（最终全绿：31 个测试方法，
  含上百个子断言/枚举对拍）；开发过程中测试侧随机生成器曾因“要求的不同
  初态数超过状态组合总数”而死循环，已修复为按笛卡尔积上限抽样，并由
  `test_properties.py` 的 24 个种子（含此前触发问题的种子）持续覆盖。
- 未在真实电子纸硬件上验证颜色/残影物理特性与指令实际耗时；模型假设
  转移表确定、耗时为输入给定的正整数、颜色读数即判定依据。
- 未进行联网、凭据读取或第三方依赖安装；运行环境仅使用 Python 标准库。
