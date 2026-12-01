# dlpdecision —— 企业邮件出站 DLP 离线决策模块

面向“邮件出站前数据防泄漏（DLP）检查”的**离线决策库**：输入解析后的 MIME
树、各部分内容分级、收件方许可与各类客户端的显示/另存/单独打开行为，输出
**综合所有客户端后费用最低的同一份合规外发结构**，并给出隔离决定（含关联
内容标签与引用位置）、正文采用决定、签名组整体替换决定与逐客户端可读性复核。

- 语言：Python 3.11.6（仅使用标准库，无第三方依赖、无网络访问）
- 性质：纯防御性决策/判定逻辑；不包含、也不生成任何利用或规避载荷
- 验证：`python3 -m unittest discover -s tests -v`，当前 **35 个测试全部通过**

---

## 1. 题面要求与实现对照

| 题面要点 | 实现位置 | 对应测试 |
| --- | --- | --- |
| 解析后的 MIME 树为输入 | `dlpdecision/model.py` (`MimePart`/`MimeTree`)；`mimeparse.parse_mime` 可从真实 MIME 字节解析 | `tests/test_mime_io.py` |
| 各部分内容分级 | `Classification`（public/internal/confidential/secret，支持中文别名与 L1–L4）+ `DecisionRequest.levels` | `test_core_scenarios.py::RecipientCeilingTest` |
| 收件方许可 | `RecipientPolicy(max_level=...)`；多收件方取**最严上限**并记录约束来源 | `RecipientCeilingTest::test_strictest_recipient_binds` |
| 各类客户端会显示/另存的部分 | `ClientBehavior(displays, saves, opens_messages, can_render, prefer, open_all_nested)` | 全部场景测试 |
| 多个替代正文 | `multipart/alternative` 多子部分选择；已批准兄弟正文或批准正文束候选 | `test_core_scenarios.py`、`test_optimization_properties.py::test_three_alternatives...` |
| 内联引用按所属容器查找 | `references.resolve_references`：作用域为最近 `multipart/related`（嵌套邮件为独立实体），`cid:`/`Content-Location` 只在本容器资源池解析，不做全局映射 | `test_reference_edges.py`、`test_reuse_identifier.py` |
| 两个容器复用同一资源标识、密级不同的复核 | `examples/reuse_identifier_check.py` + `tests/test_reuse_identifier.py`（同一 `cid:logo` 分别解析到 confidential 的 `logo-outer` 与 public 的 `logo-inner`） | `test_reuse_identifier`（6 个断言方法） |
| 套在附件里的邮件要考虑客户端单独打开 | `analyze.compute_exposure` 对 `opens_messages`/`open_all_nested` 做整棵子树暴露闭包；嵌套邮件既可内部修复，也可整封隔离 | `test_signed_and_nested.py::NestedMessageTradeoffTest`、`NestedSignedWithoutCopyTest` |
| 隔离附件/资源 | `ActionKind.QUARANTINE` → 输出 `QuarantineDecision`（目标路径、密级、标签、引用位置、受影响客户端、费用），树内替换为公开 DLP 通知 | `AttachmentQuarantineTest`、`test_reuse_identifier` |
| 采用已批准的等价正文 | `ActionKind.ADOPT_BODY`：树内 `approved=True` 兄弟正文，或 `ApprovedBody` 候选（可为 plain+html 批准束） | `AdoptExistingBodyTest`、`CandidateBodyReadabilityTest` |
| 公共副本替换已签名整组；签名覆盖组只能整体替换 | `analyze.detect_signed_units`（识别 `multipart/signed` 及显式 `signed_covered`）；目录不为组内部件生成单独动作；`ActionKind.REPLACE_SIGNED` | `SignedGroupTest` |
| 综合所有客户端、费用最低的同一份结构 | `solver.solve` 穷尽枚举兼容动作子集，实际变换+复核，按 `(总费用, 动作数, 动作id)` 取全局最优；`ranked_plans` 给出全部可行方案 | `test_signed_and_nested.py`、`test_optimization_properties.py` |
| 每种客户端仍能读到已批准必需正文 | `transform.verify_outbound` 的 C2：在输出树的必需正文槽位按客户端能力/偏好选择渲染节点，要求其落在“已批准正文区” | `CandidateBodyReadabilityTest`、各场景的 readability 断言 |
| 边界与交错 | 悬空引用不跨容器、绝对 URL 不算容器引用、目标重叠动作互斥、成本翻转改变最优选择、签名组无副本但嵌套邮件可整封隔离、无解时阻塞原因 | `test_reference_edges.py`、`test_signed_and_nested.py`、`test_optimization_properties.py` |

