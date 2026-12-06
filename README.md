# 电子存证 · 栏流与脚注归属比对模块

面向电子存证场景的离线比对模块：输入签认前文本的**各栏有序文本块**、
**可能的跨页续接边**、**注号锚点与脚注片段**，以及每项签认声明
**实际引用的注释**，判断是否存在一套共同的**栏流**与**脚注归属**，
使每一项签认声明都能由物理块**逐字还原**；同一物理块只允许归属一次。
对所有可行解释中归属唯一的声明给出确定落点；对仍有分歧的声明给出
**两种可核对的不同落点**，每个落点都带可点击复核的**页号 + 栏号 +
框号 + 块 id** 链接与完整证据链。

- 语言：Python 3.11.6（仅使用标准库，无第三方依赖、无网络访问）
- 测试：`python3 -m unittest discover -s tests -v`，当前 **53 个测试全部通过**
- 所有验证数据均为脚本内构造的**虚构合成数据**，不接触真实账户、设备或外部系统

---

## 1. 题面概念到实现的映射

| 题面要素 | 本模块实体 / 规则 |
| --- | --- |
| 各栏有序文本块 | `Block(id, page, column, box, text, order)`；栏内顺序由 `columns[].block_ids` 显式给定，或缺省时按 `(page, column)` 分组后按 `order`/录入顺序 |
| 签认的每项声明 | `Declaration(id, text, references)`；`text` 是必须**逐字**（精确、区分大小写与标点）还原的签认原文；`references` 是原文实际引用的规范注释 id 多重集合 |
| 可能的跨页续接边 | `Edge(id, source, target, kind)`，`kind="body"` 连接正文块（栏流），`kind="footnote"` 连接脚注片段（脚注续页）。边是**候选**，求解器只选用能构成合法流的边集 |
| 注号锚点 | `Anchor(id, block_id, label, marker?, offset?)`；`label` 是该栏印刷注号（如 `"1"`、`"①"`），命名空间为 `(page, column, label)` |
| 脚注片段 | `FootnoteFragment(id, note_id, page, column, box, text, label?)`；带 `label` 的片段是链首，经 footnote 边枚举成候选脚注链（可跨页、可分叉为多种续接解释） |
| 同页不同栏注号重新编号 | 锚点只与**同页同栏且注号相同**的脚注链首匹配（`ComparisonOptions.require_same_column_namespace=True` 默认）。第 1 栏的 `[1]` 与第 2 栏的 `[1]` 归属不同注释 |
| 脚注续到下一页 | footnote 边把链首与续接片段串成链；链的全部片段、边、文本都进入归属证据 |
| 一套共同的栏流 | 所有声明选中的正文边取并集后必须满足：每个物理块出边 ≤1、入边 ≤1、无有向环；块序列内相邻步要么是栏内紧邻，要么由候选边连接 |
| 同一物理块只可归属一次 | 回溯搜索维护已占用正文块集合，跨声明块重叠的组合直接剪枝；脚注物理片段也不得被两条不同脚注链共用（同一条链被多个锚点/声明引用除外） |
| 逐字还原 | 声明文本必须等于其归属块文本的精确拼接 `''.join(block.text)`，不做归一化、不做模糊匹配；前缀受限 DFS 枚举所有块序列候选 |
| 实际引用注释约束 | 一个块序列内全部锚点解析出的 `note_id` 多重集合必须与 `Declaration.references` 完全相等；文本能匹配但注释对不上的候选被排除 |
| 归属确定 / 两种不同落点 | 穷尽枚举全部可行全局解释，按声明的**完整块序列归属签名**分组：仅 1 组 → `determined`；≥2 组 → `ambiguous`，确定性挑选两个主落点 `(页,栏,框)` 不同的候选（若仅续接框不同则取前两个完整归属），各附点击链接与核对项 |

> 说明：题面是需求速写，上述匹配粒度（块级整体归属、精确拼接、
> 同栏命名空间、`references` 为规范注释 id）是本模块采用的形式化
> 解释；这些选择在测试与示例中均有对应断言。若真实存证数据的
> 注号/注释编码方式不同，只需调整输入 JSON 与 `footnotes.chains_for_anchor`
> 的匹配规则，求解器与报告层不变。

## 2. 目录结构

