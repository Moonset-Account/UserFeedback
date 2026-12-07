# 离线可轮换检索代号编码表生成器

面向档案库“给高频词分配多个可轮换检索代号、降低外包存储方从代号频数认出原词风险”的需求，
实现一个**纯 Python 标准库、离线运行**的编码表生成器。它对小实例求满足全部约束的
**最优可行分配**：在代号向量必须被足够多不同原词共享的隐私约束下，最小化最常见代号的
总频数，并产出编码后的分类计数与逆向查询表，使读者展开代号后能逐类精确还原原词总数。

- 运行环境：Python 3.11.6（仅用标准库，无需安装任何依赖，不联网）
- 测试命令：`python3 -m unittest discover -s tests -v`
- 入口模块：[`codebook.py`](codebook.py)
- 示例输入/输出：[`examples/bridge_spec.json`](examples/bridge_spec.json)、
  [`examples/bridge_result.json`](examples/bridge_result.json)

---

## 1. 题面到形式化模型的对应

设原词集合为 \(W=\{w_0,\dots,w_{n-1}\}\)，文档类别数为 \(C\)。

| 题面概念 | 本实现的形式化 |
| --- | --- |
| 每个原词在各类文档的出现次数 | 非负整数向量 \(a_w=(a_{w,0},\dots,a_{w,C-1})\) |
| 可用代号个数 | 代号池上限 \(N\)，代号 ID 为 `0..N-1`，实际发出 \(m\le N\) 个 |
| 每次查询能展开的最大代号数 | \(M\)：每个原词至多分配 \(M\) 个代号片段 |
| 指定的共享原词数量 | \(K\)（API 参数 `min_words_per_vector`） |
| 代号只属于一个词 | 每个代号有唯一 `codeword_owner`，且只出现在一个原词的展开表中 |
| 外部可见每个代号的类别频数向量 | `codeword_vectors[cid] = v_c ∈ Z_{\ge0}^C` |
| 每个用过的向量至少出现在 \(K\) 个不同原词上 | 对每个不同向量值 \(v\)，拥有 \(v\) 的代号所属不同原词数 \(\ge K\) |
| 最小化最常见代号的总频数 | 目标 \(\min\ \max_c \|v_c\|_1\)（\(\|v_c\|_1=\sum_j v_{c,j}\)），结果记为 `bottleneck` |
| 展开后逐类还原原词总数 | 对每个词 \(w\)，其展开代号向量之和分量等于 \(a_w\) |

编码方式是**频数划分**：原词 \(w\) 的计数向量被拆成 \(d_w\le M\) 个非负整数片段
\(v_{w,1},\dots,v_{w,d_w}\)，每个片段对应一个代号，且

\[
\sum_{r=1}^{d_w} v_{w,r}=a_w \quad\text{（逐类别相等）}.
\]

因为代号专属一个词、编码计数就是各片段向量，读者查询 \(w\) 时展开逆向查询表中属于
\(w\) 的全部代号并求和，即可逐类还原 \(a_w\)。同一词的多个代号构成可轮换代号池；
离线生成的表是轮换策略与查询展开的依据。

### 约定与边界语义

- `codeword_count=N` 是**代号池上限**：允许只使用 \(m<N\) 个代号（优化器会在
  “更多代号 → 更小瓶颈”与预算之间寻找最优）。结果同时给出 `used_codewords`。
- 总计数为 0 的词不产生代号，逆向查询表中对应空列表，`decode` 返回零向量。
- 空输入或所有词计数全为 0 时，共享约束对“未使用向量”空真，返回
  `status="optimal", bottleneck=0` 的空编码。
- 约束无解（如 \(K\) 大于正计数词数、\(N\) 小于正计数词数、或搜索穷尽仍无分配）时，
  返回 `status="infeasible"` 并在 `message` 说明，**不**抛异常；只有输入非法
  （负数、维度不一致、参数非正等）才抛 `CodebookError`。
- 搜索步数预算耗尽时返回 `status="limit"`（不冒充最优或不可行结论）。

> 隐私性质精确对应题面的“向量 \(K\)-原词共享”约束：旁观者看到任一已用频向量时，
> 该向量至少落在 \(K\) 个不同原词的代号上。逆向查询表/归属映射属于档案库与读者侧的
> 秘密，不应随编码计数对外发布；这是约束本身，不是密码学保证。

---

## 2. 目录结构

```
workspace/
├── codebook.py                     # 公开实现：求解器、校验器、CLI
├── README.md                       # 本文件
├── examples/
│   ├── bridge_spec.json            # 合成示例输入（交错共享场景）
│   └── bridge_result.json          # 由 CLI 实际生成的输出
└── tests/
    ├── oracle.py                   # 独立暴力预言机（测试专用，非公开 API）
    ├── test_codebook.py            # 手算场景、边界、校验、序列化、CLI
    ├── test_optimality_oracle.py   # 与独立预言机对拍 + 种子随机不变量 fuzz
    └── test_readme.py              # 文档完整性守卫
```

