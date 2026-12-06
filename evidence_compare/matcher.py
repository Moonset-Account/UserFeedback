"""共同栏流与脚注归属的穷尽比对求解器。

求解模型（对题面的形式化）：

1. 每项声明的签认原文必须由**有序物理块序列**逐字拼接得到
   （``''.join(block.text) == declaration.text``，不做任何归一化）。
2. 序列内相邻块要么是同一栏给定顺序中的紧邻块，要么由一条候选
   跨页/跨栏正文续接边连接。
3. 所有声明共享同一套栏流：各声明选中的续接边合并后必须仍是合法
   有向流（每块至多一个前驱/后继、无环）。
4. 同一物理正文块在所有声明的归属序列中至多出现一次。
5. 序列内每个注号锚点必须归属到一条候选脚注链：注号相同且链首与
   锚点同页同栏（处理同页跨栏重新编号）；各锚点解析出的规范注释
   多重集合必须等于该声明 ``references``（原文实际引用的注释）。
   脚注链由候选 footnote 续接边枚举而成；不同链不得共用同一物理
   脚注片段（同一链被多次引用除外）。

搜索是带回溯的 CSP：按候选数升序安排声明（MRV），穷尽所有可行
全局解释；在小规模合成数据上可完整枚举。``max_solutions`` 是安全
阀门，触顶时报告 ``complete=False``，绝不把部分枚举冒充“所有可行
解释”。
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from typing import Any

from .footnotes import FootnoteChain, chains_for_anchor, enumerate_chains
from .model import (
    BODY_EDGE,
    FOOTNOTE_EDGE,
    Anchor,
    Declaration,
    Edge,
    Locator,
    Scenario,
)


# --------------------------------------------------------------------- evidence
@dataclass(frozen=True)
class AnchorResolution:
    anchor_id: str
    label: str
    note_id: str
    chain: FootnoteChain

    def to_dict(self) -> dict[str, Any]:
        return {
            "anchor_id": self.anchor_id,
            "label": self.label,
            "note_id": self.note_id,
            "chain": self.chain.to_dict(),
        }


@dataclass(frozen=True)
class SpanOption:
    """一项声明的一个逐字还原候选（块序列 + 所依赖的正文边）。"""

    decl_id: str
    block_ids: tuple[str, ...]
    body_edge_ids: tuple[str, ...]
    reconstructed_text: str
    start: Locator
    end: Locator
    anchor_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "declaration_id": self.decl_id,
            "block_ids": list(self.block_ids),
            "body_edge_ids": list(self.body_edge_ids),
            "reconstructed_text": self.reconstructed_text,
            "start": self.start.to_dict(),
            "end": self.end.to_dict(),
            "anchor_ids": list(self.anchor_ids),
        }


@dataclass(frozen=True)
class DeclarationAssignment:
    decl_id: str
    span: SpanOption
    resolutions: tuple[AnchorResolution, ...]

    def signature(self) -> tuple:
        return (
            self.decl_id,
            self.span.block_ids,
            self.span.body_edge_ids,
            tuple((r.anchor_id, r.chain.chain_id, r.note_id) for r in self.resolutions),
        )


@dataclass(frozen=True)
class Attribution:
    """一个声明在某一类解释下的完整归属证据。"""

    declaration_id: str
    primary: Locator
    span: tuple[Locator, ...]
    block_ids: tuple[str, ...]
    reconstructed_text: str
    body_edge_ids: tuple[str, ...]
    footnote_resolutions: tuple[AnchorResolution, ...]
    supporting_solution_count: int
    check_items: tuple[str, ...]
    footnote_variants: tuple[tuple[AnchorResolution, ...], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "declaration_id": self.declaration_id,
            "primary_locator": self.primary.to_dict(),
            "span_locators": [loc.to_dict() for loc in self.span],
            "block_ids": list(self.block_ids),
            "reconstructed_text": self.reconstructed_text,
            "body_edge_ids": list(self.body_edge_ids),
            "footnote_resolutions": [r.to_dict() for r in self.footnote_resolutions],
            "footnote_mapping_variants": [
                [r.to_dict() for r in variant] for variant in self.footnote_variants
            ],
            "supporting_solution_count": self.supporting_solution_count,
            "clickable_review": {
                "primary_markdown": self.primary.markdown_link(),
                "primary_url": self.primary.review_url,
                "span_markdown": [loc.markdown_link() for loc in self.span],
            },
            "check_items": list(self.check_items),
        }


@dataclass(frozen=True)
class AmbiguousAttribution:
    declaration_id: str
    distinct_attribution_count: int
    distinct_landing_count: int
    alternatives: tuple[Attribution, Attribution]
    all_landings: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "declaration_id": self.declaration_id,
            "status": "ambiguous",
            "distinct_attribution_count": self.distinct_attribution_count,
            "distinct_landing_count": self.distinct_landing_count,
            "alternatives": [a.to_dict() for a in self.alternatives],
            "all_landings": list(self.all_landings),
        }


@dataclass(frozen=True)
class ComparisonReport:
    title: str
    feasible: bool
    complete: bool
    truncated: bool
    solution_count: int
    determined: tuple[Attribution, ...]
    ambiguous: tuple[AmbiguousAttribution, ...]
    diagnostics: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    declaration_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "feasible": self.feasible,
            "complete_enumeration": self.complete,
            "truncated": self.truncated,
            "solution_count": self.solution_count,
            "summary": {
                "declaration_count": self.declaration_count,
                "determined_count": len(self.determined),
                "ambiguous_count": len(self.ambiguous),
            },
            "determined": [a.to_dict() for a in self.determined],
            "ambiguous": [a.to_dict() for a in self.ambiguous],
            "diagnostics": list(self.diagnostics),
            "warnings": list(self.warnings),
        }


# --------------------------------------------------------------------- span walk
def reconstruct_text(scenario: Scenario, block_ids: tuple[str, ...] | list[str]) -> str:
    return "".join(scenario.block_by_id[bid].text for bid in block_ids)


def enumerate_span_options(decl: Declaration, scenario: Scenario) -> list[SpanOption]:
    """枚举声明文本的所有逐字块序列候选。

    从每个块起步做前缀受限 DFS：当前拼接不是声明原文前缀时立即剪枝；
    拼接恰好等于原文时记录候选并停止该分支延伸（块文本均非空时，
    继续延伸不可能再等于原文）。
    """
    target = decl.text
    max_blocks = scenario.options.max_span_blocks
    options: list[SpanOption] = []
    seen: set[tuple[tuple[str, ...], tuple[str, ...]]] = set()

    def record(path: list[str], edges_used: list[str], concat: str) -> None:
        key = (tuple(path), tuple(edges_used))
        if key in seen:
            return
        seen.add(key)
        first = scenario.block_by_id[path[0]]
        last = scenario.block_by_id[path[-1]]
        anchor_ids = tuple(
            sorted(
                {
                    a.id
                    for bid in path
                    for a in scenario.anchors_by_block.get(bid, [])
                },
                key=lambda aid: (
                    path.index(scenario.anchor_by_id[aid].block_id),
                    aid,
                ),
            )
        )
        options.append(
            SpanOption(
                decl_id=decl.id,
                block_ids=tuple(path),
                body_edge_ids=tuple(edges_used),
                reconstructed_text=concat,
                start=first.locator(),
                end=last.locator(),
                anchor_ids=anchor_ids,
            )
        )

    def dfs(cur_id: str, path: list[str], edges_used: list[str], concat: str) -> None:
        if concat == target:
            record(path, edges_used, concat)
            return
        if len(path) >= max_blocks:
            return
        # 后继 1：同栏给定顺序的紧邻块。
        nxt = scenario.next_in_column.get(cur_id)
        if nxt is not None and nxt.id not in path:
            new_concat = concat + nxt.text
            if target.startswith(new_concat):
                path.append(nxt.id)
                dfs(nxt.id, path, edges_used, new_concat)
                path.pop()
        # 后继 2：候选正文续接边。
        for edge in scenario.body_out_edges.get(cur_id, []):
            nxt_block = scenario.block_by_id.get(edge.target)
            if nxt_block is None or nxt_block.id in path:
                continue
            new_concat = concat + nxt_block.text
            if not target.startswith(new_concat):
                continue
            path.append(nxt_block.id)
            edges_used.append(edge.id)
            dfs(nxt_block.id, path, edges_used, new_concat)
            edges_used.pop()
            path.pop()

    if target == "":
        # 空声明：空序列候选（无落点），交由上层按 references 处理。
        options.append(
            SpanOption(
                decl_id=decl.id,
                block_ids=(),
                body_edge_ids=(),
                reconstructed_text="",
                start=Locator(page=0, box="", block_id=""),
                end=Locator(page=0, box="", block_id=""),
                anchor_ids=(),
            )
        )
        return options

    for start in scenario.blocks:
        if not target.startswith(start.text):
            continue
        dfs(start.id, [start.id], [], start.text)

    options.sort(key=lambda o: (o.block_ids, o.body_edge_ids))
    return options


# ----------------------------------------------------------------- footnotes CSP
def _bundle_is_self_consistent(bundle: tuple[AnchorResolution, ...]) -> bool:
    owner: dict[str, str] = {}
    for res in bundle:
        for fid in res.chain.fragment_ids:
            old = owner.get(fid)
            if old is not None and old != res.chain.chain_id:
                return False
            owner[fid] = res.chain.chain_id
    return True


def enumerate_assignments(
    decl: Declaration,
    scenario: Scenario,
    chains: list[FootnoteChain],
) -> list[DeclarationAssignment]:
    """为一项声明枚举“块序列 × 锚点脚注归属”的全部可行组合。"""
    assignments: list[DeclarationAssignment] = []
    ref_counter = Counter(decl.references)

    for span in enumerate_span_options(decl, scenario):
        anchors = [scenario.anchor_by_id[aid] for aid in span.anchor_ids]
        candidate_lists: list[list[AnchorResolution]] = []
        for anchor in anchors:
            candidates = chains_for_anchor(anchor, scenario, chains)
            if not candidates:
                candidate_lists = []
                break
            candidate_lists.append(
                [
                    AnchorResolution(
                        anchor_id=anchor.id, label=anchor.label, note_id=c.note_id, chain=c
                    )
                    for c in candidates
                ]
            )

        if not candidate_lists:
            bundles: list[tuple[AnchorResolution, ...]] = [()] if not anchors else []
        else:
            bundles = []

            def product(i: int, acc: list[AnchorResolution]) -> None:
                if i == len(candidate_lists):
                    bundles.append(tuple(acc))
                    return
                for res in candidate_lists[i]:
                    acc.append(res)
                    product(i + 1, acc)
                    acc.pop()

            product(0, [])

        for bundle in bundles:
            if Counter(r.note_id for r in bundle) != ref_counter:
                continue
            if not _bundle_is_self_consistent(bundle):
                continue
            assignments.append(
                DeclarationAssignment(decl_id=decl.id, span=span, resolutions=bundle)
            )
    # 去重（不同锚点顺序不会发生，但签名去重保险）。
    unique: dict[tuple, DeclarationAssignment] = {}
    for a in assignments:
        unique.setdefault(a.signature(), a)
    return list(unique.values())


# ----------------------------------------------------------------- edge union
def validate_edge_union(
    edge_ids: set[str], kind: str, scenario: Scenario
) -> str | None:
    """校验合并后的边集构成合法有向流：端点度数 ≤1 且无环。"""
    edges: list[Edge] = []
    for eid in edge_ids:
        edge = scenario.edge_by_id.get(eid)
        if edge is None:
            return f"边 {eid} 不存在"
        if edge.kind != kind:
            return f"边 {eid} 类型应为 {kind}"
        edges.append(edge)
    out_deg: dict[str, int] = Counter()
    in_deg: dict[str, int] = Counter()
    graph: dict[str, list[str]] = {}
    for e in edges:
        out_deg[e.source] += 1
        in_deg[e.target] += 1
        graph.setdefault(e.source, []).append(e.target)
    for node, deg in out_deg.items():
        if deg > 1:
            return f"实体 {node} 在合并流中有 {deg} 条出边（同一物理块不能分叉）"
    for node, deg in in_deg.items():
        if deg > 1:
            return f"实体 {node} 在合并流中有 {deg} 条入边（同一物理块不能有两个前驱）"
    # 环检测（三色 DFS）。
    color: dict[str, int] = {}

    def visit(node: str) -> bool:
        color[node] = 1
        for nxt in graph.get(node, []):
            if color.get(nxt, 0) == 1:
                return True
            if color.get(nxt, 0) == 0 and visit(nxt):
                return True
        color[node] = 2
        return False

    for node in list(graph):
        if color.get(node, 0) == 0 and visit(node):
            return f"边集 {sorted(edge_ids)} 中存在有向环"
    return None


# --------------------------------------------------------------------- solver
@dataclass
class _Solution:
    assignments: dict[str, DeclarationAssignment]
    signature: str


def compare_scenario(scenario: Scenario) -> ComparisonReport:
    chains = enumerate_chains(scenario)
    candidates: dict[str, list[DeclarationAssignment]] = {}
    for decl in scenario.declarations:
        candidates[decl.id] = enumerate_assignments(decl, scenario, chains)

    warnings: list[str] = []
    for decl in scenario.declarations:
        if not candidates[decl.id]:
            continue

    order = sorted(
        scenario.declarations,
        key=lambda d: (len(candidates[d.id]), d.id),
    )

    solutions: list[_Solution] = []
    seen_sigs: set[str] = set()
    state = {"truncated": False}

    used_body_blocks: set[str] = set()
    fn_fragment_owner: dict[str, str] = {}
    chosen_body_edges: set[str] = set()
    chosen_fn_edges: set[str] = set()
    chosen_chains: set[str] = set()
    chosen: dict[str, DeclarationAssignment] = {}

    def signature_of() -> str:
        return json.dumps(
            [
                [
                    d.id,
                    list(chosen[d.id].span.block_ids),
                    list(chosen[d.id].span.body_edge_ids),
                    [
                        [r.anchor_id, r.chain.chain_id, r.note_id]
                        for r in chosen[d.id].resolutions
                    ],
                ]
                for d in scenario.declarations
            ],
            ensure_ascii=False,
            sort_keys=True,
        )

    def try_assign(assn: DeclarationAssignment) -> tuple[bool, str]:
        span = assn.span
        for bid in span.block_ids:
            if bid in used_body_blocks:
                owner = next(
                    (d.id for d in scenario.declarations if d.id in chosen and bid in chosen[d.id].span.block_ids),
                    "?",
                )
                return False, f"正文块 {bid} 已归属声明 {owner}（同一物理块只可归属一次）"
        new_body_edges = chosen_body_edges | set(span.body_edge_ids)
        err = validate_edge_union(new_body_edges, BODY_EDGE, scenario)
        if err:
            return False, err
        # 脚注片段独占性 / 脚注边流合法性。
        for res in assn.resolutions:
            cid = res.chain.chain_id
            for fid in res.chain.fragment_ids:
                owner_chain = fn_fragment_owner.get(fid)
                if owner_chain is not None and owner_chain != cid:
                    return False, f"脚注片段 {fid} 已属于另一条候选脚注链 {owner_chain}"
        new_fn_edges = chosen_fn_edges | {
            eid for r in assn.resolutions for eid in r.chain.edge_ids
        }
        err = validate_edge_union(new_fn_edges, FOOTNOTE_EDGE, scenario)
        if err:
            return False, err
        return True, ""

    def apply(assn: DeclarationAssignment) -> None:
        span = assn.span
        used_body_blocks.update(span.block_ids)
        chosen_body_edges.update(span.body_edge_ids)
        for res in assn.resolutions:
            chosen_fn_edges.update(res.chain.edge_ids)
            chosen_chains.add(res.chain.chain_id)
            for fid in res.chain.fragment_ids:
                fn_fragment_owner[fid] = res.chain.chain_id
        chosen[assn.decl_id] = assn

    def undo(assn: DeclarationAssignment) -> None:
        span = assn.span
        for bid in span.block_ids:
            used_body_blocks.discard(bid)
        # 边/片段归属按当前 chosen 重建（小规模，简单可靠）。
        chosen_body_edges.clear()
        chosen_fn_edges.clear()
        fn_fragment_owner.clear()
        chosen_chains.clear()
        for d_id, other in chosen.items():
            if d_id == assn.decl_id:
                continue
            chosen_body_edges.update(other.span.body_edge_ids)
            for res in other.resolutions:
                chosen_fn_edges.update(res.chain.edge_ids)
                chosen_chains.add(res.chain.chain_id)
                for fid in res.chain.fragment_ids:
                    fn_fragment_owner[fid] = res.chain.chain_id
        del chosen[assn.decl_id]

    def bt(index: int) -> None:
        if len(solutions) >= scenario.options.max_solutions:
            state["truncated"] = True
            return
        if index == len(order):
            sig = signature_of()
            if sig not in seen_sigs:
                seen_sigs.add(sig)
                solutions.append(_Solution(dict(chosen), sig))
            return
        decl = order[index]
        for assn in candidates[decl.id]:
            if len(solutions) >= scenario.options.max_solutions:
                state["truncated"] = True
                return
            ok, _reason = try_assign(assn)
            if not ok:
                continue
            apply(assn)
            bt(index + 1)
            undo(assn)

    bt(0)

    if not solutions:
        diagnostics = diagnose(scenario, candidates, chains)
        return ComparisonReport(
            title=scenario.title,
            feasible=False,
            complete=not state["truncated"],
            truncated=state["truncated"],
            solution_count=0,
            determined=(),
            ambiguous=(),
            diagnostics=tuple(diagnostics),
            warnings=tuple(warnings),
            declaration_count=len(scenario.declarations),
        )

    if state["truncated"]:
        warnings.append(
            f"可行解释数达到上限 {scenario.options.max_solutions}，枚举被截断；"
            "以下分类基于已枚举解释，未声明覆盖全部可行解释。"
        )

    determined, ambiguous = classify(scenario, solutions)
    return ComparisonReport(
        title=scenario.title,
        feasible=True,
        complete=not state["truncated"],
        truncated=state["truncated"],
        solution_count=len(solutions),
        determined=tuple(determined),
        ambiguous=tuple(ambiguous),
        warnings=tuple(warnings),
        declaration_count=len(scenario.declarations),
    )


# --------------------------------------------------------------------- classify
def _check_items(scenario: Scenario, assn: DeclarationAssignment, group_size: int) -> tuple[str, ...]:
    span = assn.span
    items: list[str] = [
        f"逐字拼接 {len(span.block_ids)} 个物理块文本等于声明原文（{len(span.reconstructed_text)} 字符，精确匹配）",
    ]
    for bid in span.block_ids:
        loc = scenario.block_by_id[bid].locator()
        items.append(
            f"物理块 {bid}：第{loc.page}页 第{loc.column}栏 框{loc.box}（可点击复核链接 {loc.review_url}）"
        )
    for eid in span.body_edge_ids:
        edge = scenario.edge_by_id[eid]
        items.append(f"栏流续接边 {eid}：{edge.source} → {edge.target}")
    for res in assn.resolutions:
        c = res.chain
        frag_desc = "、".join(
            f"{fid}@第{scenario.fragment_by_id[fid].page}页框{scenario.fragment_by_id[fid].box}"
            for fid in c.fragment_ids
        )
        edge_desc = f"，续接边 {','.join(c.edge_ids)}" if c.edge_ids else ""
        items.append(
            f"注号锚点 {res.anchor_id}（印刷注号 {res.label}）归属规范注释 "
            f"{res.note_id}；脚注链 {c.chain_id} 含片段 {frag_desc}{edge_desc}"
        )
    if not assn.resolutions:
        items.append("该声明未引用注号（references 为空），无需脚注归属")
    items.append(f"该归属在 {group_size} 个可行全局解释中出现")
    return tuple(items)


def _attribution(
    scenario: Scenario,
    decl_id: str,
    members: list[tuple[_Solution, DeclarationAssignment]],
) -> Attribution:
    representative = members[0][1]
    assn = representative
    count = len(members)
    span_locs = tuple(scenario.block_by_id[bid].locator() for bid in assn.span.block_ids)
    # 同一落点组内可能有不同的脚注链选择（例如续接边是否采用）；全部保留。
    variants: list[tuple[AnchorResolution, ...]] = []
    seen_variant_sigs: set[tuple] = set()
    for _sol, member_assn in members:
        sig = tuple((r.anchor_id, r.chain.chain_id) for r in member_assn.resolutions)
        if sig not in seen_variant_sigs:
            seen_variant_sigs.add(sig)
            variants.append(member_assn.resolutions)
    items = _check_items(scenario, assn, count)
    if len(variants) > 1:
        chain_descs = []
        for variant in variants:
            parts = []
            for res in variant:
                edge_desc = f"，续接边{','.join(res.chain.edge_ids)}" if res.chain.edge_ids else ""
                parts.append(f"{res.anchor_id}→{res.chain.chain_id}{edge_desc}")
            chain_descs.append("；".join(parts) or "无锚点")
        items = items + (
            f"同一物理落点下存在 {len(variants)} 种脚注链选择（候选续接边取舍不同），"
            f"均满足 references 约束且不改变页/框落点：{' || '.join(chain_descs)}",
        )
    return Attribution(
        declaration_id=decl_id,
        primary=assn.span.start,
        span=span_locs,
        block_ids=assn.span.block_ids,
        reconstructed_text=assn.span.reconstructed_text,
        body_edge_ids=assn.span.body_edge_ids,
        footnote_resolutions=assn.resolutions,
        supporting_solution_count=count,
        check_items=items,
        footnote_variants=tuple(variants),
    )


def classify(
    scenario: Scenario, solutions: list[_Solution]
) -> tuple[list[Attribution], list[AmbiguousAttribution]]:
    determined: list[Attribution] = []
    ambiguous: list[AmbiguousAttribution] = []

    for decl in scenario.declarations:
        # 按完整块序列（归属签名）分组，保持首次出现顺序。
        groups: dict[tuple[str, ...], list[tuple[_Solution, DeclarationAssignment]]] = {}
        order_seen: list[tuple[str, ...]] = []
        for sol in solutions:
            assn = sol.assignments[decl.id]
            key = assn.span.block_ids
            if key not in groups:
                groups[key] = []
                order_seen.append(key)
            groups[key].append((sol, assn))

        if len(groups) == 1:
            key = order_seen[0]
            members = groups[key]
            determined.append(_attribution(scenario, decl.id, members))
            continue

        # 多个不同归属：收集不同的主落点，挑两个可核对的不同落点。
        grouped_attrs: list[Attribution] = []
        primary_keys: dict[tuple, Attribution] = {}
        for key in order_seen:
            members = groups[key]
            attr = _attribution(scenario, decl.id, members)
            grouped_attrs.append(attr)
            pk = (attr.primary.page, attr.primary.column, str(attr.primary.box), attr.primary.block_id)
            primary_keys.setdefault(pk, attr)

        # 优先选择主落点 (页,栏,框) 不同的两个；按页/栏/框确定性排序。
        distinct_primary = list(primary_keys.values())
        distinct_primary.sort(
            key=lambda a: (a.primary.page, a.primary.column, str(a.primary.box), a.primary.block_id)
        )
        if len(distinct_primary) >= 2:
            alternatives = (distinct_primary[0], distinct_primary[1])
            landing_count = len(distinct_primary)
        else:
            # 同一主块但续接序列不同：取前两个完整归属，差异体现在后续框。
            alternatives = (grouped_attrs[0], grouped_attrs[1])
            landing_count = len(distinct_primary)

        all_landings = tuple(
            {
                "page": a.primary.page,
                "column": a.primary.column,
                "box": a.primary.box,
                "block_id": a.primary.block_id,
                "block_sequence": list(a.block_ids),
                "supporting_solution_count": a.supporting_solution_count,
                "review_url": a.primary.review_url,
                "markdown_link": a.primary.markdown_link(),
            }
            for a in distinct_primary
        )
        ambiguous.append(
            AmbiguousAttribution(
                declaration_id=decl.id,
                distinct_attribution_count=len(groups),
                distinct_landing_count=landing_count,
                alternatives=alternatives,
                all_landings=all_landings,
            )
        )
    return determined, ambiguous


# --------------------------------------------------------------------- diagnostics
def _best_prefix(decl: Declaration, scenario: Scenario) -> tuple[int, str]:
    target = decl.text
    best = 0
    best_example = ""

    def walk(cur: str, path: list[str], concat: str) -> None:
        nonlocal best, best_example
        k = 0
        for ch_t, ch_c in zip(target, concat):
            if ch_t != ch_c:
                break
            k += 1
        if k > best:
            best = k
            best_example = " + ".join(f"{bid}({scenario.block_by_id[bid].box})" for bid in path)
        if len(path) >= scenario.options.max_span_blocks:
            return
        nxt = scenario.next_in_column.get(cur)
        neighbors = []
        if nxt is not None:
            neighbors.append(nxt.id)
        neighbors.extend(e.target for e in scenario.body_out_edges.get(cur, []))
        for nid in neighbors:
            if nid in path or nid not in scenario.block_by_id:
                continue
            walk(nid, path + [nid], concat + scenario.block_by_id[nid].text)

    for start in scenario.blocks:
        walk(start.id, [start.id], start.text)
    return best, best_example


def diagnose(
    scenario: Scenario,
    candidates: dict[str, list[DeclarationAssignment]],
    chains: list[FootnoteChain],
) -> list[str]:
    problems: list[str] = []
    locally_ok = True
    for decl in scenario.declarations:
        cands = candidates[decl.id]
        span_options = enumerate_span_options(decl, scenario)
        if not span_options:
            locally_ok = False
            best, example = _best_prefix(decl, scenario)
            problems.append(
                f"声明 {decl.id}：不存在可逐字还原其原文（{len(decl.text)} 字符）的块序列；"
                f"所有拼接最长仅匹配前 {best} 字符" + (f"，例如路径 {example}" if example else "")
            )
            continue
        if not cands:
            locally_ok = False
            details: list[str] = []
            for span in span_options[:6]:
                anchor_notes = []
                for aid in span.anchor_ids:
                    anchor = scenario.anchor_by_id[aid]
                    block = scenario.block_by_id[anchor.block_id]
                    matched = chains_for_anchor(anchor, scenario, chains)
                    avail = sorted({c.note_id for c in matched})
                    anchor_notes.append(
                        f"锚点 {aid}(注号{anchor.label},第{block.page}页第{block.column}栏框{block.box})"
                        f"可归属注释 {avail or '无'}"
                    )
                details.append(
                    f"块序列 {list(span.block_ids)} 文本匹配，但引用约束 "
                    f"要求 {list(decl.references)}；{'; '.join(anchor_notes) or '该序列不含任何锚点'}"
                )
            problems.append(
                f"声明 {decl.id}：有 {len(span_options)} 个文本匹配序列，但没有满足"
                f"实际引用注释 {list(decl.references)} 与脚注归属规则的组合。"
                + " | ".join(details)
            )

    if locally_ok:
        # 每个声明都有局部候选，但全局回溯无解 → 资源/流冲突。
        contention: dict[str, set[str]] = {}
        for decl in scenario.declarations:
            for assn in candidates[decl.id]:
                for bid in assn.span.block_ids:
                    contention.setdefault(bid, set()).add(decl.id)
        contested = {bid: ds for bid, ds in contention.items() if len(ds) > 1}
        if contested:
            desc = []
            for bid, ds in sorted(contested.items()):
                b = scenario.block_by_id.get(bid)
                loc = f"第{b.page}页第{b.column}栏框{b.box}" if b else bid
                desc.append(f"块 {bid}（{loc}）被声明 {sorted(ds)} 的候选同时需要")
            problems.append(
                "各声明局部均能还原，但不存在共同解释：同一物理块无法只归属一次。争抢情况："
                + "；".join(desc)
            )
        else:
            problems.append(
                "各声明局部均有可行归属，但合并栏流边或脚注链约束后无共同解释"
                "（候选续接边合并出现分叉/环或脚注片段冲突）。"
            )
    return problems


# --------------------------------------------------------------------- public API
def compare(scenario: Scenario) -> ComparisonReport:
    """对已解析的 :class:`Scenario` 执行比对，返回结构化报告。"""
    return compare_scenario(scenario)


def compare_dict(data: dict[str, Any]) -> dict[str, Any]:
    """接受与输入 JSON 同构的 dict，返回可 JSON 序列化的报告 dict。"""
    scenario = Scenario.from_dict(data)
    return compare_scenario(scenario).to_dict()
