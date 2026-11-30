"""变更记录与批注锚点重定位引擎。

源稿允许的四类演进：

1. :class:`SplitRecord`   拆段：一个节点切成多个节点，令牌按位置切分；
2. :class:`MergeRecord`   合并：相邻节点拼成一个节点，令牌拼接；
3. :class:`ReplaceRecord` 同字替换：文本不变、身份重发，靠令牌替换对保链路；
4. :class:`UpgradeRecord` 密级上调：文本/令牌不动，仅提高密级。

重定位引擎把批注锚点从披露基线修订稿沿变更记录前推到当前修订稿，
然后做四道合法性闸门：节点仍在、区间合法、同源（溯源令牌集合一致）、
密级合法且片段仍对该审核方公开。任何一道不过，锚点即失效。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping, Sequence

from .errors import ValidationError
from .models import (
    Classification,
    FragmentPart,
    ParagraphGraph,
    PublicFragment,
    Span,
)


@dataclass(frozen=True)
class ChangeRecord:
    """变更记录基类，``revision`` 为变更之后所处的修订稿号。"""

    revision: int
    reason: str


@dataclass(frozen=True)
class SplitRecord(ChangeRecord):
    """拆段：``source_node`` 被切成 ``new_node_ids`` 给出的若干节点。"""

    source_node: str
    new_node_ids: tuple[str, ...]
    # 每个新节点在源节点文本中的半开区间，依次对应 new_node_ids
    cut_spans: tuple[Span, ...]

    def __post_init__(self) -> None:
        if not self.new_node_ids:
            raise ValidationError("拆段至少产生一个新节点")
        if len(self.new_node_ids) != len(self.cut_spans):
            raise ValidationError("拆段的新节点与切分区间数量不一致")
        if list(self.cut_spans) != sorted(
            self.cut_spans, key=lambda span: span.start
        ):
            raise ValidationError("拆段切分区间必须按起点有序")
        if self.cut_spans[0].start != 0:
            raise ValidationError("拆段切分区间必须从 0 开始")
        for prev, nxt in zip(self.cut_spans, self.cut_spans[1:]):
            if prev.end != nxt.start:
                raise ValidationError("拆段切分区间必须首尾相接、无重叠")
        if len(set(self.new_node_ids)) != len(self.new_node_ids):
            raise ValidationError("拆段新节点编号不得重复")


@dataclass(frozen=True)
class MergeRecord(ChangeRecord):
    """合并：``source_nodes`` 按序拼成 ``new_node``，偏移由文本长度推出。"""

    source_nodes: tuple[str, ...]
    new_node: str

    def __post_init__(self) -> None:
        if len(self.source_nodes) < 2:
            raise ValidationError("合并至少需要两个源节点")
        if self.new_node in self.source_nodes:
            raise ValidationError("合并后的新节点不得复用源节点编号")
        if len(set(self.source_nodes)) != len(self.source_nodes):
            raise ValidationError("合并源节点不得重复")


@dataclass(frozen=True)
class ReplaceRecord(ChangeRecord):
    """同字替换：文本完全一致，身份（节点/令牌）整体重发。

    ``token_pairs`` 按字符位置给出旧令牌到新令牌的一一对应，
    是替换后仍能证明"同源"的链路；``node_pairs`` 给出节点身份对应；
    ``span_pairs`` 给出旧节点上旧区间到新区间的几何对应（同字时相同）。
    """

    node_pairs: tuple[tuple[str, str], ...]
    token_pairs: tuple[tuple[str, str], ...]
    span_pairs: Mapping[str, tuple[tuple[Span, Span], ...]] = field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        if not self.node_pairs:
            raise ValidationError("同字替换至少包含一个节点对")
        if not self.token_pairs:
            raise ValidationError("同字替换必须给出令牌替换对")
        old_nodes = [old for old, _ in self.node_pairs]
        if len(set(old_nodes)) != len(old_nodes):
            raise ValidationError("同字替换的旧节点不得重复")

    def closure(self) -> dict[str, str]:
        """旧令牌 -> 新令牌的一步映射。"""

        return dict(self.token_pairs)


@dataclass(frozen=True)
class UpgradeRecord(ChangeRecord):
    """密级上调：``node_id`` 的密级从 ``old`` 升到 ``new``（只许升高）。"""

    node_id: str
    old_classification: str
    new_classification: str

    def __post_init__(self) -> None:
        old = Classification(self.old_classification)
        new = Classification(self.new_classification)
        if new <= old:
            raise ValidationError("密级上调只能指向更高密级")


@dataclass(frozen=True)
class ChangeLog:
    """按修订顺序追加的变更记录流水。"""

    records: tuple[ChangeRecord, ...] = ()

    def append(self, record: ChangeRecord) -> "ChangeLog":
        if self.records and record.revision <= self.records[-1].revision:
            raise ValidationError("变更记录必须按修订号严格递增追加")
        return ChangeLog(self.records + (record,))

    def between(
        self, from_revision: int, to_revision: int
    ) -> tuple[ChangeRecord, ...]:
        return tuple(
            record
            for record in self.records
            if from_revision < record.revision <= to_revision
        )


class FailureCode(str, Enum):
    """锚点失效原因（内部复查可见，绝不原样外发）。"""

    NODE_GONE = "node_gone"
    SPAN_OUT_OF_RANGE = "span_out_of_range"
    ORIGIN_LOST = "origin_lost"
    ORIGIN_MISMATCH = "origin_mismatch"
    CLASSIFICATION_BREACH = "classification_breach"
    FRAGMENT_RETRACTED = "fragment_retracted"


@dataclass(frozen=True)
class AnchorFailure:
    """单个锚点的失效事实，供内部复查。"""

    anchor: str
    code: FailureCode
    detail: str
    record_revision: int | None


@dataclass(frozen=True)
class ResolvedAnchor:
    """一个锚点重定位后的内部结果。"""

    anchor: str
    fragment_id: str
    parts: tuple[FragmentPart, ...]
    origin_tokens: tuple[str, ...]
    current_classification: str
    ok: bool
    failure: AnchorFailure | None = None


@dataclass(frozen=True)
class SuspensionRecord:
    """整批挂起的内部记录：含每个失效锚点的可复查原因。"""

    batch_id: str
    reviewer_id: str
    disclosure_id: str
    submitted_revision: int
    current_revision: int
    failures: tuple[AnchorFailure, ...]
    submitted_anchors: tuple[str, ...]
    reason_summary: str


# --------------------------------------------------------------------------- #
# 纯函数式重定位引擎
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _WorkingState:
    """引擎内部：一个仍在追踪中的锚点切片。"""

    node_id: str
    span: Span
    origin_tokens: tuple[str, ...]


def _apply_split(
    state: _WorkingState, record: SplitRecord
) -> tuple[_WorkingState, ...] | None:
    if state.node_id != record.source_node:
        return (state,)
    produced: list[_WorkingState] = []
    cursor = 0
    for new_node, cut in zip(record.new_node_ids, record.cut_spans):
        lo = max(state.span.start, cut.start)
        hi = min(state.span.end, cut.end)
        if lo >= hi:
            continue
        local_lo = lo - cut.start
        local_hi = hi - cut.start
        produced.append(
            _WorkingState(
                node_id=new_node,
                span=Span(local_lo, local_hi),
                origin_tokens=state.origin_tokens[
                    cursor : cursor + (hi - lo)
                ],
            )
        )
        cursor += hi - lo
    if not produced or cursor != len(state.origin_tokens):
        return None
    return tuple(produced)


def _apply_merge(
    state: _WorkingState,
    record: MergeRecord,
    graph_before: ParagraphGraph,
) -> tuple[_WorkingState, ...] | None:
    if state.node_id not in record.source_nodes:
        return (state,)
    offset = 0
    for source_id in record.source_nodes:
        node = graph_before.node(source_id)
        if source_id == state.node_id:
            return (
                _WorkingState(
                    node_id=record.new_node,
                    span=Span(
                        state.span.start + offset, state.span.end + offset
                    ),
                    origin_tokens=state.origin_tokens,
                ),
            )
        offset += len(node.text)
    return None  # 理论不可达


def _apply_replace(
    state: _WorkingState,
    record: ReplaceRecord,
    graph_before: ParagraphGraph,
) -> tuple[_WorkingState, ...] | None:
    pair_map = dict(record.node_pairs)
    if state.node_id not in pair_map:
        return (state,)
    old_node = graph_before.node(state.node_id)
    if state.span.end > len(old_node.text):
        return None
    pairs = record.span_pairs.get(state.node_id, ())
    closure = record.closure()
    produced: list[_WorkingState] = []
    covered = 0
    for old_span, new_span in pairs:
        lo = max(state.span.start, old_span.start)
        hi = min(state.span.end, old_span.end)
        if lo >= hi:
            continue
        shifted = Span(
            new_span.start + (lo - old_span.start),
            new_span.start + (hi - old_span.start),
        )
        old_tokens = state.origin_tokens[covered : covered + (hi - lo)]
        covered += hi - lo
        new_tokens: list[str] = []
        for token in old_tokens:
            mapped = closure.get(token)
            if mapped is None:
                # 令牌链路断裂：同源性无法维持
                return None
            new_tokens.append(mapped)
        produced.append(
            _WorkingState(
                node_id=pair_map[state.node_id],
                span=shifted,
                origin_tokens=tuple(new_tokens),
            )
        )
    if covered != len(state.origin_tokens) or not produced:
        return None
    return tuple(produced)


def _group_parts(states: tuple[_WorkingState, ...]) -> tuple[FragmentPart, ...]:
    """同节点的相邻状态合并为一个切片，保持文稿顺序。"""

    by_node: dict[str, list[Span]] = {}
    order: list[str] = []
    for state in states:
        if state.node_id not in by_node:
            by_node[state.node_id] = []
            order.append(state.node_id)
        by_node[state.node_id].append(state.span)
    parts: list[FragmentPart] = []
    for node_id in order:
        spans = sorted(by_node[node_id], key=lambda span: span.start)
        merged: list[Span] = []
        for span in spans:
            if merged and span.start <= merged[-1].end:
                merged[-1] = Span(
                    merged[-1].start, max(merged[-1].end, span.end)
                )
            else:
                merged.append(span)
        parts.extend(FragmentPart(node_id, span) for span in merged)
    return tuple(parts)


def _token_closure(records: tuple[ChangeRecord, ...]) -> dict[str, str]:
    """跨多条同字替换记录，收集旧令牌 -> 新令牌的有向边。

    同一令牌可能被多次替换（r1: a->b，r2: b->c），这里只保留边，
    完整解析由 :func:`_resolve_token` 沿边走到终点。
    """

    edges: dict[str, str] = {}
    for record in records:
        if not isinstance(record, ReplaceRecord):
            continue
        for old, new in record.token_pairs:
            edges[old] = new
    return edges


def _resolve_token(edges: Mapping[str, str], token: str) -> str:
    """沿替换边把令牌解析到当前修订稿上的最终令牌（带环保护）。"""

    seen: set[str] = set()
    current = token
    while current in edges and current not in seen:
        seen.add(current)
        current = edges[current]
    return current


def relocate_anchor(
    anchor: str,
    fragment_id: str,
    baseline_parts: tuple[FragmentPart, ...],
    baseline_graph: ParagraphGraph,
    current_graph: ParagraphGraph,
    records: tuple[ChangeRecord, ...],
    current_fragment: PublicFragment | None,
    max_classification: str,
    graphs_before: Mapping[int, ParagraphGraph] | None = None,
) -> ResolvedAnchor:
    """把一个外部锚点从基线修订稿重定位到当前修订稿。

    纯函数，不持有任何状态。

    参数
    ----
    records:
        ``(baseline_revision, current_revision]`` 区间内的有序变更记录。
    graphs_before:
        每条记录生效前的段落图（键为记录的修订号）。合并与同字替换
        需要查旧节点长度/文本，缺失时回退到基线图（仅单条记录时正确）。
    current_fragment:
        该片段在当前修订稿上的形态；为 ``None`` 表示片段已整体收回。
    """

    ceiling = Classification(max_classification)
    history = dict(graphs_before or {})
    reasons = {record.revision: record.reason for record in records}

    # 初始化工作状态：每个基线切片对应一个状态，携带其溯源令牌。
    states: list[_WorkingState] = []
    baseline_tokens: list[str] = []
    for part in baseline_parts:
        node = baseline_graph.node(part.node_id)
        if part.span.end > len(node.text):
            return _fail(
                anchor,
                fragment_id,
                FailureCode.SPAN_OUT_OF_RANGE,
                f"基线区间超出节点 {part.node_id!r} 的段落长度",
                None,
                (FragmentPart(part.node_id, part.span),),
                (),
                ceiling.value,
            )
        tokens = node.slice_origins(part.span)
        baseline_tokens.extend(tokens)
        states.append(_WorkingState(part.node_id, part.span, tokens))

    closure = _token_closure(records)
    last_revision: int | None = None
    dead: AnchorFailure | None = None

    for record in records:
        last_revision = record.revision
        graph_before = history.get(record.revision, baseline_graph)
        next_states: list[_WorkingState] = []
        for state in states:
            if isinstance(record, SplitRecord):
                outcome = _apply_split(state, record)
            elif isinstance(record, MergeRecord):
                outcome = _apply_merge(state, record, graph_before)
            elif isinstance(record, ReplaceRecord):
                outcome = _apply_replace(state, record, graph_before)
            else:
                # 密级上调不改变几何位置与令牌
                outcome = (state,)
            if outcome is None:
                if isinstance(record, ReplaceRecord):
                    code = FailureCode.ORIGIN_LOST
                    detail = (
                        f"同字替换在修订 {record.revision} 丢失令牌链路，"
                        f"节点 {state.node_id!r}；"
                        f"变更原因: {record.reason!r}"
                    )
                else:
                    code = FailureCode.SPAN_OUT_OF_RANGE
                    detail = (
                        f"变更后锚点位置在修订 {record.revision} 不再被存活"
                        f"片段覆盖，节点 {state.node_id!r}；"
                        f"变更原因: {record.reason!r}"
                    )
                dead = AnchorFailure(anchor, code, detail, record.revision)
                break
            next_states.extend(outcome)
        if dead is not None:
            break
        states = next_states

    if dead is not None:
        return ResolvedAnchor(
            anchor=anchor,
            fragment_id=fragment_id,
            parts=(),
            origin_tokens=(),
            current_classification=ceiling.value,
            ok=False,
            failure=dead,
        )

    # 闸门 1：当前段落图中节点仍存在、区间仍合法。
    for state in states:
        if not current_graph.has_node(state.node_id):
            return _fail(
                anchor,
                fragment_id,
                FailureCode.NODE_GONE,
                f"节点 {state.node_id!r} 在当前修订稿中不存在",
                last_revision,
                (FragmentPart(state.node_id, state.span),),
                tuple(state.origin_tokens),
                ceiling.value,
            )
        node = current_graph.node(state.node_id)
        if state.span.end > len(node.text):
            return _fail(
                anchor,
                fragment_id,
                FailureCode.SPAN_OUT_OF_RANGE,
                f"节点 {state.node_id!r} 上的区间 {state.span} 越界",
                last_revision,
                (FragmentPart(state.node_id, state.span),),
                tuple(state.origin_tokens),
                node.classification.value,
            )

    # 闸门 2：同源性——当前令牌须与基线令牌经闭包映射后的序列完全一致。
    current_tokens: list[str] = []
    highest = Classification.PUBLIC
    for state in states:
        node = current_graph.node(state.node_id)
        current_tokens.extend(node.slice_origins(state.span))
        if node.classification > highest:
            highest = node.classification

    expected = tuple(
        _resolve_token(closure, token) for token in baseline_tokens
    )
    if len(current_tokens) != len(expected) or tuple(current_tokens) != expected:
        return _fail(
            anchor,
            fragment_id,
            FailureCode.ORIGIN_MISMATCH,
            "当前位置的溯源令牌与基线锚点不同源",
            last_revision,
            _group_parts(tuple(states)),
            tuple(current_tokens),
            highest.value,
        )

    # 闸门 3：密级合法性——当前位置密级不得超过审核方天花板。
    if highest > ceiling:
        node_ids = sorted({state.node_id for state in states})
        return _fail(
            anchor,
            fragment_id,
            FailureCode.CLASSIFICATION_BREACH,
            f"节点 {node_ids} 当前密级 {highest.value} "
            f"超过审核方天花板 {ceiling.value}"
            + _reason_suffix(reasons, last_revision),
            last_revision,
            _group_parts(tuple(states)),
            tuple(current_tokens),
            highest.value,
        )

    parts = _group_parts(tuple(states))

    # 闸门 4：该片段仍对该审核方公开，且公开边界仍完整覆盖锚点位置。
    if current_fragment is None:
        return _fail(
            anchor,
            fragment_id,
            FailureCode.FRAGMENT_RETRACTED,
            f"片段 {fragment_id!r} 已从可公开范围收回"
            + _reason_suffix(reasons, last_revision),
            last_revision,
            parts,
            tuple(current_tokens),
            highest.value,
        )
    coverage: dict[str, list[Span]] = {}
    for part in current_fragment.parts:
        coverage.setdefault(part.node_id, []).append(part.span)
    for part in parts:
        if not _is_covered(part.span, coverage.get(part.node_id, ())):
            return _fail(
                anchor,
                fragment_id,
                FailureCode.FRAGMENT_RETRACTED,
                f"片段 {fragment_id!r} 的公开边界已收缩，"
                f"不再覆盖节点 {part.node_id!r} 上的 {part.span}"
                + _reason_suffix(reasons, last_revision),
                last_revision,
                parts,
                tuple(current_tokens),
                highest.value,
            )

    return ResolvedAnchor(
        anchor=anchor,
        fragment_id=fragment_id,
        parts=parts,
        origin_tokens=tuple(current_tokens),
        current_classification=highest.value,
        ok=True,
    )


def _is_covered(span: Span, windows: Sequence[Span]) -> bool:
    """``span`` 是否完整落在公开窗口的并集内。

    先把相邻/重叠窗口归并成不相交区间，再判断包含关系：
    窗口 ``[1,3)`` 与 ``[3,5)`` 的并集完整覆盖锚点 ``[1,5)``。
    """

    if not windows:
        return False
    ordered = sorted(windows, key=lambda item: item.start)
    merged: list[Span] = [ordered[0]]
    for window in ordered[1:]:
        if window.start <= merged[-1].end:
            merged[-1] = Span(
                merged[-1].start, max(merged[-1].end, window.end)
            )
        else:
            merged.append(window)
    return any(
        window.start <= span.start and span.end <= window.end
        for window in merged
    )


def _reason_suffix(
    reasons: Mapping[int, str], revision: int | None
) -> str:
    if revision is None or revision not in reasons:
        return ""
    return f"；变更原因: {reasons[revision]!r}"


def _fail(
    anchor: str,
    fragment_id: str,
    code: FailureCode,
    detail: str,
    revision: int | None,
    parts: tuple[FragmentPart, ...],
    tokens: tuple[str, ...],
    classification_value: str,
) -> ResolvedAnchor:
    return ResolvedAnchor(
        anchor=anchor,
        fragment_id=fragment_id,
        parts=parts,
        origin_tokens=tokens,
        current_classification=classification_value,
        ok=False,
        failure=AnchorFailure(anchor, code, detail, revision),
    )