---

## 3. 运行方法

### 3.1 运行全部测试

在工作区根目录执行（题面指定命令）：

```bash
python3 -m unittest discover -s tests -v
```

只跑某个模块：

```bash
python3 -m unittest tests.test_codebook -v
python3 -m unittest tests.test_optimality_oracle -v
```

测试只使用本地合成数据，不访问网络、不接触真实账户或外部系统，也不安装依赖。

### 3.2 命令行生成编码表

输入 JSON 形如（见 `examples/bridge_spec.json`）：

```json
{
  "word_vectors": {
    "wA": [4, 0],
    "wB": [0, 4],
    "wC": [2, 2],
    "wD": [2, 2]
  },
  "codeword_count": 8,
  "max_expansion": 2,
  "min_words_per_vector": 2
}
```

运行：

```bash
python3 codebook.py --input examples/bridge_spec.json --output examples/bridge_result.json
```

不加 `--output` 时结果 JSON 打到标准输出，摘要打到标准错误。可选 `--node-limit N`
设置搜索步数预算。退出码：`0`=最优、`2`=不可行、`3`=搜索预算耗尽。

示例场景的实际结果（`examples/bridge_result.json`）：最优瓶颈 `2`，发出 8/8 个代号，
编码向量只有 `[2,0]` 与 `[0,2]` 两种，分别由 3 个不同原词共享；每个词展开不超过 2 个
代号且逐类求和等于原向量。

### 3.3 Python API 快速示例

```python
from codebook import generate_codebook

wv = {
    "wA": (4, 0), "wB": (0, 4),
    "wC": (2, 2), "wD": (2, 2),
}
result = generate_codebook(
    word_vectors=wv,
    codeword_count=8,          # N：可用代号池上限
    max_expansion=2,           # M：每次查询最多展开的代号数
    min_words_per_vector=2,    # K：每个用过的向量至少出现于 K 个不同原词
)

print(result.status, result.bottleneck, result.used_codewords)
# optimal 2 8

report = result.verify()       # 内置全量不变量审计
assert report.ok, report.errors

for word, original in wv.items():
    assert result.decode(word) == tuple(original)  # 逐类精确还原

import json
print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
```

---

## 4. 公开 API

