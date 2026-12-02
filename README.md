# 涉密会议纪要逐段脱敏放行检查（dlp_release）

纯 Python 3.11.6 标准库实现，无第三方依赖。场景：涉密终端把双语（A 版中文
原文 / B 版英文译文）会议纪要送到公开区前，依据发言人授权逐段判断哪些片段
可以放行、哪些必须遮盖；必留结论无法安全公开时整份拒绝外发。

## 判定规则（对应题面）

1. **候选对齐与来源使用**：每套 `Alignment` 给出 A→B 的逐词配对 `pairs`
   以及 B 词元对 A 版来源的跨句引用 `references`。一个配对片段实际使用的
   来源 = 配对中的 A 词元位置 ∪ 该 B 词元引用到的全部 A 位置（来源编号即
   A 版 1-based 词元位置）。
2. **保守并集（任一候选未授权即遮盖）**：一个片段只有在**每一套**候选对齐
   下用到的来源全部属于授权集合时才可放行。
3. **段的合法性**：每段在两版各占一个闭区间，段内词元在每套对齐下构成双射
   对应；各段保留原序、互不重叠；不得跨越断句点（`breaks_after_*`），不得
   拆开不可拆短语（`phrases_*`，短语要么整体在段内、要么完全不出现）。
4. **择优**：所有必留结论（`Mandatory`，两版分别给出）都能被合法段覆盖时，
   先最大化保留来源的总权重（**同一来源只计一次**），再最小化段数；否则
   `released=False`，整份拒绝外发。
5. **内审归因**：返回所有候选对齐中被引用但未授权的来源编号（升序）。

所有公开位置均为 **1-based**，区间均为**闭区间**。

## 公开 API

包入口 `dlp_release`：

| 名称 | 说明 |
| --- | --- |
| `Document(tokens_a, tokens_b, breaks_after_a, breaks_after_b, phrases_a, phrases_b)` | 两版词元、断句位置（该词元之后断句）、不可拆短语（位置集合的元组） |
| `Alignment(candidate_id, pairs, references=())` | 一套候选对齐；`pairs` 为 `(pos_a, pos_b)`，`references` 为 `(pos_b, source_pos_a)` |
| `Mandatory(positions_a, positions_b)` | 两版必须公开的结论词元位置 |
| `ReleaseRequest(document, alignments, authorized_ranges, source_weights, mandatory)` | 完整输入；`authorized_ranges` 为授权闭区间元组，`source_weights` 缺省来源默认权重 1.0 |
| `evaluate(request) -> ReleaseDecision` | 执行放行检查 |
| `same_position_alignment(candidate_id, size, references=())` | 构造 `(1,1),(2,2),…` 同位置配对的对齐 |

`ReleaseDecision` 字段：`released`、`intervals_a`、`intervals_b`（可公开闭区间，
按原序、互不重叠）、`unauthorized_sources`（未授权来源编号，升序）、
`retained_sources`、`retained_weight`、`segment_count`、`reason`。

### 题面场景的构造

```python
from dlp_release import Document, Mandatory, ReleaseRequest, evaluate, same_position_alignment

doc = Document(
    tokens_a=("她", "发言", "林岚", "确认"),
    tokens_b=("Ms Lin", "spoke", "She", "confirmed"),
    breaks_after_a=frozenset({2}),       # 两版都在第 2 个词元后断句
    breaks_after_b=frozenset({2}),
    phrases_a=(),
    phrases_b=(frozenset({1}),),         # Ms Lin 不可拆（整体不可分割的词元单位）
)
alignments = (
    same_position_alignment("cand-1", 4),
    same_position_alignment("cand-2", 4, references=((1, 3),)),  # 英文1 回指中文3
)
request = ReleaseRequest(
    document=doc,
    alignments=alignments,
    authorized_ranges=((1, 2), (4, 4)),  # 只准公开来源 1、2、4
    source_weights={1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0},
    mandatory=Mandatory(frozenset({2, 4}), frozenset({2, 4})),  # 必留“发言”“确认”
)
decision = evaluate(request)
# decision.released is True
# decision.intervals_a == decision.intervals_b == ((2, 2), (4, 4))
# decision.unauthorized_sources == (3,)
```

撤回来源 4（`authorized_ranges=((1, 2),)`）后，必留位置 4 无法被任何合法段
覆盖，`evaluate` 返回 `released=False`、空区间、`unauthorized_sources=(3, 4)`。

## 运行方法

```bash
# 单元测试（要求命令）
python3 -m unittest discover -s tests -v

# 题面故事手工复现（隔离模式，不读取用户 site 包/环境变量）
python3 -I scripts/demo_story.py
```

## 验证范围（实测，非推断）

`tests/test_dlp_release.py` 共 16 个测试，实测全部通过：

- **题面故事（3 个）**：授权 {1,2,4} 时两版放行闭区间 `[2,2]`、`[4,4]`，
  未授权来源归因为 `(3,)`；撤回来源 4 后整份拒绝、未授权来源 `(3,4)`；
  无必留约束时提前点名（英文 1 回指来源 3）同样导致位置 1 被遮盖。
- **边界与约束（6 个）**：空授权、全授权单段合并、断句强制切段、多词元
  不可拆短语不可被区间边界拆开、跨句引用拦截、多候选保守并集（一个候选
  污染即遮盖）。
- **择优规则（3 个）**：高权重来源优先于段数最少、同一来源跨段只计一次
  权重、权重并列时段数最少（连续安全词元合并为极大段）。
- **输入校验（3 个）**：授权区间越界/非法、对齐中位置重复配对、区间展开
  工具函数。
- **随机合成数据 × 暴力交叉验证（1 个，内含 120 组随机实例）**：随机生成
  词元数 2–5、断句、不可拆短语、1–3 套对齐（含随机跨句引用）、授权子集、
  随机权重与必留位置；主规划器（带剪枝搜索）与独立的暴力子集枚举
  `_brute_force_plan` 在每组实例上的（保留权重, 段数）最优结论一致，且
  `evaluate` 的端到端放行/拒绝结论一致。

未覆盖项说明：实现面向题面给定的小规模纪要（枚举全部合法段后搜索），
未对超大词元规模做专门的性能工程；安全判断只实现题面规定的防御性授权
判定，不包含任何利用/攻击载荷。