```
workspace/
├── README.md                         # 本文件
├── validation_test_run.log           # 最近一次规定命令的完整输出（53 tests OK）
├── evidence_compare/                 # 可导入的 Python 包（纯标准库）
│   ├── __init__.py                   # 公开 API 导出
│   ├── model.py                      # 数据模型、JSON 解析、结构校验、Locator 链接
│   ├── footnotes.py                  # 脚注链枚举、锚点-链匹配（栏命名空间）
│   ├── matcher.py                    # 块序列枚举 + CSP 回溯求解 + 分类 + 诊断
│   ├── render.py                     # Markdown / 自包含 HTML / JSON 报告
│   ├── factory.py                    # 合成场景构造器与 6 个内置场景
│   └── cli.py                        # `python3 -m evidence_compare.cli`
├── tests/                            # 53 个 unittest 测试（7 个文件）
│   ├── test_locator_and_model.py
│   ├── test_comprehensive_normal.py
│   ├── test_ambiguity.py
│   ├── test_interleaving.py
│   ├── test_footnotes_and_boundary.py
│   ├── test_edge_branch_and_reuse.py
│   └── test_render_cli.py
└── examples/
    ├── generate_reports.py           # 为 6 个合成场景批量生成报告
    └── out/                          # 已生成的 scenario/report（json/md/html）
```

## 3. 运行方法

### 3.1 运行测试（题面规定命令）

在工作区根目录执行：

```bash
python3 --version          # 实测 Python 3.11.6
python3 -m unittest discover -s tests -v
```

最近一次完整运行结果保存在 `validation_test_run.log`：

```
Ran 53 tests in 0.140s
OK
```

退出码为 0；无第三方依赖，无需安装任何包。

### 3.2 命令行比对自己的场景 JSON

```bash
python3 -m evidence_compare.cli compare path/to/scenario.json \
    --json   report.json \
    --markdown report.md \
    --html   report.html
```

- 存在共同解释时退出码 `0`；无解时退出码 `1`；输入结构非法时退出码 `2`。
- 不带输出参数时，直接把 Markdown 报告打印到 stdout。
- `--max-solutions N` 可设置可行解释枚举上限（默认 20000；触顶后报告
  `complete_enumeration=false` 并给出警告，绝不把部分枚举说成“所有解释”）。

### 3.3 生成内置合成场景的示例报告

```bash
python3 -m evidence_compare.cli demo --outdir examples/out/demo
python3 examples/generate_reports.py     # 生成 6 个场景的全套报告到 examples/out/
```

`examples/out/` 中每个场景有 4 个文件：`*.scenario.json`（输入）、
`*.report.json`（结构化结果）、`*.report.md`（可点击链接报告）、
`*.report.html`（离线 HTML，浏览器打开后页号/框号为可点击链接）。

## 4. 公开 API

```python
from evidence_compare import (
    Scenario, compare, compare_dict,
    render_markdown, render_html, report_to_json,
    Locator, ScenarioError,
)
from evidence_compare.factory import (
    ScenarioBuilder, comprehensive_scenario, ambiguity_scenario,
    interleaving_scenario, unresolvable_contention_scenario,
    text_mismatch_scenario, reference_mismatch_scenario,
)

# 方式一：dict -> 可 JSON 序列化的报告 dict
report_dict = compare_dict(raw_json_dict)

# 方式二：强类型对象 -> ComparisonReport
scenario = Scenario.from_dict(raw_json_dict)   # 或 Scenario.from_json_file(path)
report = compare(scenario)

print(report.feasible)            # 是否存在一套共同解释
print(report.solution_count)      # 枚举到的可行全局解释数
print(report.complete)            # 是否穷尽枚举（未触上限）
for attr in report.determined:    # 归属确定的声明
    print(attr.declaration_id, attr.primary.page, attr.primary.box)
    print(attr.primary.review_url)
for amb in report.ambiguous:      # 归属分歧的声明，各含恰好两个候选
    for alt in amb.alternatives:
        print(alt.declaration_id, alt.primary.to_dict())
for diag in report.diagnostics:   # 无解时的可核对诊断
    print(diag)

md = render_markdown(report)
html = render_html(report)
js = report_to_json(report)
```

`Locator` 同时提供结构化字段（`page/column/box/block_id`）、
`review_url`（`notary-evidence://review?page=..&column=..&box=..&block=..`）
与 `markdown_link()`（`[第P页·第C栏·框B](url)`）。HTML 报告中的定位
芯片同样是指向该复核 URL 的 `<a>` 链接，可供存证复核端接管跳转。

