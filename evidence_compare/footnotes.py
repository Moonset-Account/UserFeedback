"""脚注链枚举。

同一页不同栏的注号会重新编号，因此注号的命名空间是
``(页, 栏, 注号)``。脚注片段可以经 ``kind="footnote"`` 的续接边
跨页串成一条脚注链；候选边可能分叉，所以这里枚举所有“以带注号的
片段为链首”的简单有向路径，作为锚点可归属的候选脚注链。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

from .model import Anchor, FootnoteFragment, Locator, Scenario


@dataclass(frozen=True)
class FootnoteChain:
    """一条可被注号锚点归属的脚注链（链首带印刷注号）。"""

    chain_id: str
    note_id: str
    label: str
    head_id: str
    head_locator: Locator
    fragment_ids: tuple[str, ...]
    edge_ids: tuple[str, ...]
    texts: tuple[str, ...]

    @property
    def full_text(self) -> str:
        return "".join(self.texts)

    def to_dict(self) -> dict:
        return {
            "chain_id": self.chain_id,
            "note_id": self.note_id,
            "label": self.label,
            "head_id": self.head_id,
            "head_locator": self.head_locator.to_dict(),
            "fragment_ids": list(self.fragment_ids),
            "edge_ids": list(self.edge_ids),
            "text": self.full_text,
        }


def _simple_paths(
    start: FootnoteFragment,
    graph_out: dict[str, list],
    fragments: dict[str, FootnoteFragment],
    max_nodes: int,
) -> Iterator[tuple[tuple[str, ...], tuple[str, ...]]]:
    """枚举从 start 出发的所有简单有向路径（含单点路径）。

    产出 ``(片段id序列, 边id序列)``。候选边分叉时每条路径都是一种
    可能的续接解释。
    """

    def dfs(node: str, nodes: list[str], edges: list[str]) -> Iterator[tuple[tuple[str, ...], tuple[str, ...]]]:
        yield tuple(nodes), tuple(edges)
        if len(nodes) >= max_nodes:
            return
        for edge in graph_out.get(node, []):
            if edge.target in nodes:
                continue  # 简单路径，避免环
            nxt = fragments.get(edge.target)
            if nxt is None:
                continue
            nodes.append(edge.target)
            edges.append(edge.id)
            yield from dfs(edge.target, nodes, edges)
            edges.pop()
            nodes.pop()

    yield from dfs(start.id, [start.id], [])


def enumerate_chains(scenario: Scenario, max_chain_fragments: int = 32) -> list[FootnoteChain]:
    """枚举全部候选脚注链。

    每个带 ``label`` 的脚注片段都作为链首；沿 footnote 续接边的每条
    简单路径形成一条候选链。链的规范注释 id 取链首片段的 ``note_id``，
    缺省时用 ``physical:<head_id>``（表示仅有物理定位、未给规范 id）。
    """
    chains: list[FootnoteChain] = []
    seen: set[tuple[str, ...]] = set()
    for head in scenario.footnotes:
        if head.label is None or head.label == "":
            continue
        for frag_ids, edge_ids in _simple_paths(
            head, scenario.fn_out_edges, scenario.fragment_by_id, max_chain_fragments
        ):
            key = frag_ids
            if key in seen:
                continue
            seen.add(key)
            frags = [scenario.fragment_by_id[fid] for fid in frag_ids]
            note_id = head.note_id or f"physical:{head.id}"
            chain = FootnoteChain(
                chain_id="chain:" + ">".join(frag_ids),
                note_id=note_id,
                label=str(head.label),
                head_id=head.id,
                head_locator=head.locator(),
                fragment_ids=tuple(frag_ids),
                edge_ids=tuple(edge_ids),
                texts=tuple(f.text for f in frags),
            )
            chains.append(chain)
    chains.sort(key=lambda c: (c.head_locator.page, c.head_locator.column, str(c.label), c.chain_id))
    return chains


def chains_for_anchor(
    anchor: Anchor,
    scenario: Scenario,
    chains: list[FootnoteChain] | None = None,
) -> list[FootnoteChain]:
    """返回锚点在当前命名空间与注号下可归属的脚注链。

    严格命名空间规则（默认）：链首必须与锚点所在正文块同页同栏，
    且印刷注号相同——这正是“同页不同栏注号重新编号”的处理。
    """
    block = scenario.block_by_id.get(anchor.block_id)
    if block is None:
        return []
    if chains is None:
        chains = enumerate_chains(scenario)
    result: list[FootnoteChain] = []
    for chain in chains:
        if chain.label != anchor.label:
            continue
        if scenario.options.require_same_column_namespace:
            hl = chain.head_locator
            if (hl.page, hl.column) != (block.page, block.column):
                continue
        result.append(chain)
    return result
