# 认证配对短语码本生成器（auth_codebook）

两台受管终端当面配对时各自朗读一条短语，由听者确认。本包为认证组件
生成**最大安全短语子集**：在小词表、可听混音节、每条听感允许一次漏读或
重复、多种方言切词模式的约束下，保证任意两条入选短语的所有合法听感都可
区分，并排除「只听到前两段前缀就提前确认成另一条完整短语」的误认。

## 规格（由题面落实的自洽模型）

### 1. 小词表与混淆类（`auth_codebook.perception.ConfusionMap`）

- 词表是合成音节名的有序序列，如 `["a", "b", "c"]`；
- `confusable_groups` 声明可能互相听混的音节组；同组成员归入同一
  *混淆类*，类 id 按「组首音节在词表中的位置」稳定分配；未入组音节
  各自成类；
- 听者只能感知混淆类序列：两条听感的类 id 元组相同即不可区分。

### 2. 合法听感（`legal_perceptions`）

对音节序列 `s_1...s_n` 枚举：

1. 无编辑（exact）；
2. 至多一次**漏读**（skip，删除某个音节，共 n 条）；
3. 至多一次**重复**（repeat，某个音节连读两次，共 n 条）。

类元组相同的听感去重并保留最先枚举（编辑最少）的一条；每条听感携带
逐位合成音节与所用 `Edit`，可直接重放。唯一音节被漏读得到的**空听感
（沉默）**仍保留在枚举中供审计，但不参与冲突匹配——零音节无法确认短语。

### 3. 方言模式与切词（`auth_codebook.segmentation`）

一次朗读固定一种模式。模式策略：

| 策略 | 含义 |
| --- | --- |
| `"as_words"` | 按候选自身的词边界切分 |
| `"pairs"` | 双音节切词（要求偶数音节，否则报错） |
| `"whole"` | 整句不切，只有一个词 |
| 整数序列 | 显式每段音节数，和必须等于音节总数 |

边界统一表示为不含总长度的前缀累计音节数，如词长 `(2,3,1)` → `(2,5)`。
漏读/重复作用于音节序列后，边界按编辑位置同步调整（词尾重复并入同词，
漏读产生的空词边界去重）。

### 4. 冲突判定（`auth_codebook.conflict`）

只对输入给定的允许组合 `(朗读端模式, 听者模式)` 判定：

- **full_full（完整短语误认）**：两条完整短语存在类元组相同的合法听感，
  且听者模式下的调整后切词边界相等；
- **prefix_full（提前确认误认）**：候选在朗读端模式下至少有三段时，
  其前两段*真前缀*的某条合法听感类元组等于另一条完整短语的某条合法
  听感（两个方向都检查）。前缀即整句（候选仅一到两段）时不产生此类
  冲突，因为那等同于完整短语确认，必须走 full_full 的边界相容检查。

每个冲突对保存一条确定性的 `ConflictWitness`（按允许组合顺序、
编辑最少优先选取），`replay_witness` 可把它展开成逐音节重放记录。

### 5. 最大安全子集（`auth_codebook.selector` / `generator`）

冲突图上求满足各**节奏类**（候选自身词长元组）最低配额的最大独立集。
候选至多 18 条，使用带上界剪枝的穷举 DFS（2^18，实测 <1 ms）；
可行解优先于不可行解，同大小按候选编号升序字典序决胜。不可行时返回
最大独立集并在 `quota_shortfall` 中报告各类缺口。

每条被排除候选给出 `ExclusionReason`：

- `conflict`：与某条入选候选冲突，附完整见证；
- `quota_tradeoff`：与入选候选冲突，且所在节奏类配额已由其他候选满足；
- `infeasible_quota`：配额在当前冲突图下无法同时满足。

## 公开 API