---

## 2. 目录结构

```
workspace/
├── dlpdecision/                  # 决策库（纯标准库）
│   ├── model.py                  # 分级、MimePart/MimeTree、请求/候选/客户端/费用模型
│   ├── references.py             # 容器作用域内的 cid/Content-Location 引用解析
│   ├── analyze.py                 # 违规分析、客户端暴露闭包、签名组检测
│   ├── actions.py                # 三类候选动作与动作目录生成（签名原子性）
│   ├── transform.py              # 动作应用（生成外发树）+ C1/C2 复核
│   ├── solver.py                 # 穷尽搜索最小费用方案 + 决定记录
│   ├── report.py                 # 中文文本报告 + JSON 序列化
│   ├── mimeparse.py              # 标准库 email 解析原始 MIME / 序列化回 MIME 字节
│   └── __init__.py               # 公开 API 导出
├── tests/
│   ├── _support.py              # 本地合成场景工厂（被各测试复用）
│   ├── test_reuse_identifier.py  # 题面指定的“同标识两容器不同密级”复核
│   ├── test_core_scenarios.py    # 干净邮件/附件隔离/正文采用/可读性/收件上限
│   ├── test_signed_and_nested.py# 签名整组替换、嵌套邮件权衡、成本翻转
│   ├── test_reference_edges.py   # 引用作用域边界与暴露闭包
│   ├── test_mime_io.py           # 真实合成 MIME 字节端到端 + 序列化回读
│   ├── test_optimization_properties.py # 多替代正文/确定性/方案排序/无解报告
│   └── test_api_contract.py      # 公开 API 契约
├── examples/
│   └── reuse_identifier_check.py # 题面示例的可运行复核脚本（自带断言）
└── README.md
```

---

## 3. 运行方法

要求 Python 3.11（开发与实测版本为 **Python 3.11.6**，macOS）。无需安装任何
依赖，无需联网。

```bash
# 运行全部测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 只看结果
python3 -m unittest discover -s tests

# 运行题面指定的两容器复用标识复核示例（打印中文报告并执行内置断言）
python3 examples/reuse_identifier_check.py
```

实测结果（2026-12-02，本工作区）：

- `python3 -m unittest discover -s tests -v` → `Ran 35 tests ... OK`（35 个
  测试方法全部 `ok`，无跳过）。
- `python3 examples/reuse_identifier_check.py` → 报告末尾输出
  `[复核断言全部通过]`，进程退出码 0。

---

## 4. 公开 API

包入口 `import dlpdecision`，主要对象：

### 4.1 输入

