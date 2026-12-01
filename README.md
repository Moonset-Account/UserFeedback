# family_privacy — 虚构家庭关系图发布检查库

一个纯 Python 标准库实现的**防御性隐私检查**工具。输入一张最多九人的
虚构家庭关系图（有向亲属边、年龄段、家庭键、同意公开标记）和若干合成
背景片段，求解总代价最低的公开图，使每个受保护的背景角色在公开图中都
至少能落到指定数量的不同顶点，同时所有已获同意公开的亲属事实保持可见。

本库只做发布前的匿名性判断与优化，不包含任何利用、入侵或规避载荷，也
不访问网络或读取任何凭据。

## 威胁模型与匹配语义

观看者拿到公开图后，只能在**同一张图内**用一个映射匹配整个背景片段。
合法映射必须同时满足：

1. **一对一（单射）**：片段里的不同角色不能共用公开顶点。两个同名角色
   绝不被临时当成同一人；名字只是内部演示标签，不进入发布数据。
2. **保持边方向**：片段声称的每条有向边，在公开图对应位置必须存在。
3. **保持家庭相等关系**：同 `family_key` 的角色映射到同一匿名家庭；
   原始家庭键被替换成匿名整数编号，只保留“是否同家庭”。
4. **保持已公开特征**：公开年龄区间与片段年龄区间相交即兼容；粗化只让
   区间变大，因此兼容性随粗化单调变宽。
5. **边三态**：
   - 已知有边（`known`）：按关系标签匹配，未标注关系的片段边只要求该
     方向存在任意已知边；
   - 未知（`unknown`）：被发布方隐去的真实边，可承载片段的任意关系声称；
   - 已知无边：该有向位置不存在边，直接排除。
   片段是非诱导子图：公开图在片段之外多出的边不会排除映射。
6. **片段独立**：同一片段所有角色共用一次映射；不同片段分别枚举、
   分别统计候选数，不共享映射。
7. **k-候选要求**：每个角色在全部合法映射中落到的不同顶点数必须不少于
   其 `required_candidates`；没有该要求的角色也必须至少有一个合法落点。

发布方可对每个顶点选择年龄粗化层次（代价随层次递增），或以约定代价隐去
个别未获同意保护的边。`consent_public=True` 的边必须以已知边可见。

## 目录结构

```
family_privacy/
  __init__.py    # 公开 API 重新导出
  model.py       # Person / KinEdge / Role / Snippet / FamilyGraph
  age.py         # AgeLevel / AgeScheme / 默认五层方案 / 区间兼容
  publish.py     # 发布视图、片段枚举、分支限界最小代价求解
  examples.py    # “局部邻居足够但全图唯一映射”的题面样例
tests/
  test_model_age.py
  test_matching.py
  test_publish.py
  test_examples.py
```

## 公开 API

### 输入模型（`family_privacy.model`）

| 类型 | 用途 |
| --- | --- |
| `Person(person_id, age, family_key=None, name=None)` | 虚构角色；年龄为 0–150 的整数 |
| `KinEdge(source, target, relation=None, consent_public=False)` | 有向亲属边 |
| `Role(role_id, age_band, family_key=None, required_candidates=None)` | 片段角色；`age_band` 为闭区间 `(low, high)` |
| `Snippet(snippet_id, roles, edges=())` | 背景片段；边为 `(src_role, dst_role, relation)` 三元组 |
| `FamilyGraph(people, edges)` | 待发布图，构造时校验 1–9 人、id 唯一、无自环/悬边/重复边 |

### 年龄粗化（`family_privacy.age`）

- `default_age_scheme()`：五层方案，层次 0–4 依次为
  精确年龄（代价 0）/ 5 年带（1）/ 10 年带（2）/ 代际（4）/ 全寿命（8）。
- `AgeScheme` 可传入自定义 `AgeLevel(level, label, cost, band_of)` 序列。
- `bands_compatible(published_band, required_band)`：闭区间相交判断；
  `published_band=None`（隐去年龄）恒兼容，常量名 `WILDCARD_AGE`。

### 发布与检查（`family_privacy.publish`）

- `build_published_graph(graph, age_levels, hidden_edge_flags, scheme)`
  → `PublishedGraph`：按 `person_id` 排序分配匿名顶点编号，家庭键替换为
  从 1 开始的匿名编号，隐去的边标记为 `unknown`。
