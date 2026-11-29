# confreview — 离线保密审查库

诊断工具外发前，对从程序状态摘出的对象图封包做离线保密审查。序列化格式允许重复对象简写为引用号，包尾附带单独的引用表；本库据此检查封包是否会泄露超出公开范围的内容。

纯 Python 3.11 标准库实现，无第三方依赖，完全离线运行。

## 数据模型（`confreview.model`）

- `Ref(target)` — 引用号，指向引用表中的对象。
- `Digest(algorithm, hex_digest, class_name=None, payload=None)` — 摘要外壳。`payload` 非空表示审查侧能够递归解析该外壳，解析出的成员会与普通成员一样纳入检查；`class_name` 用于对解析内容套用成员级策略，为 `None` 时只做遍历（跟随引用、递归嵌套外壳），不做成员许可判断。
- `ObjectNode(class_name, members)` — 引用表中的一个对象；成员值为字面量、`Ref` 或 `Digest`。
- `ReferenceTable` — `dict[str, ObjectNode]`，即实际封包尾部附带的引用表。
- `DisclosurePolicy` — 公开范围与摘要限制（默认拒绝，未列出即不公开）：
  - `public_object_ids`：按引用号单独放行的对象；
  - `public_classes`：按类名整体放行的对象；
  - `public_members`：允许完整外发的 `(类名, 成员)`；
  - `digest_only_members`：只许以 `Digest` 摘要形式表示的 `(类名, 成员)`。

## 公开 API（`confreview`）

```python
from confreview import (
    Ref, Digest, ObjectNode, ReferenceTable, DisclosurePolicy,
    Finding, FindingKind, SourceLocation, ReviewReport,
    review_package,
)

report = review_package(roots, table, policy)
```

- `review_package(roots, table, policy) -> ReviewReport`
  - `roots`：导出根的引用号序列；
  - `table`：实际封包尾部附带的引用表；
  - `policy`：`DisclosurePolicy`。
- `ReviewReport`：
  - `findings` / `of_kind(kind)`：全部或按类筛选的审查发现；
  - `ok`：无任何发现时为 `True`；
  - `reachable`：从根可达（含经摘要外壳解析可达）的引用号集合；
  - `reference_sites`：每个引用号的全部来源位置（共享引用的每条访问途径都保留）；
  - `shared_references`：来源位置多于一处（即被共享）的引用号；
  - `cycle_closures`：检测到的循环闭合点 `(引用号, 闭合位置)`。
- `Finding.kind` 三类分别标记：
  - `INSUFFICIENT_PERMISSION`（许可不足）：可达对象/成员超出公开范围，或只许摘要的成员被完整内嵌；
  - `MISSING_REFERENCE`（引用缺失）：引用号被使用但不在附带引用表中；
  - `EXTRANEOUS_ATTACHMENT`（多余附带项）：引用表中的条目从任何导出根都不可达。
- `SourceLocation.render()` 给出从根出发的可读路径，如 `root[0] -> Session.user`。

## 运行方法

```bash
cd <本工作区>
python3 -m unittest discover -s tests -v
```

## 验证范围（tests/test_review.py，13 个用例，全部本地合成数据）

- 正常场景：完全公开的封包通过；只许摘要的成员以 `Digest` 表示时通过。
- 引用缺失：普通成员与导出根引用悬空引用号，均标记并保留来源位置。
- 多余附带项：引用表中不可达的条目被标记。
- 许可不足：受限对象、范围外成员、只许摘要却被完整内嵌（字面量或完整引用）的成员。
- 摘要外壳递归解析：外壳 payload 中的引用被跟随，可达的受限对象被标记、悬空引用报缺失。
- 共享引用与循环：双根共享节点的全部来源位置保留；`a ↔ b` 循环能终止且闭合位置被记录。
- 题面要求的交错核对（`SharedRestrictedNodeTest`）：两个公开根共用一个受限节点时，违规发现同时列出两条访问途径；只截掉其中一条途径，受限节点仍可达、仍被标记为违规附带项；两条途径都截断后，该节点转为"多余附带项"。

## 边界说明

- 审查为静态离线判断：不执行被封包对象的任何代码，不联网，不修改输入。
- 成员级策略按类名匹配；摘要外壳未提供 `class_name` 时，其 payload 成员不做许可判断（仅遍历），需要严格审查时应提供 `class_name`。
- 对象级与成员级的许可不足发现在遍历结束后统一生成，以便汇总共享对象的全部来源位置。
