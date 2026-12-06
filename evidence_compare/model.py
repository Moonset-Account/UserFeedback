"""领域模型与输入解析。

题面中的概念在这里落成稳定的数据结构：

- :class:`Block` —— 各栏有序文本块（逐页定位记录中的一个物理框）。
- :class:`Edge` —— 可能的跨页/跨栏续接边（``kind="body"`` 正文流，
  ``kind="footnote"`` 脚注续接）。
- :class:`Anchor` —— 注号锚点，附着在某个正文块上，``label`` 是该栏
  当时印刷的注号（同一页不同栏会重新编号，因此 label 的命名空间是
  ``(page, column)``）。
- :class:`FootnoteFragment` —— 脚注片段；一条脚注可由多个片段经
  footnote 续接边串成。
- :class:`Declaration` —— 签认的一项声明，``text`` 是必须逐字还原的
  原文，``references`` 是原文中该项声明实际引用的规范注释 id。
- :class:`Locator` —— 可点击复核的页号/栏号/框号定位。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote
from typing import Any, Iterable

REVIEW_SCHEME = "notary-evidence"
BODY_EDGE = "body"
FOOTNOTE_EDGE = "footnote"
EDGE_KINDS = (BODY_EDGE, FOOTNOTE_EDGE)


class ScenarioError(ValueError):
    """输入结构不合法（id 重复、引用悬空、字段缺失等）。"""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


@dataclass(frozen=True)
class Locator:
    """一个可复核的物理落点：页号 + 栏号 + 框号 + 稳定块 id。"""

    page: int
    box: str
    block_id: str
    column: int = 1

    @property
    def box_label(self) -> str:
        return str(self.box)

    @property
    def review_url(self) -> str:
        """带页号、栏号、框号的复核链接（自定义协议，供存证复核端接管）。"""
        return (
            f"{REVIEW_SCHEME}://review?page={int(self.page)}"
            f"&column={int(self.column)}"
            f"&box={quote(str(self.box), safe='')}"
            f"&block={quote(self.block_id, safe='')}"
        )

    def markdown_link(self, label: str | None = None) -> str:
        """渲染成 Markdown 可点击链接，链接文字默认含页号与框号。"""
        if label is None:
            label = f"第{self.page}页·第{self.column}栏·框{self.box}"
        return f"[{label}]({self.review_url})"

    def to_dict(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "column": self.column,
            "box": str(self.box),
            "block_id": self.block_id,
            "review_url": self.review_url,
            "markdown_link": self.markdown_link(),
        }


@dataclass(frozen=True)
class Block:
    id: str
    page: int
    column: int
    box: str
    text: str
    order: int = 0

    def locator(self) -> Locator:
        return Locator(page=self.page, column=self.column, box=self.box, block_id=self.id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "page": self.page,
            "column": self.column,
            "box": str(self.box),
            "text": self.text,
            "order": self.order,
        }


@dataclass(frozen=True)
class Edge:
    id: str
    source: str
    target: str
    kind: str = BODY_EDGE

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "source": self.source, "target": self.target, "kind": self.kind}


@dataclass(frozen=True)
class Anchor:
    id: str
    block_id: str
    label: str
    marker: str | None = None
    offset: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "block_id": self.block_id,
            "label": self.label,
            "marker": self.marker,
            "offset": self.offset,
        }


@dataclass(frozen=True)
class FootnoteFragment:
    id: str
    page: int
    column: int
    box: str
    text: str = ""
    label: str | None = None
    note_id: str | None = None

    def locator(self) -> Locator:
        return Locator(page=self.page, column=self.column, box=self.box, block_id=self.id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "note_id": self.note_id,
            "page": self.page,
            "column": self.column,
            "box": str(self.box),
            "label": self.label,
            "text": self.text,
        }


@dataclass(frozen=True)
class Declaration:
    id: str
    text: str
    references: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "text": self.text, "references": list(self.references)}


@dataclass(frozen=True)
class ComparisonOptions:
    max_solutions: int = 20000
    max_span_blocks: int = 16
    require_same_column_namespace: bool = True

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ComparisonOptions":
        data = data or {}
        return cls(
            max_solutions=int(data.get("max_solutions", 20000)),
            max_span_blocks=int(data.get("max_span_blocks", 16)),
            require_same_column_namespace=bool(
                data.get("require_same_column_namespace", True)
            ),
        )


class Scenario:
    """一次比对的完整输入，构造时完成结构校验并建立索引。"""

    def __init__(
        self,
        title: str = "",
        blocks: Iterable[Block] = (),
        columns: dict[tuple[int, int], list[str]] | None = None,
        edges: Iterable[Edge] = (),
        anchors: Iterable[Anchor] = (),
        footnotes: Iterable[FootnoteFragment] = (),
        declarations: Iterable[Declaration] = (),
        options: ComparisonOptions | None = None,
    ) -> None:
        self.title = title
        self.blocks: list[Block] = list(blocks)
        self.edges: list[Edge] = list(edges)
        self.anchors: list[Anchor] = list(anchors)
        self.footnotes: list[FootnoteFragment] = list(footnotes)
        self.declarations: list[Declaration] = list(declarations)
        self.options = options or ComparisonOptions()
        self._columns: dict[tuple[int, int], list[str]] = {}
        self._index()
        problems = self._structural_problems(columns)
        if problems:
            raise ScenarioError(problems)

    # ------------------------------------------------------------------ index
    def _index(self) -> None:
        self.block_by_id: dict[str, Block] = {}
        for b in self.blocks:
            if b.id in self.block_by_id:
                raise ScenarioError([f"正文块 id 重复: {b.id!r}"])
            self.block_by_id[b.id] = b

        self.fragment_by_id: dict[str, FootnoteFragment] = {}
        for f in self.footnotes:
            if f.id in self.fragment_by_id:
                raise ScenarioError([f"脚注片段 id 重复: {f.id!r}"])
            self.fragment_by_id[f.id] = f

        self.edge_by_id: dict[str, Edge] = {}
        for e in self.edges:
            if e.id in self.edge_by_id:
                raise ScenarioError([f"续接边 id 重复: {e.id!r}"])
            self.edge_by_id[e.id] = e

        self.anchor_by_id: dict[str, Anchor] = {}
        for a in self.anchors:
            if a.id in self.anchor_by_id:
                raise ScenarioError([f"注号锚点 id 重复: {a.id!r}"])
            self.anchor_by_id[a.id] = a

        self.decl_by_id: dict[str, Declaration] = {}
        for d in self.declarations:
            if d.id in self.decl_by_id:
                raise ScenarioError([f"声明 id 重复: {d.id!r}"])
            self.decl_by_id[d.id] = d

        # 栏内顺序：显式 columns 优先；否则按 (page, column) 分组并按
        # order（缺省为输入顺序）排序。
        grouped: dict[tuple[int, int], list[Block]] = {}
        for b in self.blocks:
            grouped.setdefault((b.page, b.column), []).append(b)
        self.column_blocks: dict[tuple[int, int], list[Block]] = {}
        for key, bs in grouped.items():
            bs.sort(key=lambda x: (x.order,))
            self.column_blocks[key] = bs

        self._rebuild_column_links()

        self.body_out_edges: dict[str, list[Edge]] = {}
        self.body_in_edges: dict[str, list[Edge]] = {}
        self.fn_out_edges: dict[str, list[Edge]] = {}
        self.fn_in_edges: dict[str, list[Edge]] = {}
        for e in self.edges:
            if e.kind == BODY_EDGE:
                self.body_out_edges.setdefault(e.source, []).append(e)
                self.body_in_edges.setdefault(e.target, []).append(e)
            elif e.kind == FOOTNOTE_EDGE:
                self.fn_out_edges.setdefault(e.source, []).append(e)
                self.fn_in_edges.setdefault(e.target, []).append(e)

        self.anchors_by_block: dict[str, list[Anchor]] = {}
        for a in self.anchors:
            self.anchors_by_block.setdefault(a.block_id, []).append(a)

    def _rebuild_column_links(self) -> None:
        """按当前 column_blocks 重建栏内紧邻关系（避免显式排序后残留旧链）。"""
        self.next_in_column: dict[str, Block | None] = {}
        self.prev_in_column: dict[str, Block | None] = {}
        for bs in self.column_blocks.values():
            for i, b in enumerate(bs):
                self.next_in_column[b.id] = bs[i + 1] if i + 1 < len(bs) else None
                self.prev_in_column[b.id] = bs[i - 1] if i > 0 else None

    def set_column_order(self, columns: dict[tuple[int, int], list[str]]) -> None:
        """用显式栏序覆盖推导顺序（from_dict 使用）。"""
        self._columns = dict(columns)
        for key, ids in columns.items():
            seen: set[str] = set()
            ordered: list[Block] = []
            for bid in ids:
                if bid not in self.block_by_id:
                    raise ScenarioError([f"栏 {key} 引用了不存在的正文块: {bid!r}"])
                if bid in seen:
                    raise ScenarioError([f"栏 {key} 中块 {bid!r} 重复出现"])
                seen.add(bid)
                ordered.append(self.block_by_id[bid])
            self.column_blocks[key] = ordered
        self._rebuild_column_links()

    # ------------------------------------------------------------ validation
    def _structural_problems(
        self, explicit_columns: dict[tuple[int, int], list[str]] | None
    ) -> list[str]:
        problems: list[str] = []
        if not self.declarations:
            problems.append("至少需要一项声明 declarations")
        for e in self.edges:
            pool = self.block_by_id if e.kind == BODY_EDGE else self.fragment_by_id
            other = self.fragment_by_id if e.kind == BODY_EDGE else self.block_by_id
            if e.kind not in EDGE_KINDS:
                problems.append(f"边 {e.id} 的 kind 非法: {e.kind!r}（应为 body/footnote）")
                continue
            if e.source not in pool:
                problems.append(f"边 {e.id} 起点 {e.source!r} 不是{e.kind}实体")
            if e.target not in pool:
                problems.append(f"边 {e.id} 终点 {e.target!r} 不是{e.kind}实体")
            if e.kind == BODY_EDGE and (e.source in self.fragment_by_id or e.target in self.fragment_by_id):
                problems.append(f"正文边 {e.id} 不能连接脚注片段")
            if e.kind == FOOTNOTE_EDGE and (e.source in self.block_by_id or e.target in self.block_by_id):
                problems.append(f"脚注边 {e.id} 不能连接正文块")
            if e.source == e.target:
                problems.append(f"边 {e.id} 是自环: {e.source}")
        for a in self.anchors:
            b = self.block_by_id.get(a.block_id)
            if b is None:
                problems.append(f"锚点 {a.id} 附着的正文块不存在: {a.block_id!r}")
                continue
            if a.marker is not None and a.marker not in b.text:
                problems.append(
                    f"锚点 {a.id} 的记号 {a.marker!r} 未在块 {b.id} 文本中出现"
                )
            if a.offset is not None and not (0 <= a.offset <= len(b.text)):
                problems.append(f"锚点 {a.id} 的 offset={a.offset} 超出块 {b.id} 文本长度")
        if explicit_columns:
            for key, ids in explicit_columns.items():
                for bid in ids:
                    if bid not in self.block_by_id:
                        problems.append(f"栏 {key} 引用不存在的正文块: {bid!r}")
        return problems

    # ------------------------------------------------------------ dict / json
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Scenario":
        if not isinstance(data, dict):
            raise ScenarioError(["输入必须是 JSON 对象"])
        blocks: list[Block] = []
        for i, raw in enumerate(data.get("blocks", []) or []):
            blocks.append(
                Block(
                    id=str(raw["id"]),
                    page=int(raw["page"]),
                    column=int(raw.get("column", 1)),
                    box=str(raw["box"]),
                    text=str(raw.get("text", "")),
                    order=int(raw.get("order", i)),
                )
            )

        columns_spec = data.get("columns") or []
        explicit: dict[tuple[int, int], list[str]] = {}
        if isinstance(columns_spec, list):
            for col in columns_spec:
                key = (int(col["page"]), int(col.get("column", 1)))
                ids = [str(x) for x in col.get("block_ids", [])]
                # 允许 columns 直接内联块。
                inline = col.get("blocks")
                if inline:
                    for i, raw in enumerate(inline):
                        bid = str(raw["id"])
                        if bid in {b.id for b in blocks}:
                            continue
                        blocks.append(
                            Block(
                                id=bid,
                                page=key[0],
                                column=key[1],
                                box=str(raw["box"]),
                                text=str(raw.get("text", "")),
                                order=int(raw.get("order", i)),
                            )
                        )
                # 同一 (页,栏) 可能给出多条列描述，合并其 block_ids。
                explicit.setdefault(key, []).extend(ids)
        elif isinstance(columns_spec, dict):
            for key_raw, ids in columns_spec.items():
                p, c = key_raw.split(":")
                explicit[(int(p), int(c))] = [str(x) for x in ids]

        edges = [
            Edge(
                id=str(raw["id"]),
                source=str(raw["source"]),
                target=str(raw["target"]),
                kind=str(raw.get("kind", BODY_EDGE)),
            )
            for raw in data.get("edges", []) or []
        ]
        anchors = [
            Anchor(
                id=str(raw["id"]),
                block_id=str(raw["block_id"]),
                label=str(raw["label"]),
                marker=raw.get("marker"),
                offset=raw.get("offset"),
            )
            for raw in data.get("anchors", []) or []
        ]
        footnotes = [
            FootnoteFragment(
                id=str(raw["id"]),
                note_id=(str(raw["note_id"]) if raw.get("note_id") is not None else None),
                page=int(raw["page"]),
                column=int(raw.get("column", 1)),
                box=str(raw["box"]),
                text=str(raw.get("text", "")),
                label=(str(raw["label"]) if raw.get("label") is not None else None),
            )
            for raw in data.get("footnotes", []) or []
        ]
        declarations = [
            Declaration(
                id=str(raw["id"]),
                text=str(raw["text"]),
                references=tuple(str(x) for x in raw.get("references", []) or []),
            )
            for raw in data.get("declarations", []) or []
        ]
        options = ComparisonOptions.from_dict(data.get("options"))
        scenario = cls(
            title=str(data.get("title", "")),
            blocks=blocks,
            edges=edges,
            anchors=anchors,
            footnotes=footnotes,
            declarations=declarations,
            options=options,
        )
        if explicit:
            scenario.set_column_order(explicit)
        return scenario

    @classmethod
    def from_json_file(cls, path: str | Path) -> "Scenario":
        with Path(path).open("r", encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))

    def to_dict(self) -> dict[str, Any]:
        columns: list[dict[str, Any]] = []
        for (page, column), bs in sorted(self.column_blocks.items()):
            columns.append(
                {"page": page, "column": column, "block_ids": [b.id for b in bs]}
            )
        return {
            "title": self.title,
            "blocks": [b.to_dict() for b in self.blocks],
            "columns": columns,
            "edges": [e.to_dict() for e in self.edges],
            "anchors": [a.to_dict() for a in self.anchors],
            "footnotes": [f.to_dict() for f in self.footnotes],
            "declarations": [d.to_dict() for d in self.declarations],
            "options": {
                "max_solutions": self.options.max_solutions,
                "max_span_blocks": self.options.max_span_blocks,
                "require_same_column_namespace": self.options.require_same_column_namespace,
            },
        }
