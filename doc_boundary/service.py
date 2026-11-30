"""文书边界模块的有状态门面。

:class:`BoundaryService` 维护：

* 逐修订的段落图历史与公开片段形态（变更记录驱动同步演进）；
* 面向各审核方的披露登记（每披露独立密钥与锚点索引）；
* 批注批次、合入结果与挂起记录（挂起原因仅内部可查）。
"""

from __future__ import annotations

import os
import uuid
from collections import OrderedDict
from typing import Sequence

from .changes import (
    ChangeLog,
    ChangeRecord,
    MergeRecord,
    ReplaceRecord,
    ResolvedAnchor,
    SplitRecord,
    SuspensionRecord,
    UpgradeRecord,
    relocate_anchor,
)
from .errors import AccessDeniedError, UnknownAnchorError, ValidationError
from .models import (
    AnnotationBatch,
    AnnotationItem,
    AnnotationStatus,
    CitableScope,
    Classification,
    Disclosure,
    ExternalAck,
    ExternalAnchorView,
    ExternalDisclosureView,
    ExternalFragmentView,
    FragmentPart,
    MergedAnnotation,
    ParagraphGraph,
    ParagraphNode,
    PublicFragment,
    Span,
    SubmissionOutcome,
)


class BoundaryService:
    """维护者侧的文书边界服务。"""

    def __init__(self) -> None:
        self._revision = 0
        self._graphs: dict[int, ParagraphGraph] = {}
        self._fragments: dict[str, PublicFragment] = {}
        # fragment_id -> 各修订上的形态（最新在末尾）
        self._fragment_history: dict[str, list[tuple[int, PublicFragment]]] = {}
        self._disclosures: "OrderedDict[str, Disclosure]" = OrderedDict()
        self._batches: "OrderedDict[str, AnnotationBatch]" = OrderedDict()
        self._merged: list[MergedAnnotation] = []
        self._suspensions: dict[str, SuspensionRecord] = {}
        self._change_log = ChangeLog()
        self._seeded = False

    # ------------------------------------------------------------------ #
    # 初始化
    # ------------------------------------------------------------------ #

    def seed(
        self,
        nodes: Sequence[ParagraphNode],
        fragments: Sequence[PublicFragment],
    ) -> None:
        """装入修订稿 0：带身份的段落图与可公开片段。"""

        if self._seeded:
            raise ValidationError("服务已初始化，不能重复 seed")
        graph = ParagraphGraph(0, tuple(nodes))
        for fragment in fragments:
            self._validate_fragment_against_graph(fragment, graph)
        self._revision = 0
        self._graphs[0] = graph
        for fragment in fragments:
            self._fragments[fragment.fragment_id] = fragment
            self._fragment_history[fragment.fragment_id] = [(0, fragment)]
        self._seeded = True

    @property
    def current_revision(self) -> int:
        return self._revision

    def graph_at(self, revision: int) -> ParagraphGraph:
        try:
            return self._graphs[revision]
        except KeyError:
            raise ValidationError(f"未知修订稿: {revision}") from None

    def current_graph(self) -> ParagraphGraph:
        return self._graphs[self._revision]

    def fragment_at(
        self, fragment_id: str, revision: int
    ) -> PublicFragment | None:
        history = self._fragment_history.get(fragment_id)
        if not history:
            return None
        latest: PublicFragment | None = None
        for rev, fragment in history:
            if rev <= revision:
                latest = fragment
            else:
                break
        return latest

    def current_fragment(self, fragment_id: str) -> PublicFragment | None:
        return self._fragments.get(fragment_id)

    @staticmethod
    def _validate_fragment_against_graph(
        fragment: PublicFragment, graph: ParagraphGraph
    ) -> None:
        for part in fragment.parts:
            node = graph.node(part.node_id)
            if part.span.end > len(node.text):
                raise ValidationError(
                    f"片段 {fragment.fragment_id!r} 的区间 {part.span} "
                    f"超出节点 {part.node_id!r} 长度"
                )

    # ------------------------------------------------------------------ #
    # 对外披露
    # ------------------------------------------------------------------ #

    def create_disclosure(
        self,
        reviewer_id: str,
        scope: CitableScope,
        disclosure_id: str | None = None,
    ) -> Disclosure:
        """为审核方创建一次披露，签发披露内稳定的不透明锚点。"""

        self._require_seeded()
        if not isinstance(reviewer_id, str) or not reviewer_id:
            raise ValidationError("reviewer_id 必须为非空字符串")
        graph = self.current_graph()
        secret = os.urandom(32)
        disclosure_id = disclosure_id or f"disc-{uuid.uuid4().hex[:12]}"
        if disclosure_id in self._disclosures:
            raise ValidationError(f"披露编号已存在: {disclosure_id!r}")

        anchor_index: dict[str, tuple[str, str, Span]] = {}
        ordered_fragment_ids: list[str] = []
        # 仅在片段创建时做一次密级天花板校验；后续密级上调由重定位闸门处理
        for fragment_id in sorted(scope.fragment_ids):
            fragment = self._fragments.get(fragment_id)
            if fragment is None:
                raise ValidationError(f"可引用范围包含未知片段: {fragment_id!r}")
            ceiling = scope.max_classification
            for part in fragment.parts:
                node = graph.node(part.node_id)
                if node.classification > ceiling:
                    raise AccessDeniedError(
                        f"片段 {fragment_id!r} 含密级 {node.classification.value} "
                        f"内容，超过审核方天花板 {ceiling.value}"
                    )
            ordered_fragment_ids.append(fragment_id)

        disclosure = Disclosure(
            disclosure_id=disclosure_id,
            reviewer_id=reviewer_id,
            revision=self._revision,
            scope=scope,
            secret=secret,
            fragment_ids=tuple(ordered_fragment_ids),
            anchor_index=anchor_index,
        )
        codec = disclosure.codec()
        for fragment_id in ordered_fragment_ids:
            fragment = self._fragments[fragment_id]
            for part in fragment.parts:
                anchor = codec.encode(fragment_id, part.node_id, part.span)
                if anchor in anchor_index:
                    raise ValidationError("锚点冲突，理论不应发生")
                anchor_index[anchor] = (
                    fragment_id,
                    part.node_id,
                    part.span,
                )
        self._disclosures[disclosure_id] = disclosure
        return disclosure

    def get_disclosure(self, disclosure_id: str) -> Disclosure:
        try:
            return self._disclosures[disclosure_id]
        except KeyError:
            raise ValidationError(f"未知披露: {disclosure_id!r}") from None

    def reviewer_view(
        self, disclosure_id: str, reviewer_id: str
    ) -> ExternalDisclosureView:
        """生成发给审核方的纯数据视图（无内部节点编号与密级）。"""

        disclosure = self._authorized_disclosure(disclosure_id, reviewer_id)
        graph = self._graphs[disclosure.revision]
        fragment_views: list[ExternalFragmentView] = []
        for fragment_id in disclosure.fragment_ids:
            fragment = self.fragment_at(fragment_id, disclosure.revision)
            if fragment is None:
                continue
            anchor_views: list[ExternalAnchorView] = []
            texts: list[str] = []
            for part in fragment.parts:
                node = graph.node(part.node_id)
                text = node.slice_text(part.span)
                texts.append(text)
                anchor = disclosure.codec().encode(
                    fragment_id, part.node_id, part.span
                )
                anchor_views.append(ExternalAnchorView(anchor, text))
            fragment_views.append(
                ExternalFragmentView(
                    fragment_id=fragment_id,
                    text="".join(texts),
                    anchors=tuple(anchor_views),
                )
            )
        return ExternalDisclosureView(
            disclosure_id=disclosure.disclosure_id,
            reviewer_id=disclosure.reviewer_id,
            fragments=tuple(fragment_views),
        )

    def _authorized_disclosure(
        self, disclosure_id: str, reviewer_id: str
    ) -> Disclosure:
        disclosure = self.get_disclosure(disclosure_id)
        if disclosure.reviewer_id != reviewer_id:
            raise AccessDeniedError(
                "审核方与披露登记不一致，禁止访问他方披露"
            )
        return disclosure

    # ------------------------------------------------------------------ #
    # 源稿演进：拆段 / 合并 / 同字替换 / 密级上调
    # ------------------------------------------------------------------ #

    def split_paragraph(
        self,
        node_id: str,
        cut_points: Sequence[int],
        reason: str,
        new_node_ids: Sequence[str] | None = None,
    ) -> SplitRecord:
        """在给定切分点把段落拆成多段（切分点为字符位置，须递增）。"""

        self._require_seeded()
        graph = self.current_graph()
        node = graph.node(node_id)
        points = tuple(cut_points)
        if not points or any(isinstance(p, bool) for p in points):
            raise ValidationError("拆段切分点必须为非空整数序列")
        if points != tuple(sorted(points)) or len(set(points)) != len(points):
            raise ValidationError("拆段切分点必须严格递增")
        if points[0] <= 0 or points[-1] >= len(node.text):
            raise ValidationError("拆段切分点必须落在段落内部")

        bounds = (0,) + points + (len(node.text),)
        cut_spans = tuple(
            Span(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)
        )
        if new_node_ids is None:
            new_ids = tuple(
                f"{node_id}--p{i}" for i in range(len(cut_spans))
            )
        else:
            new_ids = tuple(new_node_ids)
            if len(new_ids) != len(cut_spans):
                raise ValidationError("新节点编号数量与切分数量不一致")
        self._assert_new_node_ids(graph, new_ids)

        new_nodes: list[ParagraphNode] = []
        for new_id, span in zip(new_ids, cut_spans):
            new_nodes.append(
                ParagraphNode(
                    node_id=new_id,
                    text=node.text[span.start:span.end],
                    classification=node.classification,
                    origins=node.origins[span.start:span.end],
                )
            )
        new_graph = self._replace_nodes(graph, [node_id], new_nodes)

        def transform(part: FragmentPart) -> tuple[FragmentPart, ...]:
            if part.node_id != node_id:
                return (part,)
            out: list[FragmentPart] = []
            for new_id, cut in zip(new_ids, cut_spans):
                lo = max(part.span.start, cut.start)
                hi = min(part.span.end, cut.end)
                if lo < hi:
                    out.append(
                        FragmentPart(
                            new_id, Span(lo - cut.start, hi - cut.start)
                        )
                    )
            return tuple(out)

        record = SplitRecord(
            revision=self._revision + 1,
            reason=reason,
            source_node=node_id,
            new_node_ids=new_ids,
            cut_spans=cut_spans,
        )
        self._commit(record, new_graph, transform)
        return record

    def merge_paragraphs(
        self,
        node_ids: Sequence[str],
        reason: str,
        new_node_id: str | None = None,
    ) -> MergeRecord:
        """把文稿中相邻的若干段落按序合并为一段。"""

        self._require_seeded()
        graph = self.current_graph()
        ids = tuple(node_ids)
        if len(ids) < 2:
            raise ValidationError("合并至少需要两个节点")
        if len(set(ids)) != len(ids):
            raise ValidationError("合并节点不得重复")
        indices = [graph.index_of(node_id) for node_id in ids]
        if indices != list(range(indices[0], indices[0] + len(indices))):
            raise ValidationError("只能合并文稿中相邻的段落")
        new_node_id = new_node_id or f"{ids[0]}+{ids[-1]}"
        if new_node_id in ids or graph.has_node(new_node_id):
            raise ValidationError(f"合并新节点编号冲突: {new_node_id!r}")

        merged_text = "".join(graph.node(nid).text for nid in ids)
        merged_origins: tuple[str, ...] = tuple(
            token
            for nid in ids
            for token in graph.node(nid).origins
        )
        highest = max(
            (graph.node(nid).classification for nid in ids),
            key=lambda cls: cls.rank,
        )
        merged_node = ParagraphNode(
            node_id=new_node_id,
            text=merged_text,
            classification=highest,
            origins=merged_origins,
        )
        new_graph = self._replace_nodes(graph, list(ids), [merged_node])

        offsets: dict[str, int] = {}
        cursor = 0
        for nid in ids:
            offsets[nid] = cursor
            cursor += len(graph.node(nid).text)

        def transform(part: FragmentPart) -> tuple[FragmentPart, ...]:
            if part.node_id not in offsets:
                return (part,)
            shift = offsets[part.node_id]
            return (
                FragmentPart(
                    new_node_id,
                    Span(part.span.start + shift, part.span.end + shift),
                ),
            )

        record = MergeRecord(
            revision=self._revision + 1,
            reason=reason,
            source_nodes=ids,
            new_node=new_node_id,
        )
        self._commit(record, new_graph, transform)
        return record

    def replace_text_identity(
        self,
        node_id: str,
        reason: str,
        new_node_id: str | None = None,
        new_classification: Classification | str | None = None,
    ) -> ReplaceRecord:
        """同字替换：文本逐字不变，节点与溯源令牌整体重发。

        令牌通过替换对保持链路，因此同源批注仍可被定位；可同时附带
        一次密级上调（几何与令牌均不变）。
        """

        self._require_seeded()
        graph = self.current_graph()
        node = graph.node(node_id)
        new_node_id = new_node_id or f"{node_id}--r{self._revision + 1}"
        if graph.has_node(new_node_id):
            raise ValidationError(f"替换新节点编号冲突: {new_node_id!r}")
        upgrade_target: Classification | None = None
        if new_classification is not None:
            upgrade_target = (
                new_classification
                if isinstance(new_classification, Classification)
                else Classification(new_classification)
            )
            if upgrade_target < node.classification:
                raise ValidationError("同字替换附带的密级调整只能上调")

        new_tokens = tuple(
            f"t-{uuid.uuid4().hex[:16]}-{i}" for i in range(len(node.text))
        )
        # 替换提交保持原密级；密级上调作为下一条独立修订记录追加，
        # 保证一条变更记录对应一个修订号、图历史与记录一一对应。
        new_node = ParagraphNode(
            node_id=new_node_id,
            text=node.text,
            classification=node.classification,
            origins=new_tokens,
        )
        new_graph = self._replace_nodes(graph, [node_id], [new_node])

        token_pairs = tuple(zip(node.origins, new_tokens))
        full_span = (Span(0, len(node.text)), Span(0, len(node.text)))
        record = ReplaceRecord(
            revision=self._revision + 1,
            reason=reason,
            node_pairs=((node_id, new_node_id),),
            token_pairs=token_pairs,
            span_pairs={node_id: (full_span,)},
        )

        def transform(part: FragmentPart) -> tuple[FragmentPart, ...]:
            if part.node_id != node_id:
                return (part,)
            # 同字：区间几何不变，仅换节点身份
            return (FragmentPart(new_node_id, part.span),)

        self._commit(record, new_graph, transform)
        if upgrade_target is not None and upgrade_target > node.classification:
            self.upgrade_classification(
                new_node_id,
                upgrade_target,
                reason=reason + "（随同字替换上调）",
            )
        return record

    def upgrade_classification(
        self,
        node_id: str,
        new_classification: Classification | str,
        reason: str,
    ) -> UpgradeRecord:
        """密级上调：文本与溯源令牌不动，仅提高节点密级。"""

        self._require_seeded()
        graph = self.current_graph()
        node = graph.node(node_id)
        new = (
            new_classification
            if isinstance(new_classification, Classification)
            else Classification(new_classification)
        )
        if new <= node.classification:
            raise ValidationError("密级上调只能指向更高密级")
        upgraded = ParagraphNode(
            node_id=node.node_id,
            text=node.text,
            classification=new,
            origins=node.origins,
        )
        new_graph = self._replace_nodes(graph, [node_id], [upgraded])

        record = UpgradeRecord(
            revision=self._revision + 1,
            reason=reason,
            node_id=node_id,
            old_classification=node.classification.value,
            new_classification=new.value,
        )
        self._commit(record, new_graph, lambda part: (part,))
        return record

    # ------------------------------------------------------------------ #
    # 批注提交与回并
    # ------------------------------------------------------------------ #

    def submit_annotation(
        self,
        disclosure_id: str,
        reviewer_id: str,
        items: Sequence[AnnotationItem],
        batch_id: str | None = None,
    ) -> tuple[SubmissionOutcome, ExternalAck]:
        """接收审核方的一批批注并尝试回并到当前修订稿。

        同一组公开片段的多个位置可以放在同一批的不同条目里。整批是
        原子单位：任一锚点重定位失败即整批挂起，不产生任何合入。
        """

        self._require_seeded()
        disclosure = self._authorized_disclosure(disclosure_id, reviewer_id)
        if not items:
            raise ValidationError("批注批次不能为空")
        normalized = tuple(items)
        batch_id = batch_id or f"batch-{uuid.uuid4().hex[:12]}"
        if batch_id in self._batches:
            raise ValidationError(f"批次编号已存在: {batch_id!r}")

        # 先做身份与授权校验：未知锚点/他方锚点直接拒绝（不挂起）
        unique_anchors: list[str] = []
        seen: set[str] = set()
        for item in normalized:
            for anchor in item.anchors:
                if not disclosure.owns_anchor(anchor):
                    raise UnknownAnchorError(
                        "锚点不属于该审核方的本次披露（可能来自其他审核方）"
                    )
                if anchor not in seen:
                    seen.add(anchor)
                    unique_anchors.append(anchor)

        results = self._relocate_batch(disclosure, tuple(unique_anchors))
        failures = tuple(
            result.failure for result in results if not result.ok
        )

        if failures:
            status = AnnotationStatus.SUSPENDED
            outcome = SubmissionOutcome.SUSPENDED
            summary = "; ".join(
                f"{failure.anchor[:11]}…:{failure.code.value}@r{failure.record_revision}"
                for failure in failures
            )
            record_reasons = {
                record.revision: record.reason
                for record in self._change_log.between(
                    disclosure.revision, self._revision
                )
            }
            reason_text = ", ".join(
                f"r{revision}={reason!r}"
                for revision, reason in sorted(record_reasons.items())
            )
            if reason_text:
                summary = f"{summary}；期间变更原因 -> {reason_text}"
            self._suspensions[batch_id] = SuspensionRecord(
                batch_id=batch_id,
                reviewer_id=reviewer_id,
                disclosure_id=disclosure_id,
                submitted_revision=disclosure.revision,
                current_revision=self._revision,
                failures=tuple(failures),
                submitted_anchors=tuple(unique_anchors),
                reason_summary=summary,
            )
            note = (
                "本批批注已挂起，待维护者依据变更记录复查后处理"
            )
        else:
            status = AnnotationStatus.MERGED
            outcome = SubmissionOutcome.ACCEPTED
            note = "本批批注已合入当前修订稿"
            by_anchor = {result.anchor: result for result in results}
            for index, item in enumerate(normalized):
                targets: dict[str, list[Span]] = {}
                for anchor in item.anchors:
                    for part in by_anchor[anchor].parts:
                        targets.setdefault(part.node_id, []).append(part.span)
                merged = MergedAnnotation(
                    annotation_id=f"{batch_id}-a{index}",
                    reviewer_id=reviewer_id,
                    disclosure_id=disclosure_id,
                    targets={
                        node_id: tuple(self._dedupe_spans(spans))
                        for node_id, spans in targets.items()
                    },
                    comment=item.comment,
                    source_anchors=item.anchors,
                    merged_revision=self._revision,
                )
                self._merged.append(merged)

        batch = AnnotationBatch(
            batch_id=batch_id,
            reviewer_id=reviewer_id,
            disclosure_id=disclosure_id,
            items=normalized,
            status=status,
            submitted_revision=self._revision,
        )
        self._batches[batch_id] = batch
        ack = ExternalAck(
            batch_id=batch_id,
            disclosure_id=disclosure_id,
            reviewer_id=reviewer_id,
            status=status,
            # 对外只回显审核方自己提交过的锚点
            anchors=tuple(unique_anchors),
            note=note,
        )
        return outcome, ack

    def get_batch(self, batch_id: str) -> AnnotationBatch:
        try:
            return self._batches[batch_id]
        except KeyError:
            raise ValidationError(f"未知批注批次: {batch_id!r}") from None

    def suspension_report(self, batch_id: str) -> SuspensionRecord:
        """内部复查接口：读取整批挂起的逐锚点变更原因。"""

        try:
            return self._suspensions[batch_id]
        except KeyError:
            raise ValidationError(f"批次未挂起或不存在: {batch_id!r}") from None

    def merged_annotations(self) -> tuple[MergedAnnotation, ...]:
        return tuple(self._merged)

    def change_log(self) -> ChangeLog:
        return self._change_log

    # ------------------------------------------------------------------ #
    # 内部辅助
    # ------------------------------------------------------------------ #

    def _relocate_batch(
        self,
        disclosure: Disclosure,
        anchors: tuple[str, ...],
    ) -> tuple[ResolvedAnchor, ...]:
        baseline_graph = self._graphs[disclosure.revision]
        records = self._change_log.between(
            disclosure.revision, self._revision
        )
        graphs_before = self._build_graphs_before(records)
        results: list[ResolvedAnchor] = []
        for anchor in anchors:
            fragment_id, node_id, span = disclosure.anchor_index[anchor]
            # 锚点精确对应片段中的一个切片：只重定位该切片，
            # 同一片段的其他切片由它们各自的锚点独立追踪。
            baseline_parts = (FragmentPart(node_id, span),)
            current_fragment = self._fragments.get(fragment_id)
            result = relocate_anchor(
                anchor=anchor,
                fragment_id=fragment_id,
                baseline_parts=baseline_parts,
                baseline_graph=baseline_graph,
                current_graph=self.current_graph(),
                records=records,
                current_fragment=current_fragment,
                max_classification=disclosure.scope.max_classification.value,
                graphs_before=graphs_before,
            )
            results.append(result)
        return tuple(results)

    def _build_graphs_before(
        self, records: tuple[ChangeRecord, ...]
    ) -> dict[int, ParagraphGraph]:
        """记录修订号 -> 该记录生效前的图（即上一修订的图）。"""

        mapping: dict[int, ParagraphGraph] = {}
        for record in records:
            mapping[record.revision] = self._graphs[record.revision - 1]
        return mapping

    def _commit(
        self,
        record: ChangeRecord,
        new_graph: ParagraphGraph,
        fragment_transform,
    ) -> None:
        new_revision = self._revision + 1
        new_graph = ParagraphGraph(new_revision, new_graph.nodes)
        self._graphs[new_revision] = new_graph
        for fragment_id, fragment in list(self._fragments.items()):
            transformed_parts: list[FragmentPart] = []
            for part in fragment.parts:
                transformed_parts.extend(fragment_transform(part))
            new_fragment = PublicFragment(
                fragment_id, tuple(transformed_parts)
            )
            self._validate_fragment_against_graph(new_fragment, new_graph)
            self._fragments[fragment_id] = new_fragment
            self._fragment_history[fragment_id].append(
                (new_revision, new_fragment)
            )
        self._change_log = self._change_log.append(record)
        self._revision = new_revision

    @staticmethod
    def _replace_nodes(
        graph: ParagraphGraph,
        removed: Sequence[str],
        inserted: Sequence[ParagraphNode],
    ) -> ParagraphGraph:
        removed_set = set(removed)
        nodes: list[ParagraphNode] = []
        done = False
        for node in graph.nodes:
            if node.node_id in removed_set:
                if not done:
                    nodes.extend(inserted)
                    done = True
            else:
                nodes.append(node)
        if not done:
            raise ValidationError("内部错误：未找到待替换节点")
        return ParagraphGraph(graph.revision, tuple(nodes))

    @staticmethod
    def _assert_new_node_ids(
        graph: ParagraphGraph, new_ids: tuple[str, ...]
    ) -> None:
        if len(set(new_ids)) != len(new_ids):
            raise ValidationError("新节点编号不得重复")
        for new_id in new_ids:
            if graph.has_node(new_id):
                raise ValidationError(f"节点编号已存在: {new_id!r}")

    @staticmethod
    def _dedupe_spans(spans: Sequence[Span]) -> list[Span]:
        unique = sorted(set(spans), key=lambda span: (span.start, span.end))
        return unique

    def _require_seeded(self) -> None:
        if not self._seeded:
            raise ValidationError("服务尚未 seed，无法执行该操作")