### 4.1 输入 JSON Schema（示例）

```json
{
  "title": "任意场景名",
  "blocks": [
    {"id": "b1", "page": 1, "column": 1, "box": "A01",
     "text": "第一条 ……[1]。", "order": 0}
  ],
  "columns": [
    {"page": 1, "column": 1, "block_ids": ["b1"]}
  ],
  "edges": [
    {"id": "e1", "source": "b1", "target": "b2", "kind": "body"},
    {"id": "fe1", "source": "fn-head", "target": "fn-cont", "kind": "footnote"}
  ],
  "anchors": [
    {"id": "a1", "block_id": "b1", "label": "1", "marker": "[1]", "offset": 12}
  ],
  "footnotes": [
    {"id": "fn-head", "note_id": "N_ALPHA", "page": 1, "column": 1,
     "box": "F1", "label": "1", "text": "注文……"}
  ],
  "declarations": [
    {"id": "D1", "text": "第一条 ……[1]。", "references": ["N_ALPHA"]}
  ],
  "options": {"max_solutions": 20000, "max_span_blocks": 16,
              "require_same_column_namespace": true}
}
```

字段规则：

- `blocks[].id`、`footnotes[].id`、`edges[].id`、`anchors[].id`、
  `declarations[].id` 均需唯一；边端点必须指向对应类型的实体；
  `anchors[].marker` 若给出则必须是所在块文本的子串（结构校验会报错并
  汇总全部问题，抛 `ScenarioError.problems`）。
- `columns` 可省略（此时按 `order`/录入顺序推导栏序）；也可用
  `{"page":1,"column":1,"blocks":[{...内联块...}]}` 形式；同一
  `(page,column)` 的多条列描述会合并。
- `footnotes[].label` 可缺省（续接片段本身不印注号）；链首取带
  `label` 的片段。`note_id` 是原文引用的规范注释 id；缺省时链 id
  退化为 `physical:<片段id>`。
- `declarations[].references` 为空表示该声明不引用注释；若声明文本
  含锚点但 `references` 为空，则任何含锚点的序列都不满足约束。

### 4.2 输出报告要点

`compare_dict` 返回的 JSON 顶层字段：

- `feasible`：是否存在至少一套满足全部约束的共同解释；
- `complete_enumeration` / `truncated` / `solution_count`：枚举完整性；
- `summary`：声明总数、确定数、分歧数；
- `determined[]`：每项含 `primary_locator`（页/栏/框/块/复核 URL/
  Markdown 链接）、`span_locators`（完整跨框序列）、`block_ids`、
  `reconstructed_text`、`body_edge_ids`、`footnote_resolutions`、
  `footnote_mapping_variants`（同一落点下不同脚注链取舍）、
  `supporting_solution_count`、`check_items`（逐条人可核对项）、
  `clickable_review`；
- `ambiguous[]`：每项含 `distinct_attribution_count`、
  `distinct_landing_count`、**恰好两个** `alternatives`（结构同
  determined 证据）、`all_landings`（全部不同落点摘要）；
- `diagnostics[]`：无解原因（文本最长前缀失配、引用注释不一致、
  物理块争抢及具体块/框、边流冲突等）；
- `warnings[]`：枚举截断等警告。

## 5. 本地合成数据验证范围（实际执行 + 断言）

测试不依赖任何外部数据或服务，场景由 `evidence_compare/factory.py`
以虚构条款构造。53 个测试覆盖：

