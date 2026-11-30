# 文书边界模块（doc_boundary）

实现"脱敏文书外发 → 外审人员批注 → 回并维护者新修订稿"这一来一回的
文书边界。全部代码仅依赖 Python 3.11 标准库，无第三方依赖、无网络访问。

## 1. 解决的问题与核心规则

| 题面要求 | 模块中的落实 |
| --- | --- |
| 外发输入是带身份的段落图、可公开片段、审核方和可引用范围 | `ParagraphGraph`/`ParagraphNode`（内部编号+文本+密级+逐字溯源令牌）、`PublicFragment`、`CitableScope` |
| 批注锚点在每次披露内稳定 | `AnchorCodec` 用 `HMAC-SHA256(披露密钥, 披露ID\|片段ID\|节点ID\|区间)` 生成锚点，同披露同位置确定性输出 |
| 发给另一个审核方时不得借此获得相同内部编号 | 每次披露独立随机密钥；不同披露同位置锚点不同；锚点为不透明 `anc-<hex>`，不含节点编号/区间/密级 |
| 接收方可对同一组公开片段的多个位置一起批注 | `AnnotationItem.anchors` 为锚点元组，一个批次可含多条批注、覆盖多片段多位置 |
| 源稿允许拆段、合并、同字替换、密级上调 | `SplitRecord`/`MergeRecord`/`ReplaceRecord`/`UpgradeRecord` 四类变更记录 + `BoundaryService` 对应四个演进方法 |
| 依据变更记录把批注定位到仍合法且同源的片段 | 纯函数引擎 `relocate_anchor` 逐记录前推几何位置，再用溯源令牌闭包校验同源 |
| 整组锚点有一个失效先挂起整批 | 批次为原子单位：任一锚点失效则整批 `SUSPENDED`，不产生任何合入 |
| 返回能由内部复查的变更原因 | `SuspensionRecord` 含逐锚点 `AnchorFailure`（失效码+修订号+详情+变更原因） |
| 给审核方的响应只含其已知的锚点 | `ExternalAck.anchors` 严格等于该审核方本批提交过的锚点；失效原因、内部编号、密级均不外发 |

### 同源性与四道合法性闸门

每个字符携带一个 origin token。拆段切分令牌、合并拼接令牌、同字替换通过
"旧令牌→新令牌"替换对保持链路（支持多次替换的链式解析）。重定位后依次过闸：

1. **节点仍在**（`NODE_GONE`）且区间不越界（`SPAN_OUT_OF_RANGE`）；
2. **同源**：当前位置令牌序列必须等于基线令牌沿替换边解析到的最终序列
   （`ORIGIN_MISMATCH` / 替换断链 `ORIGIN_LOST`）；
3. **密级合法**：当前位置最高密级不超过审核方天花板
   （`CLASSIFICATION_BREACH`）；
4. **片段仍公开且覆盖锚点**：公开窗口并集完整覆盖锚点区间
   （`FRAGMENT_RETRACTED`，窗口先做相邻归并再判覆盖）。

## 2. 目录结构

```
doc_boundary/
  __init__.py    公开 API 汇总（重导出）
  errors.py      BoundaryError / ValidationError / AccessDeniedError / UnknownAnchorError
  models.py      段落图、片段、范围、锚点编解码、披露/批注/对外视图等值对象
  changes.py     四类变更记录、ChangeLog、失效码、纯函数重定位引擎 relocate_anchor
  service.py     有状态门面 BoundaryService（披露、演进、提交、挂起复查）
tests/
  _bootstrap.py        discover -s tests + python -I 场景的 sys.path 自举
  synth.py             本地合成数据工厂（全部数据自行构造）
  test_models.py       值对象与锚点编解码
  test_changes.py      变更记录校验 + 引擎纯函数场景
  test_service.py      服务级端到端、隔离、原子挂起、交错
  test_boundary.py     题面边界补强（夹心失效、对外无内部字段、链式变更）
examples/
  demo_roundtrip.py    端到端演示脚本
  check_imports.py     AST 未使用导入静态检查
```

## 3. 公开 API

### 3.1 值对象（`doc_boundary.models`）

- `Classification`：`PUBLIC/INTERNAL/CONFIDENTIAL/SECRET`，支持大小比较。
- `Span(start, end)`：半开字符区间，构造即校验。
- `ParagraphNode(node_id, text, classification, origins)`：`origins` 长度必须
  等于文本长度（逐字令牌）。
- `ParagraphGraph(revision, nodes)`：有序节点，编号唯一。
- `FragmentPart(node_id, span)`、`PublicFragment(fragment_id, parts)`、
  `build_fragment(fid, [(node_id, start, end), ...])`。
- `CitableScope(frozenset({fragment_id,...}), max_classification)`。
- `AnnotationItem(anchors, comment)`、`AnnotationBatch`、`MergedAnnotation`。
- 对外类型：`ExternalDisclosureView` / `ExternalFragmentView` /
  `ExternalAnchorView` / `ExternalAck`，均提供 `to_dict()`；
  报文中只有片段编号、可见文本与不透明锚点。
- 枚举：`AnnotationStatus(MERGED/SUSPENDED/REJECTED)`、
  `SubmissionOutcome(ACCEPTED/SUSPENDED/REJECTED)`。

### 3.2 变更记录（`doc_boundary.changes`）