```python
from dlpdecision import (
    Classification, MimePart, MimeTree, DecisionRequest,
    RecipientPolicy, ClientBehavior, ApprovedBody, PublicCopy,
    RequiredBodySpec, CostConfig, solve, render_text, result_to_json,
    parse_mime, to_mime_bytes,
)

# 密级（rank 越大越敏感；收件方给“最高可接受上限”）
Classification.PUBLIC        # "public"     公开   rank=0
Classification.INTERNAL      # "internal"   内部   rank=1
Classification.CONFIDENTIAL  # "confidential" 机密 rank=2
Classification.SECRET        # "secret"     绝密   rank=3
# Classification.parse("机密") / Classification.parse("L3") 亦可

part = MimePart(
    uid="outer-html",                 # 树内稳定唯一标识（决策与客户端集合都用 uid）
    media_type="text/html",
    headers={"Content-ID": "<logo>"}, # 也可直接传 content_id=...
    content='<img src="cid:logo">',
    children=[...],                   # multipart 容器的子部分
    disposition="inline",             # "inline" / "attachment"
    filename="logo.png",
    approved=False,                   # 树内已批准等价正文标记
    role=None,                        # 如 "required-body" / "quarantine-notice"
    signed_covered=False,            # 显式标注签名覆盖组根（自定义签名方案）
    tags=("confidential-body",),       # 内容标签，会进入隔离决定
)
tree = MimeTree(root_part)            # 自动建立父指针、uid 索引与序号路径
tree.path_of("outer-html")            # -> "0.0.0.1" 形式的人类可读定位
```

```python
request = DecisionRequest(
    tree=tree,
    levels={"outer-html": Classification.CONFIDENTIAL, ...},  # 每个 uid 的分级
    recipients=[RecipientPolicy("partner@example.com", Classification.INTERNAL)],
    clients=[
        ClientBehavior(
            name="html-client",
            displays=frozenset({"outer-html"}),     # 该客户端会显示的部分 uid
            saves=frozenset({"secret-pdf"}),        # 会另存的附件 uid
            opens_messages=frozenset({"nested-msg"}),  # 会单独打开的嵌套邮件
            can_render=frozenset({"text/plain", "text/html"}),
            prefer=("text/html", "text/plain"),
            open_all_nested=False,
        ),
    ],
    approved_bodies=[
        ApprovedBody(
            id="pub-body-1", group_uid="body-alt",  # 等价的正文槽位（alternative 组或具体正文 uid）
            root=approved_part_or_alternative_bundle,
            classification=Classification.PUBLIC,
            cost=1.0,                               # 可选，覆盖默认费用
        ),
    ],
    public_copies=[
        PublicCopy(id="pub-copy-1", signed_unit_uid="signed-env",
                   root=public_copy_root, classification=Classification.PUBLIC, cost=5.0),
    ],
    required_body=RequiredBodySpec(group_uid="body-alt", approved_uids=()),
    costs=CostConfig(quarantine=2.0, adopt_existing=0.2,
                     adopt_candidate=1.0, replace_signed=5.0),
    default_level=Classification.SECRET,  # 未给分级的 uid 按 fail-closed 处理
)
```

也可以直接喂原始 MIME 字节：`tree = parse_mime(raw_bytes)`（基于标准库
`email`），解析出的 uid 形如 `uid-0-0-1`，可用 `tree.iter_parts()` 按内容
定位后补充分级/标记。

### 4.2 决策与结果

```python
result = solve(request)

result.feasible            # bool：是否存在满足全部硬约束的结构
result.optimal             # Plan | None：费用最低方案
result.optimal.cost        # float：总费用
result.optimal.action_ids  # 选中动作 id（确定性元组）
result.optimal.outbound.tree      # 变换后的合规 MimeTree（同一份外发结构）
result.optimal.outbound.levels    # 输出树各 uid 分级（含候选/通知）
result.quarantine_decisions       # list[QuarantineDecision]
result.adoption_decisions         # list[AdoptionDecision]
result.signed_replacements        # list[SignedReplacementDecision]
result.ranked_plans               # 全部可行方案 (cost, action_ids, 各类动作数)，费用升序
result.analysis.references.locations   # 全部引用位置（含未解析）
result.analysis.violations             # 违规清单（含暴露客户端、引用、签名组）
result.analysis.exposure               # client name -> 暴露 uid 集合
result.optimal.verification.readability  # client -> ReadabilityResult
result.blocking_reasons            # 无解时的阻塞原因（含复核失败统计）
result.stats                       # 枚举/复核计数与耗时

print(render_text(result))         # 中文报告（引用位置/违规/三类决定/可读性/方案排序）
json_text = result_to_json(result) # 完整 JSON（Enum 转字符串、集合转列表）
payload = result.to_dict()         # 同上的 dict 形式

out_bytes = to_mime_bytes(result.outbound_tree)  # 把外发树序列化回 MIME 字节
```

