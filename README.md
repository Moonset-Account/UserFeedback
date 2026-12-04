# 封后串封核对器（sealing_audit）

保密印务在**封好信以后**核对是否串封。复核岗位只能看到页签与封套扫描记录，
不能拆封、不能看正文、不能看收件人姓名。本核对器在这些可见证据上做约束求解，
对 **10 张以内**的一批材料给出题面要求的三种结论，或在无任何相容装封时单列冲突。

## 核对规则（题面建模）

一张**相容装封**是把全部实体页分配到各封套的一种方式，必须同时满足：

1. 每张实体页在整批中**恰好使用一次**；
2. 同一份文件的页在**同一个封套内部**保持页序（文件可以跨封套拆分，
   跨封套不要求全局先后）；
3. 不能拆开的连续折页束整体进入同一个封套，束内顺序固定；
4. 每个封套满足扫描记录：总张数（实体页单位）、前页签可能对应首页、
   后页签可能对应末页（页签可能对应多个候选页）。

把每个封套与对应收件人的**应有页序**逐位置比较，完全一致才算该装封正确，
否则为串封。结论：

| 结论常量 | 含义 |
| --- | --- |
| `ALL_CORRECT` | 所有相容装封都正确 |
| `ALL_MISINSERTED` | 所有相容装封都串封 |
| `INSUFFICIENT_EVIDENCE` | 既有正确也有串封的相容装封，证据不足 |
| `CONFLICT` | 不存在任何相容装封，返回单列 `ConflictRecord` |

证据不足时，`rescan_positions` 只列出每个封套**需要补扫的内部页签位置**
（从 1 开始的封内位置序号；首尾页签已可见，不列入；位置在所有相容装封中
实体页唯一确定的也不列入）。检验台输出中**没有任何正文或收件人姓名字段**，
收件人标识不进入 `AuditResult`。

## 公开 API

包名 `sealing_audit`，无第三方依赖，标准库即可运行（Python 3.11）。

```python
from sealing_audit import audit_dict, AuditResult, ValidationError
from sealing_audit import (
    ALL_CORRECT, ALL_MISINSERTED, INSUFFICIENT_EVIDENCE, CONFLICT,
)

result: AuditResult = audit_dict(data)      # data 为下方结构的纯字典
result.verdict                              # 四种结论之一
result.compatible_packing_count             # 相容装封总数
result.correct_packing_count                # 其中与应有页序一致的数量
result.misinserted_packing_count            # 串封数量
result.rescan_positions                     # {"封套编号": (补扫位置, ...)}
result.envelope_positions                   # 每位置在相容装封中的可能实体页
result.conflict                             # 仅 CONFLICT 时非空
result.to_dict()                            # 可直接 json.dumps 的纯字典
```

也可以分步使用：`problem_from_dict(data)` 校验并返回不可变 `Problem`，
再用 `audit_problem(problem)` 求解。输入不满足题面前提时抛
`sealing_audit.ValidationError`（`ValueError` 子类）。

### 输入字典结构

```json
{
  "pages": [
    {"page_id": "p1", "document_id": "D1", "doc_index": 1}
  ],
  "tab_candidates": {
    "t1": ["p1", "p3"]
  },
  "bundles": [
    {"bundle_id": "b1", "page_ids": ["p2", "p3"]}
  ],
  "recipients": [
    {"recipient_id": "r1", "expected_page_ids": ["p1", "p2"]}
  ],
  "envelopes": [
    {"envelope_id": "E1", "front_tab": "t1", "back_tab": "t2", "sheet_count": 2}
  ]
}
```

* `recipients` 与 `envelopes` 按下标一一对应；`recipient_id` 仅用于输入侧
  组织应有页序，不会出现在核对结论中。
* 所有标识都是不透明字符串；`doc_index`、`sheet_count` 为整数。
* 校验前提：页编号与文件内页序唯一；页签候选必须引用存在的页且非空；
  折页束同文件、连续、不重叠、至少两页；应有页序恰好覆盖全部实体页一次且
  封内保持各文件页序；封套数等于收件人数；各封套张数之和等于实体页总数；
  材料总数不超过 10 张。

## 求解方法

先把折页束预聚合成不可拆**单元**（单页或整束），再做两层记忆化搜索：

* 封套内 DFS：按总张数、首尾页签、封内同文件页序、单元不可拆枚举可行排列；
* 跨封套 DP：以 `(封套下标, 剩余单元集合)` 为记忆键拼接全部相容装封，
  同时聚合装封计数、正确装封计数和每个页签位置的可能实体页集合。

不显式展开全排列：10 张材料、10 个独立文件、页签全含混的最坏情形
（10! = 3,628,800 种装封）在本机约 0.03 秒内完成。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

合成数据演示（不联网、不读外部文件）：

```bash
python3 examples/demo.py
```

## 验证范围（tests/）

全部使用本地合成数据，共 47 个用例：

* `test_verdicts.py`：三种结论与冲突的端到端用例——唯一页签钉死正确装封、
  折页束消歧、全串封（封内交错被首尾页签钉死）、证据不足（含混双封套、
  单封套多文件交错与补扫位置）、页签无解冲突、折页束超容量冲突、
  折页束横跨封套导致正确装封不存在但串封装封仍存在。
* `test_validation.py`：18 项输入前提校验（重复编号、超 10 张、悬空引用、
  折页束连续性/同文件/重叠、应有页序覆盖与页序、张数合计、封套/收件人对应等）。
* `test_crosscheck.py`：独立的朴素全排列枚举器（与生产代码不共享求解逻辑）
  对 6 个固定场景和 40 个随机小场景逐一比对相容装封数、正确数、每位置可能
  实体页集合与补扫位置。
* `test_capacity.py`：10 页最坏情形计数（10!）与耗时上限、跨封套拆分同一
  文件、折页束跨封套、封内页序冲突、单张封套前后页签。
* `test_rescan.py`：多封套下补扫清单只列内部含混位置、证据不足但无内部位置
  可补扫、整体含混时已钉死封套的补扫清单为空。
* `test_privacy.py`：输出字段白名单、无正文/姓名命名字段、收件人标识不进入
  结论、冲突记录结构、结果不可变、JSON 可序列化。

## 边界与如实说明

* 总张数以**实体页**为单位；折页束按其包含的实体页数计入张数。
* 补扫清单采用"完整但不保证最小"的定义：列出所有在相容装封中归属不唯一的
  内部位置；补扫其中任意子集后需重新核对，可能仍有含混位置。
* 本项目只实现题面规定的防御性核对判断，不包含任何利用、入侵或规避逻辑，
  不读取凭据、不联网、不安装依赖。
