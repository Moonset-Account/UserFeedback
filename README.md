# 终端审计分区换盘离线复核库

终端审计分区换盘会把硬件计数从零开始。留存服务器需要判断：

1. 哪一次换盘是经核准的；
2. 是否丢失过一段计数记录；
3. 多个分叉后继、同一尾签重复采集时，每条链各自的结论。

本库是一个**纯离线、纯标准库**的复核库：输入均为**已经验签**的分区尾签、
替换盘首签、计数器最大值、分区摘要锚点与双人维护记录，只做证据之间的
一致性比较，**不执行密码学验签、不联网、不读凭据、不安装依赖**，也不
生成或执行任何利用/入侵/攻击/规避载荷，仅实现题面规定的防御性判断。

## 目录结构

```
terminal_audit_review/
  __init__.py        # 公开 API 导出
  models.py          # 输入/输出领域模型与缺口类型枚举
  review.py          # OfflineReviewer 核心复核逻辑与 review() 便捷函数
tests/
  _helpers.py                       # 本地合成数据构造工具
  test_same_disk.py                 # 同盘连续/回绕/确定缺失
  test_replacement.py               # 跨盘换盘核准/证据不足/悬空首签
  test_forks_and_duplicates.py      # 分叉隔离、重复采集去重
  test_chains_and_validation.py     # 链枚举、中文标签、输入校验
examples/
  demo_review.py     # 端到端合成数据演示
run_isolated.py      # 在 python3 -I 隔离模式下运行同一套测试
```

## 公开 API

### 输入模型（`terminal_audit_review.models`）

- `TailSignature(disk_id, partition_seq, counter, digest, prev_digest=None, collection_ids=())`
  分区尾签。`digest` 是本分区摘要锚点，`prev_digest` 指向上一分区锚点，
  `partition_seq` 是盘内单调分区序号（决定同盘先后顺序）。
- `HeadSignature(new_disk_id, counter, anchor_digest, old_tail_digest, old_disk_id, maintenance_event_id, collection_ids=())`
  替换盘首签。`old_tail_digest`/`old_disk_id` 明确绑定重置前身份，
  `maintenance_event_id` 绑定双人维护记录；合规换盘首签 `counter` 必须为 0。
- `MaintenanceRecord(event_id, old_disk_id, new_disk_id, old_tail_digest, new_head_digest, signer_a, signer_b, retroactive=False)`
  双人维护记录，要求两个签署人不同、新旧盘身份不同；`retroactive`
  仅如实标注是否事后补签，不改变其对**自身所绑定边**的核准效力。
- `ReviewInput(tails, heads, maintenance_records, counter_max)`
  一次复核的全部证据，`counter_max >= 1`。

### 输出模型

- `GapKind`：缺口定性枚举
  - `CONTINUOUS` 无缺口（同盘连续）
  - `NORMAL_WRAP` 无缺口（在 `counter_max` 处的正常回绕）
  - `APPROVED_REPLACEMENT` 已核准换盘
  - `INSUFFICIENT_EVIDENCE` 证据不足
  - `DEFINITE_LOSS` 确定计数缺失
- `Gap(predecessor_id, successor_id, kind, reason, maintenance_event_id=None, retroactive=False)`，
  属性 `is_open` 表示是否属于题面三类需处置缺口（后三类）。
- `Chain(chain_id, node_ids, gap_ids, open_gap_ids)`：一条由根到叶的连续链。
- `Finding(code, message, related_id=None)`：不构成链上缺口、但需留存的辅助问题。
- `ReviewResult(chains, gaps, findings, node_ids)`，另含只读属性 `open_gaps`。

### 入口

```python
from terminal_audit_review import ReviewInput, review, gap_label

result = review(ReviewInput(tails=..., heads=...,
                            maintenance_records=..., counter_max=9))
for chain in result.chains:
    ...
for gap in result.gaps:
    print(gap_label(gap.kind), gap.reason)
```