- `enumerate_embeddings(snippet, published)` → `list[tuple[int, ...]]`：
  枚举全部合法单射映射（MRV 回溯 + 增量边/家庭约束检查），每项按
  `snippet.roles` 顺序给出匿名顶点编号。
- `count_candidates(snippet, published)` → `dict[role_id, int]`：每个
  角色在全部合法映射中落到的不同顶点数。
- `minimum_cost_publication(graph, snippets, scheme=None, edge_hide_cost=3)`
  → `PublishPlan`：分支限界求最小总代价（年龄层次代价之和 + 隐边数 ×
  `edge_hide_cost`）。`PublishPlan` 字段：
  - `feasible` / `cost` / `reason`
  - `published_graph`（匿名 `PublishedVertex` 与 `PublishedEdge`）
  - `age_levels_by_person`、`hidden_edges`
  - `candidate_report`：每片段每角色的候选顶点数

### 题面样例（`family_privacy.examples`）

- `local_neighbor_demo()` → `LocalNeighborDemo`：七人两代家庭图。角色 A、D
  的局部出度同为 2（邻居数足够），但精确年龄下完整片段只容许唯一的家长
  映射；把 12 岁孩子粗化到 5 年带（10–14，代价 1）后第二个家长候选才出现。

## 运行方法

要求 Python 3.11+，仅使用标准库，无需安装任何依赖：

```bash
python3 -m unittest discover -s tests -v
```

隔离模式运行（不读取用户站点包与环境变量）。注意 Python 3.11 的 `-I`
隐含 `-P`，不会把当前目录加入导入路径，需要用 `-t .` 显式声明包所在的
顶层目录：

```bash
python3 -I -m unittest discover -s tests -t . -v
```

快速查看题面样例：

```python
from family_privacy import local_neighbor_demo, enumerate_embeddings

demo = local_neighbor_demo()
print(demo.local_out_degree)          # A、D 出度均为 2
print(demo.exact_age_embeddings)      # 精确年龄下唯一家长映射
print(demo.plan.cost)                 # 1
print(enumerate_embeddings(demo.snippet, demo.plan.published_graph))
```

## 验证范围

测试套件（52 个用例）基于本地合成数据，覆盖：

- **正常场景**：零代价发布、年龄粗化、隐边、关系标签匹配、候选数统计、
  多片段独立评估、匿名编号与匿名家庭编号的输出形状。
- **边界场景**：1–9 人限制（九人通过、十人拒绝）、空图/空片段、自环、
  悬边、重复边、重复 id、布尔年龄拒绝、`k` 超过顶点数、片段角色数超过
  图规模、年龄区间开闭边界与粗化桶边界。
- **交错场景**：
  - 边方向反向不匹配、关系标签不符、已知无边排除、未知边承载任意声称；
  - 家庭相等/不等约束、无家庭顶点不能承载带家庭键角色；
  - 同名不同人仍强制单射；
  - 同意公开边禁止隐去（隐边能解决问题时仍判不可行）及其对照实验；
  - 年龄粗化与隐边两条路径的代价择优；
  - 九人满规模分支限界压力（另见下文实测）。

### 实测证据

- `python3 -m unittest discover -s tests`：52 个用例全部通过；
  `python3 -I -m unittest discover -s tests -t .` 隔离模式同样全部通过。
- 九人规模本地压测（临时脚本，不属于发布包）：
  - 九人完全有向图（72 条边）、两角色各要求 9 候选：约 1 毫秒返回，
    零代价方案；
  - 九人无边图、四角色片段：枚举出 9P4 = 3024 个合法映射，约 15 毫秒；
  - 九人九边环、年龄全不同且片段为窄区间 (40,42) 要求 9 候选：必须深层
    粗化（最优总代价 46，用到 10 年带/代际/全寿命三层），约 5 毫秒。
- 关键语义修复均由失败断言驱动后复测通过：无 `required_candidates` 的
  角色若零候选也判不可行（防止“严格配置零嵌入、宽松配置靠未知边嵌入”
  的误判）。

## 明确不做的事

- 不生成、执行任何利用/入侵/攻击/规避载荷，不做指纹或去匿名化攻击。
- 不联网、不读凭据、不上传任何材料、不安装第三方依赖。
- 名字不参与匹配也不发布；库不提供“把同名角色合并”的能力。
- 片段不支持“已知无边”否定约束之外的诱导子图语义：公开图的额外边
  按设计不排除片段映射。