`QuarantineDecision` 关键字段：`target_uid/target_path`（隔离位置）、
`level` + `tags`（关联内容标签）、`reference_locations`（引用位置列表，每条含
`scope_path/referrer_path/token/target_path/target_level/resolved`）、
`affected_clients`、`part_class`（`attachment`/`inline-resource`/
`nested-message`/`body-part`）、`cost`、`reason`。

### 4.3 最小示例

```python
from dlpdecision import *

# 构造（或 parse_mime 解析）一棵树后……
result = solve(request)
if result.feasible:
    print(render_text(result))
    # result.outbound_tree 即“同一份合规外发结构”
else:
    print("\n".join(result.blocking_reasons))
```

完整可运行示例见 `examples/reuse_identifier_check.py`。

---

## 5. 决策语义（设计说明）

### 5.1 密级与收件方许可

- 密级按 rank 排序；`RecipientPolicy.max_level` 是该收件方允许的最高密级。
- 同一份结构要发给多个收件方时，有效上限取所有许可中**最严格**者
  （`min rank`），并在报告中给出约束来源收件方。
- 未在 `levels` 中显式给出分级的部分按 `default_level`（默认 SECRET，
  fail-closed）处理。

### 5.2 内联引用按所属容器查找

- 引用容器边界：每个 `multipart/related` 自身是一个容器；整棵树的根是兜底
  容器；`message/rfc822` 附件中的内嵌邮件是**独立 MIME 实体**，开启新的
  作用域（其内 related 再形成自己的容器）。
- 容器资源池收录该容器内各部分的 `Content-ID`（规范化去尖括号，支持
  `cid:` 匹配）与 `Content-Location`（精确值与 basename）。
- 正文（`text/*`）中的 `cid:xxx` 与 `src/href` 等属性里的相对 URL 只在
  **引用者所属容器**的池中解析；解析不到就记录 `resolved=False`，**绝不跨
  容器猜测**。绝对 URL（http/https/mailto/data 等）视为外部引用，不参与
  容器解析。
- 因此两个容器复用同一标识（例如两处 `Content-ID: <logo>` 与
  `cid:logo`）会得到两条独立 `ReferenceLocation`，各自指向本容器内的资源；
  这正是 `examples/reuse_identifier_check.py` 复核的情形：外层
  `outer-related` 的 `logo-outer` 为 confidential → 被隔离并记录引用；
  内层 `nested-related` 的 `logo-inner` 为 public → 保留。

### 5.3 客户端暴露面与“单独打开嵌套邮件”

- 以客户端声明的 `displays/saves/opens_messages` 为种子；
- 已显示正文解析出的内联资源闭包加入暴露面；
- 被 `opens_messages`（或 `open_all_nested=True`）标记的嵌套邮件，其**整棵
  子树**（自带 alternative、related 资源、更深嵌套）视为对该客户端可见；
- 暴露面用于在违规与隔离决定上标注 `exposed_by/affected_clients`，并支撑
  C2 可读性判定。

### 5.4 违规判定范围

合规闸门（C1）针对**可处置的内容载体**：文本正文、图片/文档等叶子资源、
`message/rfc822` 嵌套邮件。`multipart/*` 是结构包装节点，其分级仍随分析
结果与报告呈现，并用于定位替代组/签名组，但容器自身不单独成为隔离目标——
容器内若有超许可内容，必然由其内容部分的违规驱动处置（签名覆盖组例外，
见 5.5）。