| 测试文件 | 覆盖的题面要求 / 边界与交错 |
| --- | --- |
| `test_locator_and_model.py`（9） | 页/栏/框/块链接参数与 Markdown 可点击性；dict/JSON 往返；显式栏序；内联 columns；重复 id、悬空边、记号缺失、正文边连脚注等结构错误 |
| `test_comprehensive_normal.py`（9） | 4 项声明全部唯一确定；同页两栏都有注号 `"1"` 但分别归属 `N_ALPHA`/`N_BETA`；D3 经正文边跨第1→2页两框拼接；脚注经 `fe-gamma` 跨页链含续接片段；无引用声明；块不重复；链接含页号框号；JSON 可序列化 |
| `test_ambiguity.py`（7） | 两个全局可行解释（`solution_count==2`）；`D_AMB` 判为 ambiguous 且恰好两个候选；候选落点为 `(第2页,框X1,amb-x)` 与 `(第3页,第2栏,框Y1,amb-y)`，页/框/块互不相同且链接可核对；两候选均逐字还原并满足 `references=[N_AMB]`；`D_FIX` 在两种解释中同落点且被 2 个解支持；`compare_dict` 与对象 API 一致 |
| `test_interleaving.py`（8） | 交错争抢：`D_A` 的首选序列与 `D_B` 唯一序列争抢 `shared-x`，全局互斥把 `D_A` 逼到跨页替代序列 `[pre-a2 --e-alt-da--> shared-y]`（落点第2页框 PA2）；`D_B` 保留 `[shared-x,b-only-z]`；全解块集合无重复；不可消解争抢（两声明同一块）→ `feasible=False` 且诊断点名块与框；文本不匹配→前缀诊断；引用注释不一致（`N_DECLARED` vs `N_PHYSICAL`）→ 排除（共 4 个测试类、8 个用例） |
| `test_footnotes_and_boundary.py`（7） | `①/②` 等非数字注号按字符串逐字匹配且三栏重编各归其注；脚注边枚举单点/两段/三段链与去重；`require_same_column_namespace=False` 放宽规则；单块最小声明；精确匹配区分大小写标点；`max_solutions=1` 时诚实标记 `complete=false/truncated` 与警告；空声明文本 |
| `test_edge_branch_and_reuse.py`（4） | 同一尾块两条候选跨页边、两个同文续接首块 → 2 种完整归属、主落点相同而续接框 `(2,H1)`/`(3,H2)` 不同，两个候选的边分别为 `e-a/e-b`；同一栏两声明复用同一条脚注链且正文块仍互斥；20 声明×跨页边规模冒烟（<10s，完整枚举） |
| `test_render_cli.py`（9） | Markdown 含结论/两候选/页框链接/核对项；无解 Markdown 含诊断；HTML 自包含、转义、含复核链接且无外部 URL；JSON 往返；CLI `compare` 写三种报告并返回 0；无解返回 1；坏输入返回 2 且 stderr 有“输入错误”；`demo` 子命令；以 `python3 -m evidence_compare.cli` 子进程方式独立运行成功 |

6 个可直接打开检查的合成场景报告在 `examples/out/`：

1. `01_comprehensive_normal.*` — 正常综合场景（4 确定，2 个仅脚注链取舍不同的解释，落点不变）
2. `02_ambiguity_two_landings.*` — 双落点歧义（1 确定 + 1 分歧双候选）
3. `03_interleaving_uniqueness.*` — 交错与唯一性消解（2 确定，唯一全局解）
4. `04_unresolvable_contention.*` — 不可消解块争抢（无解 + 诊断）
5. `05_text_mismatch.*` — 逐字文本失配（无解 + 前缀诊断）
6. `06_reference_mismatch.*` — 引用注释不一致（无解 + 约束诊断）

实测命令与结果（本工作区，Python 3.11.6，macOS Darwin）：

```bash
$ python3 -m unittest discover -s tests -v
...
Ran 53 tests in 0.140s

OK
```

完整逐测试输出见 `validation_test_run.log`（53 行 `... ok`，无
`FAIL/ERROR`）。

## 6. 设计限制与诚实声明

- 本模块实现的是题面规定的**防御性比对/归属判定**，只处理离线合成
  或已结构化的存证数据；不包含、也不生成任何 OCR 攻击、绕过或
  利用载荷。
- “逐字还原”按**块级整段精确拼接**实现，不做空白/标点/大小写归一化，
  也不做模糊文本对齐；若真实数据存在块内裁切或 OCR 误差，需要在上游
  先做规范化或扩展匹配层（当前枚举器已预留 `max_span_blocks` 与
  前缀剪枝结构）。
- 歧义分类基于**穷尽枚举**；默认上限 20000 个解是安全阀。触顶时
  `complete_enumeration=false`，此时分类只代表已枚举解释，报告与测试
  都不会宣称覆盖全部可行解释。测试数据规模均为个位/二十个声明，
  实测完整枚举耗时约 0.13s（含全部 53 个测试）。
- 复核链接使用自定义协议 `notary-evidence://` 并同时给出结构化
  `page/column/box/block_id` 字段；本仓库不包含存证复核端 UI，
  `examples/out/*.html` 提供可在浏览器直接打开的离线复核报告作为
  链接载体示例。
- 未联网、未读取任何凭据、未安装依赖、未访问真实目标；所有结论均
  来自上述本地合成数据与实际断言执行。