```python
from auth_codebook import (
    Candidate,          # Candidate(candidate_id, words)
    ConfusionMap,       # ConfusionMap(vocabulary, confusable_groups)
    generate_codebook,  # 主入口，返回 CodebookResult
    replay_witness,     # 单条见证 -> 逐音节重放 dict
)
```

`generate_codebook(candidates, vocabulary, confusable_groups=(),
modes=None, allowed_pairs=(), rhythm_quotas=None)` 的 `Candidate.words`
中，字符串按字符拆为单音节（如 `"ac"` → 两个音节、节奏 `(2,)`），
序列元素用于多词短语（如 `[["e"], ["f"]]` → 节奏 `(1,1)`）。

`CodebookResult` 字段：`selected`、`excluded`、`conflicts`、
`witnesses`、`rhythm_of`、`feasible`、`quota_shortfall`、
`candidate_count`，以及 `result.replay(confusion)` 批量重放。

### 最小示例

```python
from auth_codebook import Candidate, generate_codebook

result = generate_codebook(
    candidates=[
        Candidate(0, ["ac"]),   # 短语 a-c，一个词两个音节
        Candidate(1, ["bc"]),   # a/b 可能听混 -> 与 0 冲突
        Candidate(2, ["ef"]),
    ],
    vocabulary=["a", "b", "c", "d", "e", "f"],
    confusable_groups=[["a", "b"], ["c", "d"]],
    modes={"plain": "as_words"},
    allowed_pairs=[("plain", "plain")],
)
print(result.selected)                  # (0, 2)
print(result.excluded[0].reason)        # conflict
print(result.excluded[0].witness.kind)  # full_full
```

## 运行方法

需要 Python 3.11.6，仅使用标准库，无第三方依赖、无网络访问。

```bash
python3 -m unittest discover -s tests -v
```

隔离模式（忽略环境变量与用户站点包）同样通过：

```bash
python3 -I -m unittest discover -s tests -v
```

## 验证范围

共 63 个单元/集成测试（`tests/`），全部基于本地合成音节数据：

- `test_perception.py`：混淆类稳定分配、非法词表/混淆组拒绝、
  听感枚举顺序与去重、漏读/重复的产出与长度、空听感、边界随编辑调整；
- `test_segmentation.py`：四种切词策略、边界累计、前两段截断、
  奇偶与长度和校验；
- `test_selector.py`：无冲突全选、编号决胜、配额强制纳入、不可行
  配额与缺口、剪枝正确性，以及 40 组随机图上与暴力枚举（2^n）的
  结果逐例对照；
- `test_conflict.py`：听混/漏读/重复导致的 full_full、边界不匹配
  阻断、真前缀 prefix_full（含反向与带编辑情形）、模式组合限定、
  朗读端模式决定前缀切点、沉默不产生冲突、逐音节重放自洽；
- `test_generator.py`：端到端选择与排除依据、配额取舍、不可行配额、
  非连续编号排序、18 条上限与第 19 条拒绝、输入校验、重放；
- `test_integration.py`：8 候选 × 3 模式 × 3 允许组合的交错场景，
  验证独立性、配额、选择/排除不重不漏、重放两侧类序列一致、
  运行顺序无关的确定性、跨模式组合、不可行配额路径。

### 边界与交错情况覆盖

- 单音节短语的重复、漏读为空听感；
- 候选仅一到两段时 prefix_full 不适用、只走 full_full；
- 漏读使相邻词边界重合（空词去重）、重复落在词尾并入同词；
- 同一序列不同词长在 `as_words` 下安全、在 `whole` 下冲突；
- 双方各一次编辑（skip/repeat）组合出的碰撞；
- 配额可行与数学上不可行两条路径；同大小独立集的编号字典序决胜。

## 安全说明

本组件只实现题面规定的**防御性**可区分性判断：枚举的是听者可能产生的
混淆听感，用于排除危险短语；不生成、不执行任何利用、入侵或规避载荷，
不访问网络、不读取凭据、不安装依赖。