### 5.5 三类候选处置与签名原子性

动作目录由分析结果确定性生成：

1. **`quarantine`（隔离）**：超许可的附件/内联资源/独立内容部分，以及
   “子树含违规的嵌套邮件附件”（提供整封嵌套邮件隔离这一备选）。应用时
   把目标部分替换为公开的 `text/plain` DLP 隔离通知（不含原内容），并生成
   `QuarantineDecision`。
2. **`adopt_body`（采用已批准等价正文）**：对含违规正文的
   `multipart/alternative` 组，为每个可用批准载体生成一个互斥动作——
   树内 `approved=True` 的兄弟正文（低成本）或 `ApprovedBody` 候选
   （可以是单个正文，也可以是含 plain/html 的已批准 alternative 束）。
   应用时用批准载体整体替换正文槽位。也支持针对某个具体正文 uid 的候选
   （适用于无 alternative、HTML 直接作为 related 根的结构）。
3. **`replace_signed`（签名整组替换）**：自动识别 `multipart/signed`
   （信封节点 + 第一个子节点为签名覆盖内容 + 签名部分）或显式
   `signed_covered=True` 节点。签名覆盖集合内的任何违规**只会**生成针对
   整个信封/组的替换动作（每个 `PublicCopy` 一个选项）；目录不会为组内
   部件生成隔离或正文采用动作。应用时整组（含旧签名）替换为公共副本。
   若签名组有违规则但未提供公共副本，目录记录结构性问题；此时若该组位于
   可整封隔离的嵌套邮件内，优化器仍可选择隔离整封嵌套邮件作为合规出路
   （见 `NestedSignedWithoutCopyTest`）；否则无解。

同一方案内动作目标子树必须两两不重叠（同一组的多个载体/副本选项、祖先
与后代处置均互斥），由枚举器的兼容谓词保证。

### 5.6 优化算法（费用最低 = 全局最优）

`solve` 不是贪心：

1. `analyze` 得到引用、暴露面、违规、签名组、最严上限；
2. `build_catalog` 生成全部合法动作（含费用，默认见 `CostConfig`，可被
   候选自带 `cost` 覆盖）；
3. 按索引递增 DFS 枚举所有**兼容动作子集**（每个子集恰好一次）；
4. 对“能覆盖全部违规 uid”的子集：深拷贝树 → 应用动作 →
   `verify_outbound` 复核：
   - **C1**：输出树不存在超过最严收件许可的内容载体；
   - **C2**：对每个客户端，在必需正文槽位按其媒体能力/偏好选出渲染节点，
     且该节点位于“已批准正文区”（树内 `approved` 部分及其子树、本次采用
     的批准载体/公共副本整棵子树、`RequiredBodySpec.approved_uids`）；
   - 无结构错误（槽位未被误删等）；
5. 通过复核的方案按 `(round(总费用,9), 动作数, 动作 id 排序元组)` 升序，
   取第一名为最优；全部可行方案进入 `ranked_plans` 作为最优性证据。

费用是抽象成本单位（默认：隔离 2.0、采用树内批准正文 0.2、采用候选正文
1.0、签名组公共副本替换 5.0），可通过 `CostConfig` 或候选 `cost` 调整；
`test_cost_config_flips_choice_to_whole_quarantine` 证明改变相对成本后最优
选择会正确翻转（内部采用 0.2 vs 整封隔离 2.0 → 隔离 0.1 vs 采用 5.0）。

若没有可行方案，`result.feasible=False` 且 `blocking_reasons` 给出原因
（缺批准正文、签名组缺公共副本、某客户端无可渲染的批准正文、复核失败
计数等）。

### 5.7 输出结构可落地