- `SplitRecord(revision, reason, source_node, new_node_ids, cut_spans)`
- `MergeRecord(revision, reason, source_nodes, new_node)`
- `ReplaceRecord(revision, reason, node_pairs, token_pairs, span_pairs)`
- `UpgradeRecord(revision, reason, node_id, old_classification, new_classification)`
- `ChangeLog().append(record).between(from_rev, to_rev)`
- `relocate_anchor(...) -> ResolvedAnchor`：纯函数重定位，`ResolvedAnchor.ok`
  为假时带 `AnchorFailure`；`FailureCode` 枚举见上表。
- `SuspensionRecord`：整批挂起的内部复查记录。

### 3.3 门面服务（`doc_boundary.service.BoundaryService`）

```python
service = BoundaryService()
service.seed(nodes, fragments)                       # 装入修订稿 0

disclosure = service.create_disclosure(reviewer_id, scope)
view = service.reviewer_view(disclosure_id, reviewer_id)   # 对外纯数据视图

# 源稿演进（每个方法产生一条变更记录并推进一个修订号）
service.split_paragraph(node_id, cut_points, reason)
service.merge_paragraphs((node_id, ...), reason)
service.replace_text_identity(node_id, reason, new_classification=None)
service.upgrade_classification(node_id, new_classification, reason)

outcome, ack = service.submit_annotation(
    disclosure_id, reviewer_id,
    [AnnotationItem((anchor1, anchor2), "批注内容")],
)
# outcome: SubmissionOutcome；ack: ExternalAck（只含该审核方自己的锚点）

service.suspension_report(batch_id)      # 内部复查：逐锚点失效原因
service.merged_annotations()             # 已合入批注（含内部定位 targets）
service.change_log()                     # 变更流水
service.graph_at(revision) / service.current_graph()
service.fragment_at(fragment_id, revision)
```

### 3.4 异常（`doc_boundary.errors`）

- `ValidationError`：结构性输入错误；
- `AccessDeniedError`：披露时越权（天花板不足/访问他方披露）；
- `UnknownAnchorError`：锚点不属于该审核方本次披露（含冒用他方锚点），
  直接拒绝而不是挂起。

## 4. 运行方法

要求 Python 3.11.6（开发与验证环境）。在**工作区根目录**执行：

```bash
# 题面指定命令
python3 -m unittest discover -s tests -v

# 隔离模式（-I：忽略环境变量与用户站点包，推荐）
python3 -I -m unittest discover -s tests -v

# 端到端演示与静态检查
python3 -I examples/demo_roundtrip.py
python3 -I examples/check_imports.py
```

## 5. 验证范围（基于实际执行，非推断）

共 **57 个 unittest 用例**，以下四种调用方式实测均 `Ran 57 tests ... OK`：
普通/隔离(`-I`) × `discover -s tests`/显式 `-t .` 包模式。

覆盖的题面场景：

- **锚点稳定性与隔离**：同披露同位置锚点确定性稳定；不同审核方同位置锚点
  不同；锚点与对外视图不含内部编号、密级词、origin、Span 结构；
  同字替换后新一轮披露文本稳定但锚点值更换，旧锚点在新披露不可用。
- **授权边界**：审核方不能打开他方披露；超出密级天花板的片段披露即拒；
  冒用他方/他披露锚点抛 `UnknownAnchorError`（拒绝而非挂起）；
  引用可引用范围外片段被拒。
- **正常回并**：单位置、多位置、跨节点片段的批次合入，内部 `targets`
  精确定位到节点与区间；对外只回显审核方自己用过的锚点。
- **拆段**：锚点落在单侧、横跨切分点（分裂为两个新节点上的区间）。
- **合并**：相邻段落合并后偏移正确；相邻切片归并；非相邻合并被拒。
- **同字替换**：令牌替换对保持同源，可正常定位；残缺令牌对触发
  `ORIGIN_LOST`；连续两次替换的链式闭包正确解析。
- **密级上调**：超天花板触发 `CLASSIFICATION_BREACH`；同字替换附带上调
  作为独立修订记录，同样可挂起。
- **整批原子挂起**：三锚点夹心失效（中间/部分失效）时整批不合入；
  内部报告含失效码、修订号与变更原因，外部 `ExternalAck` 不含任何原因。
- **交错**：两个审核方跨 3 个修订（拆→合→替换）各自提交，均正确定位且
  互不可见对方锚点；拆→合→上调链式变更分别验证挂起与正常合入两条路径。
- **输入校验**：空区间/逆序区间、origins 长度不符、重复编号、空批次、
  空批注、拆段点越界/逆序、非上调式密级变更、变更记录修订号非严格递增等。

### 实测发现并修复的问题（留有测试守护）

1. 重定位曾误用"整个片段"而非"锚点自己的切片"，导致跨节点片段的批注
   被错误附加到同片段其他位置 —— 已修正并有
   `test_anchor_crossing_split_boundary_relocates_to_both_nodes` 守护；
2. 连续同字替换的令牌闭包只跳一跳，链式替换误判不同源 —— 改为沿替换边
   解析到最终令牌，`test_chained_replace_closure` 守护；
3. 公开边界覆盖判定最初要求区间精确匹配，合并后相邻窗口被误判收缩 ——
   改为窗口并集归并后判覆盖，`test_offsets_and_adjacent_parts_grouped` 守护；
4. 对外披露视图曾携带密级天花板字段 —— 已从 `ExternalDisclosureView`
   移除，`test_external_view_contains_no_internal_fields` 守护。

## 6. 安全说明

本模块只实现题面规定的防御性边界判断（披露授权、锚点归属、同源与密级
校验、内外信息隔离）。不包含、也不生成任何利用/入侵/攻击/规避载荷；
所有测试数据为本地合成，不读取凭据、不发起网络访问、不安装依赖。