### `generate_codebook(word_vectors, codeword_count, max_expansion,
                      min_words_per_vector=1, *, node_limit=None) -> CodebookResult`

离线生成最优编码表。

- `word_vectors`：`{原词: [各类计数...]}` 映射；也接受向量序列
  `[[...], ...]`，此时自动命名为 `word-0, word-1, ...`。所有向量维度必须一致，
  计数必须为非负整数。
- `codeword_count`（N）、`max_expansion`（M）、`min_words_per_vector`（K）：
  均为 ≥1 的整数。
- `node_limit`：可选的搜索步数（片段枚举递归 + 回溯节点）上限；省略时使用内部保守
  守卫 `_DEFAULT_SEARCH_STEP_LIMIT=1_000_000`，超限时返回 `status="limit"`。

### `CodebookResult`（dataclass）

| 字段 / 方法 | 含义 |
| --- | --- |
| `status` | `"optimal"` / `"infeasible"` / `"limit"` |
| `word_vectors` | 归一化后的原词向量 |
| `codeword_count_limit` / `max_expansion` / `min_words_per_vector` | 输入参数回显 |
| `codeword_vectors: dict[int, tuple[int,...]]` | **编码后的分类计数**：代号 ID → 可见频向量 |
| `reverse_query_table: dict[str, list[int]]` | **逆向查询表**：原词 → 查询展开的代号 ID 列表（长度 ≤ M） |
| `codeword_owner: dict[int, str]` | 代号 → 唯一所属原词 |
| `vector_support: dict[tuple[int,...], tuple[str,...]]` | 每个已用向量 → 拥有它的不同原词（排序元组） |
| `bottleneck` | 证明的最优值 \(\min\max_c\|v_c\|_1\)（不可行/超预算时为 `None`） |
| `used_codewords` | 实际发出的代号数 |
| `search_nodes` | 实际消耗的搜索步数 |
| `message` | 状态说明 |
| `decode(word) -> tuple[int,...]` | 对该词展开代号向量求和，逐类还原原词总数 |
| `verify() -> VerificationReport` | 运行全部约束审计（见下） |
| `to_dict() -> dict` | JSON 可序列化投影，键包括 `status`、`bottleneck`、`codeword_count_limit`、`max_expansion`、`min_words_per_vector`、`word_vectors`、`encoded_category_counts`（即编码后的分类计数：代号 ID 字符串 → 向量）、`reverse_query_table`、`codeword_owner`、`vector_support`（`[{"vector":..., "words":...}]`） |

### `verify_codebook(result) -> VerificationReport`

独立复核以下检查并返回 `VerificationReport(ok, errors, checks, bottleneck,
used_codewords)`：

1. 输入与编码向量类别维度一致、计数为非负整数；
2. 代号 ID 均在 `[0, N)` 内且发出数 ≤ N；
3. 每个原词的展开长度 ≤ M、ID 无重复；
4. 展开向量逐类求和**精确等于**原词计数（无近似）；
5. 所有代号在各原词展开表中恰好出现一次（划分完整且不重叠）；
6. `codeword_owner` 与展开表互相一致（代号专属一个词）；
7. 每个已用向量的不同支持原词数 ≥ K；
8. 报告的 `bottleneck` 与分配中实际最大代号总频数一致、`used_codewords` 一致。

### 其他公开对象

- `enumerate_decompositions(target, cap, max_pieces, budget=None)`：枚举把一个计数
  向量拆成至多 `max_pieces` 个、每个 L1 ≤ `cap` 的正片段的全部规范多重集。
- `CodebookError`：输入非法时抛出的 `ValueError` 子类。
- `main(argv=None)`：CLI 入口，可在测试中以参数数组直接调用。

---

## 5. 算法与最优性说明

问题是组合约束优化，本实现针对题面指定的**小实例**给出精确解，过程为：

1. **下界**：\(LB=\max_w\lceil\|a_w\|_1/M\rceil\)（一个词至多 M 个片段，故必有片段
   总频数不小于该值）。
2. **瓶颈递增扫描**：对 \(B=LB,LB+1,\dots,\max_w\|a_w\|_1\)，判断是否存在所有片段
   L1 ≤ B 的可行分配。可行性关于 B 单调，因此**第一个成功的 B 即全局最优**。
3. **片段枚举**：对每个词枚举其向量在 cap B、件数 ≤ M 下的全部规范划分
   （按片段下标非递减递归，天然去重并允许重复片段）。
4. **约束回溯 CSP**：按“可选划分最少”的顺序逐词选择；状态记录每个向量已被哪些词
   支持（位掩码）与已用代号数；带记忆化失败状态、代号总数下界剪枝，以及
   “当前不足 K 的向量，剩余可能含该向量的词数也补不齐 K”的可靠性剪枝；
   选项排序优先复用尚缺支持的共享向量以快速找到可行解。
5. 任一 cap 的搜索都是**穷尽**的：所有合法片段划分都被枚举，所有词选择组合都被
   搜索（剪枝均为可靠剪枝），所以穷尽失败可判定该 cap 不可行；在 \(B=\max_w\|a_w\|_1\)
   时 cap 不再附加限制（单词整片 \(a_w\) 永远合法），故此轮失败即整个实例不可行。

复杂度为指数级（枚举/回溯随词数、类别数、计数上限与 M 增长），与题面“对小实例求
可行分配”的定位一致。实测在本仓库测试规模（手算实例 ≤4 词；随机不变量 ≤6 词、
3 类、计数 ≤3）下全套测试约 0.4 秒。更大输入可设置 `node_limit` 获得
`status="limit"` 的快速失败，而不会返回未经证明的“最优”。

---

## 6. 验证范围与实测证据

以下均为本工作区中**实际执行**的结果（Python 3.11.6，macOS，纯本地合成数据）。

### 6.1 官方测试命令

```bash
python3 -m unittest discover -s tests -v
# Ran 25 tests in ~0.4s — OK
```

覆盖情况：

- `tests/test_codebook.py`（21 个用例）：正常编码/还原全链路；下列手算场景的精确
  最优值；边界（K=1、K=n、M=1、N 收紧、零计数词、空输入、序列输入命名、搜索预算）；
  非法参数/非法向量；`to_dict` JSON 往返；CLI 进程内调用与子进程冒烟。
- `tests/test_optimality_oracle.py`（3 个用例）：
  - 15 个手算场景与 `tests/oracle.py` 的**独立暴力预言机**逐一比对最优值/可行性；
  - 80 个固定种子（`20261208`）微型随机实例与预言机对拍，测试内断言至少 40 组有效
    比较（独立运行同一参数扫描的实际输出为 `compared=80 skipped=0`，全部一致）；
  - 150 个固定种子（`48831`）中等随机实例（1–6 词、1–3 类、计数 0–3、随机
    N/M/K）的结构不变量 fuzz：所有 `optimal` 结果均通过 `verify()` 且 `decode`
    逐类相等，套件中同时出现可行与不可行分支。
- `tests/test_readme.py`（1 个用例）：守卫 README 对 API、命令与验证范围的记录。

### 6.2 关键手算场景（断言的期望值均经实际运行与预言机双重确认）

| 场景（合成数据） | N/M/K | 实测状态与最优瓶颈 | 关键断言 |
| --- | --- | --- | --- |
| 交错桥：`(4,0),(0,4),(2,2),(2,2)`，两类混合词桥接共享轴向量 | 8/2/2 | `optimal B=2`，用 8 代号 | 仅用 `(2,0)`、`(0,2)`，各由 3 词共享；逐类还原 |
| 同上但代号池收紧 | 7/2/2 | `infeasible` | 约束迫使最少 8 个片段（预言机同判 None） |
| 三类别循环交错：4 词=4 个三类别模板两两之和，每模板恰由 2 词使用 | 8/2/2 | `optimal B=3`，用 8 代号 | 达到 \(\lceil 6/2\rceil=3\) 下界；N=7 不可行 |
| 三类共享链梗阻：`(0,2,0),(1,0,1),(1,1,0)` | 9/3/2（及 12/4/2） | `infeasible` | 支持要求沿类别链传播，末端单位向量只能被 1 词支持 |
| 单类别预算权衡：`[4],[4],[2],[2]` | 6/2/2 | `optimal B=2`，用 6 代号 | 片段 `(2,)` 被 4 词共享 |
| 同例收紧池 | 5/2/2 | `optimal B=4`，用 4 代号 | 两个计数 4 的词只能保持整片 `(4,)` 并两两共享 |
| N 与 M 交互：`[7],[5]` | 4/3/1 | `optimal B=4`，用 4 代号 | 孤立看 M=3 可到 B=3，但 N=4 迫使 B=4 |
| K=1 轴拆分：`(6,0),(0,6)` | 4/2/1 | `optimal B=3` | 各拆为两个 `(3,0)`/`(0,3)` |
| 同上每词仅 1 代号 | 2/2/1 | `optimal B=6` | 无法拆分，瓶颈=原词最大总数 |
| M=1 同向量分组：两对 `(1,1)` 与 `(2,0)` | 4/1/2 | `optimal B=2` | 每组同向量≥2 词 |
| M=1 含孤立项 `(2,0)` | 3/1/2 | `infeasible` | M=1 无法拆分独有向量 |
| K=n 成比例：`(2,2),(4,4)` | 3/2/2 | `optimal B=4`，用 3 代号 | 共享 `(2,2)`，第二词用两份 |
| K=n 不成比例：`(3,1),(1,3)` | 4/2/2 | `infeasible` | 每词≤2 片段且所有向量须两词共享，无解 |
| 全零词 / 空输入 | 任意 | `optimal B=0` | 空展开通过 `verify()` |
| `node_limit=1` 的桥实例 | 8/2/2 | `limit` | 预算机制确定性触发，不产出伪最优 |

### 6.3 独立预言机与规模探针

- `tests/oracle.py` 用**另一套**枚举（按件数枚举带标签向量分布并规范化）与全局 DFS
  （无 cap 扫描、无记忆化）计算同一模型的真实最优；它与主求解器在上述 15 个手算
  场景和 80 个随机微例上结论完全一致。
- 规模探针（非正式测试，仅用于确认行为边界）：6 词×3 类、计数 ≤5、N=20/M=3/K=2
  的随机实例在约 6 ms、约 1.8k 回溯步内求得 `B=3` 并通过审计；8 词×3 类更紧实例
  在 200k 步预算处返回 `limit`；10 词×4 类、计数 ≤10 的高组合度输入在显式
  `node_limit=300000` 下约 0.8 s 返回 `limit`（枚举递归已计入同一预算），不会挂起或
  返回未证明答案。

### 6.4 未覆盖 / 限制（如实说明）

- 精确求解器是指数级算法，验证集中在题面“小实例”尺度；更大规模应使用
  `node_limit` 预算或在外部做分批/启发式扩展（本仓库未声称提供大规模近似最优器）。
- 验证全部基于合成数据与本地断言；没有、也不会对真实档案数据、真实存储方或外部
  服务做任何访问。本实现只包含题面规定的防御性编码/约束判断逻辑，不含任何攻击、
  利用或绕过代码。

---

## 7. 合规说明

本项目是离线的防御性隐私编码工具：仅实现“频数划分 + 向量 \(K\)-原词共享 +
展开精确还原”的生成与校验，用于降低代号频数的可识别性。所有测试输入均为程序生成的
合成计数；运行过程不联网、不读取凭据、不安装依赖、不生成或执行任何攻击载荷。