`result.optimal.outbound.tree` 是变换后的 `MimeTree`（深拷贝，不修改输入
树）；`mimeparse.to_mime_bytes` 可用标准库把它序列化回 MIME 字节，
`tests/test_mime_io.py` 验证了“决策 → 序列化 → 重新解析”后机密字节消失、
隔离通知与保留的公开资源仍在。

---

## 6. 验证范围与实测证据

### 6.1 已执行的验证（本地合成数据，无真实邮件/凭据/网络）

- 测试命令：`python3 -m unittest discover -s tests -v`
  → **Ran 35 tests ... OK**（Python 3.11.6）。
- 示例命令：`python3 examples/reuse_identifier_check.py`
  → 报告正常生成且内置复核断言全部通过（退出码 0）。
- 所有数据均为测试内构造的合成 MIME 树/合成字节标记（如
  `SYNTHETIC-CONFIDENTIAL-OUTER-LOGO`），不涉及任何真实个人或企业数据。

### 6.2 覆盖的场景与边界

- 正常：全公开干净邮件零动作零费用；机密附件隔离并带标签/客户端影响；
  树内批准纯文本兄弟被采用且 HTML/纯文本客户端均可读；外部批准正文
  候选与 plain+html 批准束；真实 MIME 字节解析与序列化回读。
- 题面指定交错/边界：
  - 两容器复用 `cid:logo`、密级分别为 confidential/public，解析与隔离
    目标正确（专用测试 + 可运行示例双重复核）；
  - 悬空 `cid:` 在本容器无目标时不跨容器命中同名资源；
  - `Content-Location`/相对 basename 同容器匹配；绝对外部 URL 不解析；
  - 嵌套 `message/rfc822` 被单独打开时子树全部进入暴露面；
  - 嵌套邮件内部修复（采用，0.2）与整封隔离（2.0）作为两个可行方案参与
    费用比较，成本配置翻转最优解；重叠目标动作永不组合；
  - `multipart/signed` 组内违规只产生整体替换动作；无公共副本时报告阻塞；
    签名组位于嵌套邮件内且无副本时，整封嵌套隔离成为合规出路；
  - 异构客户端（仅 HTML / 仅纯文本）对单一载体或批准束的可读性约束；
  - 多替代正文（plain/richtext/html 三个）收敛到批准正文；
  - 多收件方取最严上限；密级别名；结果确定性；JSON 可序列化；
    无解中文报告。

### 6.3 未覆盖/已知取舍（如实说明）

- 引用抽取覆盖 `cid:` 与常见 `src/href/xlink:href/data-src` 属性中的相对
  URL 及 `Content-Location` basename 匹配；不执行 HTML/JS，不做完整
  URI 规范化与 CSS `url()` 解析（离线决策以 MIME 头与显式引用为准）。
- 客户端行为以输入声明的 `displays/saves/opens_messages` 与媒体能力为
  准；渲染选择是确定性的能力/偏好模拟，不模拟具体客户端的私有回退规则。
- 费用为可配置的抽象权重，不代表真实业务成本；搜索面向单封离线邮件的
  有限树规模（穷尽子集枚举），未针对海量邮件批处理做性能优化。
- 模块产出决策与变换后的树/报告，不直接连接 SMTP 或任何出站系统；
  `to_mime_bytes` 仅用于证明外发结构可序列化。
- 本仓库未包含、也未运行任何利用、入侵、攻击或规避载荷；所有“处置”均为
  题面规定的防御性隔离/替换/采用判定。

---

## 7. 开发备注

- 包代码位于 `dlpdecision/`，测试位于 `tests/test_*.py`（`_support.py` 为
  合成数据工厂，不会被 unittest 当作测试模块收集）。
- 仅使用 Python 标准库；无需 `pip install`，无需任何网络或凭据。
- 若在仓库根目录之外调用测试，测试文件会自行把仓库根加入 `sys.path`；
  题面指定的运行方式是在本工作区根目录执行
  `python3 -m unittest discover -s tests -v`。