也可使用 `OfflineReviewer(review_input).run()`，行为与 `review()` 相同。

## 判定规则（防御性，仅基于已验签证据）

### 同盘相邻尾签（按 `partition_seq` 排序）

1. 后继 `prev_digest` 必须指向前驱 `digest`，否则直接判**确定计数缺失**
   （摘要锚点断裂）。
2. 计数器 `+1` → **连续（无缺口）**。
3. 前驱恰为 `counter_max` 且后继为 `0` → **正常回绕（无缺口）**。
   正常回绕与设备重置都可能出现在编号 `0` 附近，但本库用
   “是否跨盘 + 是否双签绑定”区分二者：同盘为回绕，跨盘且双签为换盘。
4. 其他倒退（含非最大值处回到 0）→ **确定计数缺失**；跳号 →
   **确定计数缺失**，并在 `reason` 中给出缺失计数个数。

### 跨盘换盘边（尾签 → 替换盘首签）

只有同时满足以下条件才判**已核准换盘**，任一不满足即**证据不足**：

- 首签 `old_tail_digest` 能在证据集中定位到对应尾签（否则首签作为悬空
  根节点保留，并登记 `orphan_head`，不虚构换盘边）；
- 首签声明的 `old_disk_id` 与尾签实际盘一致；
- 换盘首签 `counter == 0`；
- 首签绑定的维护记录存在；
- 维护记录的新旧盘身份、旧盘尾签摘要、新盘首签摘要与首签/尾签完全一致。

### 分叉与重复采集

- 一个尾签可有多个分叉后继，每个根到叶路径独立成链；
- **每条边只依据自身两端证据定性**：另一条分叉上的补签/核准不会修改
  本链判断（见 `test_retroactive_approval_on_other_fork_does_not_change_this_chain`）；
- 内容一致的重复尾签/首签采集按节点身份去重，并登记
  `duplicate_*_collection`；同一采集号对应冲突内容、同盘多首签、
  同分区序号冲突、计数器越界等登记对应 `Finding`，不静默吞掉。

## 运行方法

要求 Python 3.11.6（仅用标准库，无需安装依赖）。在工作区根目录执行：

```bash
python3 -m unittest discover -s tests -v
```

端到端合成数据演示：

```bash
python3 examples/demo_review.py
```

隔离模式（`-I` 忽略环境站点包与当前目录注入，路径由脚本显式指定）：

```bash
python3 -I run_isolated.py
```

## 验证范围（实测证据）

测试均基于本地合成数据，共 34 个用例，覆盖：

- **正常场景**：同盘连续链、完整“回绕→核准换盘→新盘延续”生命周期；
- **边界**：计数器在 `counter_max` 处回绕到 0、非最大值处回到 0 判缺失、
  跳号缺失计数、`counter_max` 非法、计数器越界、空输入；
- **交错/分叉**：同盘回绕与跨盘重置在编号 0 附近并存且被区分、同一尾签
  两个分叉后继分别判核准/证据不足、跨分叉补签不改变本链结论、深层分叉
  的链枚举；
- **重复采集**：同内容尾签/首签去重、同采集号内容冲突、同盘多首签冲突；
- **换盘绑定**：维护记录缺失、新旧盘身份不符、首签计数非 0、尾签/首签
  摘要绑定不符、悬空首签、事后补签标志；
- **输入校验**：必填字段、双人不同签、新旧盘不同等。

实测结果：`python3 -m unittest discover -s tests` 与
`python3 -I run_isolated.py` 均为 **34 tests OK**；
`python3 -m py_compile` 对全部模块编译通过。

## 明确不在范围内

- 不做密码学验签（输入假定已验签）、不联网、不读取任何凭据；
- 不实现任何攻击、利用、入侵或检测规避逻辑；
- 不评估签名本身真伪，只比较已验签证据之间的身份与摘要锚点一致性。
