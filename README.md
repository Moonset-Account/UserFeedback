# public_index —— 面向公开受众的检索索引模块

把由**词元、引用片段、保密段**组成的文档，先展开成只含可见内容的
“公开视图”，再完全基于公开视图重建检索索引并生成可下载的外发包。
保密段的长度与用词不会以任何形式进入公开视图或外发包。

仅使用 Python 3.11 标准库，无第三方依赖。

## 核心规则（对应题面）

1. **片段复用与成环报错**：`Ref` 引用的片段被内联展开，同一片段可被
   任意多次引用（菱形引用不是环）。引用成环（含保密段内部的环）时抛出
   `CyclicReferenceError`，成环文档单独报错，不产出残缺索引。
2. **连续遮盖 = 一个不可穿过的分隔符**：一个或多个相邻 `Hidden`
   （含被引用片段展开后紧邻的保密段）在公开视图中只折算成一个分隔符；
   首尾分隔符不产生空段。分隔符不占用词元位置。
3. **分隔符隔开的两侧不能命中同一短语**：短语/邻近查询以“可见段”为界，
   跨分隔符永不命中；词距（slop）只在各自可见段内累计。
4. **外发包完全由公开视图重建**：词典、位置表（偏移 + 所属可见段）、
   文档长度（可见词元数）均不接触保密段内容。
5. **两版只改隐藏段的原稿索引完全一致**；公开部分重复出现的同一词元，
   位置表返回它的每一个正确位置。

## 数据模型（`public_index.model`）

文档元素有三种：

| 元素 | 含义 |
| --- | --- |
| `str` | 可见词元（精确匹配，不做大小写/词形归一化） |
| `Hidden(tokens)` | 保密段；`tokens` 仅用于建模，公开视图中整体丢弃 |
| `Ref(fragment_id)` | 对片段库中具名 `Fragment` 的引用 |

- `Fragment(fragment_id, elements)`：可复用片段，元素种类与文档相同。
- `Document(doc_id, elements)`：一篇待发布文档。

异常：`InvalidDocumentError`（结构非法）、`UnknownFragmentError`
（引用了不存在的片段）、`CyclicReferenceError`（引用成环）。

## 公开 API

```python
from public_index import (
    Document, Fragment, Ref, Hidden,
    expand_public_view, build_public_index,
    PublicView, Position, PublicIndex, Match,
    CyclicReferenceError, UnknownFragmentError, InvalidDocumentError,
)
```

### 展开公开视图

```python
view = expand_public_view(document, fragments)
view.segments          # tuple[tuple[str, ...], ...]：各可见段的词元
view.tokens            # 拼接后的全部可见词元（分隔符不占位）
view.visible_length    # 可见词元数 = 重建后的文档长度
view.positions()       # tuple[Position]，Position(offset, segment)
view.segment_offsets() # 各可见段起始 offset
```

### 重建索引与查询

```python
index = build_public_index([doc1, doc2], fragments)

index.vocabulary                       # 词典（字典序）
index.document_length(doc_id)          # 公开视图长度
index.positions(term)                  # 词元 -> 各文档的全部 Position
index.phrase_query(["a", "b"])         # 短语查询，等同 slop=0
index.proximity_query(["a", "b"], max_gap=2)  # 有序邻近查询
```

`Match(doc_id, start, end, segment)`：一次命中的首末公开偏移与所在可见段。
邻近查询要求查询词依次出现在**同一可见段**内，相邻查询词之间的间隔词元数
不超过 `max_gap`；任何跨分隔符的候选都被排除。

### 外发包

```python
index.to_package()   # 纯基础类型的 dict，可直接 json.dumps
index.to_json()      # sort_keys 的确定性 JSON，便于两版逐字节比对
```

包结构：

```jsonc
{
  "format_version": 1,
  "documents": {
    "<doc_id>": {
      "length": 3,                 // 可见词元数
      "segments": [["a", "b"], ["a"]],
      "segment_offsets": [0, 2]   // 可见段边界（分隔符位置的公开描述）
    }
  },
  "vocabulary": ["a", "b"],
  "postings": {
    "a": { "<doc_id>": [{"offset": 0, "segment": 0}, ...] }
  }
}
```

两个 `PublicIndex` 可直接用 `==` 比较（比较外发包内容）。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

## 验证范围

测试位于 `tests/`，全部为本地合成数据，无网络与外部依赖：

- `test_view.py`（21 例）：基本展开、位置编号、空文档；相邻/首尾/片段内
  保密段折叠为单个分隔符；片段内联、复用、嵌套、菱形引用、未知片段；
  直接/间接自环、保密段内部成环均报 `CyclicReferenceError`；保密词元与
  保密段长度不泄漏；模型入参校验。
- `test_index.py`（19 例）：词典/长度/位置表重建、重复词元返回每个位置；
  短语命中、跨分隔符不命中、合并分隔符不命中、片段内短语、重复查询词、
  单词查询；slop 词距边界、三词链、跨段再大 slop 也不命中、负 slop 拒绝；
  多文档命中排序、重复文档 id 拒绝；外发包 JSON 完整性、确定性与保密词元
  不出现；含一个针对游标推进的终止性回归测试。
- `test_equivalence.py`（7 例）：两版仅改动隐藏段长度与用词（含片段内与
  文档主体）时外发包与 JSON 完全相等；公开重复词元仍返回每个正确位置；
  反证改动公开词元、改动分隔符布局时索引应不同；多文档等价；成环文档
  导致构建失败、干净文档可独立构建。

此外在开发期用一份独立的“暴力枚举”参考实现做过随机差分对拍
（500 篇随机文档 × 多组随机查询，覆盖 slop 0–3、跨段与相邻隐藏段），
模块查询结果与暴力实现逐条一致且必然终止；该对拍脚本为一次性验证，
未保留在仓库中。
