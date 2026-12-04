"""候选原稿与复印件之间的同源判定求解器。

模型约定（详见 README）：

1. 每册（booklet）有一条**共用机器序列**：逐代给出该代允许的机器设置集合。
   册内的每一个可能世界会选定**一条具体序列**（每代选一台机器），册内所有
   页面都必须实际实现这一条序列，不能各页各选一条。
2. 每页给出若干**候选复印路径**：逐代给出具体机器，必须与共用序列逐代兼容
   （代数一致、每代机器在该代允许集合内）。
3. 页面观测给出可见刻度的整数坐标，部分编号可辨认。候选原稿给出刻度精确
   坐标（通常带编号）。
4. 对某条路径与原稿，把原稿刻度逐代缩放、逐代 half-up 舍入、逐代整数平移，
   得到模型点；再用一个未知整数平移 (dx, dy) 对齐观测。要求观测页上每个
   可见刻度都单射地命中某个模型刻度，且带编号的观测刻度必须命中同编号模型
   刻度。
5. 可能世界 = 选定册级机器序列 S（S 必须是该册允许序列与各页实际可复现
   序列的交集）+ 逐页各自选择原稿、路径与裁边平移。给定 S 后，各页的原稿
   选择互不耦合。

由此：

* 某页的**可能原件集合** = 在所有可能世界中该页匹配到的候选原稿之并；
* 页对**必然同源** = 在每个可能世界下两页都来自同一原稿；
* 页对**必然不同源** = 在每个可能世界下两页都不来自同一原稿；
* **待定页对** = 两种来源关系都有可能世界成立；对每个这样的页对，分别保留
  一条同源凭据与一条不同源凭据（完整机器序列、路径、原稿、平移与刻度对应），
  供复核员核对。
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations, product
from typing import Iterable, Mapping, Sequence

from .matching import find_translations
from .model import (
    Booklet,
    CandidateOriginal,
    CandidatePath,
    Machine,
    MachineSequence,
    Page,
)
from .transform import transform_ticks

__all__ = [
    "PageOption",
    "PageVerdict",
    "PairEvidence",
    "PairVerdict",
    "BookletVerdict",
    "SolveResult",
    "solve",
]

#: 一条具体机器序列的身份：各代 Machine 组成的元组。
SequenceKey = tuple[Machine, ...]


@dataclass(frozen=True)
class PageOption:
    """一页在某个具体假设下的解释：机器序列、路径、原稿、裁边平移、刻度对应。"""

    page_id: str
    booklet_id: str
    machine_names: tuple[str, ...]
    machine_signature: tuple[str, ...]
    path_id: str
    original_id: str
    dx: int
    dy: int
    matches: tuple[dict, ...]

    def key(self) -> tuple:
        return (
            self.machine_signature,
            self.path_id,
            self.original_id,
            self.dx,
            self.dy,
        )

    def to_dict(self) -> dict:
        return {
            "page_id": self.page_id,
            "booklet_id": self.booklet_id,
            "machine_names": list(self.machine_names),
            "machine_signature": list(self.machine_signature),
            "path_id": self.path_id,
            "original_id": self.original_id,
            "dx": self.dx,
            "dy": self.dy,
            "matches": [dict(m) for m in self.matches],
        }


@dataclass(frozen=True)
class PageVerdict:
    """一页的判定结果。"""

    page_id: str
    booklet_id: str
    possible_originals: tuple[str, ...]
    options: tuple[PageOption, ...]
    #: 每个可行机器序列下该页的可能原稿集合。
    #: 形如 (序列签名, 显示用机器名, 原稿列表)；以签名作为序列身份。
    by_sequence: tuple[
        tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]], ...
    ] = ()
    rejected_paths: tuple[tuple[str, str], ...] = ()
    note: str = ""

    @property
    def determined(self) -> bool:
        """是否唯一确定原稿。"""

        return len(self.possible_originals) == 1

    def sequence_originals(self) -> dict[tuple[str, ...], frozenset[str]]:
        return {
            signature: frozenset(originals)
            for signature, _names, originals in self.by_sequence
        }

    def to_dict(self) -> dict:
        return {
            "page_id": self.page_id,
            "booklet_id": self.booklet_id,
            "possible_originals": list(self.possible_originals),
            "determined": self.determined,
            "options": [o.to_dict() for o in self.options],
            "by_sequence": [
                {
                    "machine_signature": list(signature),
                    "machine_names": list(names),
                    "originals": list(orig),
                }
                for signature, names, orig in self.by_sequence
            ],
            "rejected_paths": [
                {"path_id": path_id, "reason": reason}
                for path_id, reason in self.rejected_paths
            ],
            "note": self.note,
        }


@dataclass(frozen=True)
class PairEvidence:
    """某页对在一种来源关系下的复核凭据。"""

    relation: str  # "same" | "different"
    page_a_option: PageOption
    page_b_option: PageOption

    def to_dict(self) -> dict:
        return {
            "relation": self.relation,
            "page_a_option": self.page_a_option.to_dict(),
            "page_b_option": self.page_b_option.to_dict(),
        }


@dataclass(frozen=True)
class PairVerdict:
    """一个页对的同源判定。"""

    page_a: str
    page_b: str
    status: str  # "always_same" | "never_same" | "undetermined" | "no_hypothesis"
    evidence: tuple[PairEvidence, ...] = ()

    @property
    def necessary_same(self) -> bool:
        return self.status == "always_same"

    def to_dict(self) -> dict:
        return {
            "page_a": self.page_a,
            "page_b": self.page_b,
            "status": self.status,
            "necessary_same": self.necessary_same,
            "evidence": [e.to_dict() for e in self.evidence],
        }


@dataclass(frozen=True)
class BookletVerdict:
    """一册的整体判定。"""

    booklet_id: str
    satisfied: bool
    feasible_machine_sequences: tuple[tuple[str, ...], ...]
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "booklet_id": self.booklet_id,
            "satisfied": self.satisfied,
            "feasible_machine_sequences": [
                list(seq) for seq in self.feasible_machine_sequences
            ],
            "reason": self.reason,
        }


@dataclass(frozen=True)
class SolveResult:
    """求解结果。"""

    pages: Mapping[str, PageVerdict]
    pairs: tuple[PairVerdict, ...]
    booklets: Mapping[str, BookletVerdict]

    @property
    def possible_originals(self) -> dict[str, tuple[str, ...]]:
        return {pid: v.possible_originals for pid, v in self.pages.items()}

    @property
    def necessary_same_pairs(self) -> tuple[tuple[str, str], ...]:
        return tuple(
            (p.page_a, p.page_b) for p in self.pairs if p.status == "always_same"
        )

    @property
    def never_same_pairs(self) -> tuple[tuple[str, str], ...]:
        return tuple(
            (p.page_a, p.page_b) for p in self.pairs if p.status == "never_same"
        )

    @property
    def undetermined_pairs(self) -> tuple[tuple[str, str], ...]:
        return tuple(
            (p.page_a, p.page_b) for p in self.pairs if p.status == "undetermined"
        )

    def pair(self, page_a: str, page_b: str) -> PairVerdict:
        for verdict in self.pairs:
            if {verdict.page_a, verdict.page_b} == {page_a, page_b}:
                return verdict
        raise KeyError(f"没有相对页对 ({page_a}, {page_b})")

    def to_dict(self) -> dict:
        return {
            "pages": {pid: v.to_dict() for pid, v in self.pages.items()},
            "booklets": {bid: v.to_dict() for bid, v in self.booklets.items()},
            "pairs": [p.to_dict() for p in self.pairs],
            "necessary_same_pairs": [list(p) for p in self.necessary_same_pairs],
            "never_same_pairs": [list(p) for p in self.never_same_pairs],
            "undetermined_pairs": [list(p) for p in self.undetermined_pairs],
        }


def _allowed_sequences(sequence: MachineSequence) -> tuple[SequenceKey, ...]:
    """枚举共用机器序列允许的全部具体序列（每代一台机器）。"""

    combos = product(*sequence.steps)
    return tuple(tuple(combo) for combo in combos)


def _path_compatible(path: CandidatePath, booklet: Booklet) -> str | None:
    """返回不兼容原因；兼容时返回 None。"""

    steps = booklet.machine_sequence.steps
    if len(path.machines) != len(steps):
        return (
            f"路径代数 {len(path.machines)} 与共用机器序列代数 {len(steps)} 不一致"
        )
    for index, (machine, allowed) in enumerate(zip(path.machines, steps)):
        if machine not in allowed:
            names = ", ".join(sorted({m.name for m in allowed}))
            return (
                f"第 {index + 1} 代机器 {machine.name}"
                f"(scale={machine.scale_x},{machine.scale_y}) "
                f"不在共用序列允许集合 [{names}] 中"
            )
    return None


def _sequence_names(seq: SequenceKey) -> tuple[str, ...]:
    return tuple(machine.name for machine in seq)


def _sequence_signature(seq: SequenceKey) -> tuple[str, ...]:
    """机器序列的可比较身份：名称 + 两个有理倍率。"""

    return tuple(
        f"{machine.name}|{machine.scale_x}|{machine.scale_y}" for machine in seq
    )


def _page_options_for_path(
    page: Page,
    path: CandidatePath,
    originals: Sequence[CandidateOriginal],
    original_order: Sequence[str],
) -> tuple[PageOption, ...]:
    """对一条路径枚举全部成功匹配的原稿 / 平移解释。"""

    by_id = {o.original_id: o for o in originals}
    options: list[PageOption] = []
    for original_id in original_order:
        original = by_id[original_id]
        model = transform_ticks(path, original.ticks)
        for translation in find_translations(page.ticks, model):
            options.append(
                PageOption(
                    page_id=page.page_id,
                    booklet_id=page.booklet_id,
                    machine_names=_sequence_names(tuple(path.machines)),
                    machine_signature=_sequence_signature(tuple(path.machines)),
                    path_id=path.path_id,
                    original_id=original_id,
                    dx=translation.dx,
                    dy=translation.dy,
                    matches=tuple(m.to_dict() for m in translation.matches),
                )
            )
    return tuple(options)


def _pair_status(page_a: PageVerdict, page_b: PageVerdict) -> PairVerdict:
    """依据两页的机器序列与原稿集合判定页对关系。

    同册页对必须在同一具体机器序列下比较（该序列是册级共用约束）；
    跨册页对的两个册各自独立选序列，只需比较可能的原稿集合。
    """

    if not page_a.options or not page_b.options:
        return PairVerdict(page_a.page_id, page_b.page_id, "no_hypothesis")

    if page_a.booklet_id == page_b.booklet_id:
        return _same_booklet_pair(page_a, page_b)
    return _cross_booklet_pair(page_a, page_b)


def _same_booklet_pair(page_a: PageVerdict, page_b: PageVerdict) -> PairVerdict:
    seq_a = page_a.sequence_originals()
    seq_b = page_b.sequence_originals()
    common_sequences = sorted(set(seq_a) & set(seq_b))

    same_possible = False
    different_possible = False
    for names in common_sequences:
        oa = seq_a[names]
        ob = seq_b[names]
        if oa & ob:
            same_possible = True
        if any(x != y for x in oa for y in ob):
            different_possible = True

    pair_ids = (page_a.page_id, page_b.page_id)
    if same_possible and not different_possible:
        return PairVerdict(
            *pair_ids,
            "always_same",
            _same_evidence(page_a, page_b, common_sequences, seq_a, seq_b),
        )
    if different_possible and not same_possible:
        return PairVerdict(*pair_ids, "never_same")
    if not same_possible and not different_possible:
        return PairVerdict(*pair_ids, "no_hypothesis")

    return PairVerdict(
        *pair_ids,
        "undetermined",
        _same_evidence(page_a, page_b, common_sequences, seq_a, seq_b)
        + _different_evidence(page_a, page_b, common_sequences, seq_a, seq_b),
    )


def _cross_booklet_pair(page_a: PageVerdict, page_b: PageVerdict) -> PairVerdict:
    oa = set(page_a.possible_originals)
    ob = set(page_b.possible_originals)
    pair_ids = (page_a.page_id, page_b.page_id)

    same_original = sorted(oa & ob)
    different = any(x != y for x in oa for y in ob)

    same_evidence: tuple[PairEvidence, ...] = ()
    if same_original:
        original_id = same_original[0]
        opt_a = next(o for o in page_a.options if o.original_id == original_id)
        opt_b = next(o for o in page_b.options if o.original_id == original_id)
        same_evidence = (PairEvidence("same", opt_a, opt_b),)

    if same_evidence and not different:
        return PairVerdict(*pair_ids, "always_same", same_evidence)
    if different and not same_evidence:
        return PairVerdict(*pair_ids, "never_same")
    if not same_evidence and not different:
        return PairVerdict(*pair_ids, "no_hypothesis")

    diff_evidence: tuple[PairEvidence, ...] = ()
    for opt_a in page_a.options:
        for opt_b in page_b.options:
            if opt_a.original_id != opt_b.original_id:
                diff_evidence = (PairEvidence("different", opt_a, opt_b),)
                break
        if diff_evidence:
            break
    return PairVerdict(
        *pair_ids, "undetermined", same_evidence + diff_evidence
    )


def _option_for(
    page: PageVerdict, signature: tuple[str, ...], original_id: str
) -> PageOption | None:
    for option in page.options:
        if (
            option.machine_signature == signature
            and option.original_id == original_id
        ):
            return option
    return None


def _same_evidence(page_a, page_b, common_sequences, seq_a, seq_b) -> tuple[PairEvidence, ...]:
    for signature in common_sequences:
        shared = sorted(seq_a[signature] & seq_b[signature])
        if shared:
            original_id = shared[0]
            opt_a = _option_for(page_a, signature, original_id)
            opt_b = _option_for(page_b, signature, original_id)
            if opt_a is not None and opt_b is not None:
                return (PairEvidence("same", opt_a, opt_b),)
    return ()


def _different_evidence(page_a, page_b, common_sequences, seq_a, seq_b) -> tuple[PairEvidence, ...]:
    for signature in common_sequences:
        for oa_id in sorted(seq_a[signature]):
            for ob_id in sorted(seq_b[signature]):
                if oa_id == ob_id:
                    continue
                opt_a = _option_for(page_a, signature, oa_id)
                opt_b = _option_for(page_b, signature, ob_id)
                if opt_a is not None and opt_b is not None:
                    return (PairEvidence("different", opt_a, opt_b),)
    return ()


def _validate_inputs(originals, booklets, pages) -> None:
    for label, items, id_attr, cls in (
        ("原稿", originals, "original_id", CandidateOriginal),
        ("册", booklets, "booklet_id", Booklet),
        ("页", pages, "page_id", Page),
    ):
        ids = [getattr(item, id_attr) for item in items]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{label} id 重复")
        for item in items:
            if not isinstance(item, cls):
                raise TypeError(f"{label}集合包含非法类型: {type(item).__name__}")
    if not originals:
        raise ValueError("至少需要一个候选原稿")
    if not booklets:
        raise ValueError("至少需要一册")
    if not pages:
        raise ValueError("至少需要一页")


def solve(
    originals: Iterable[CandidateOriginal],
    booklets: Iterable[Booklet],
    pages: Iterable[Page],
) -> SolveResult:
    """求解候选原件集合与页对同源关系。

    参数均为可迭代对象；重复的原稿 / 册 / 页 id 会被拒绝。
    """

    originals = tuple(originals)
    booklets = tuple(booklets)
    pages = tuple(pages)
    _validate_inputs(originals, booklets, pages)

    booklet_by_id = {b.booklet_id: b for b in booklets}
    pages_by_booklet: dict[str, list[Page]] = {b.booklet_id: [] for b in booklets}
    for page in pages:
        if page.booklet_id not in booklet_by_id:
            raise ValueError(
                f"页面 {page.page_id} 引用了不存在的册 {page.booklet_id}"
            )
        pages_by_booklet[page.booklet_id].append(page)

    original_by_id = {o.original_id: o for o in originals}
    original_order = sorted(original_by_id)

    page_verdicts: dict[str, PageVerdict] = {}
    booklet_verdicts: dict[str, BookletVerdict] = {}

    for booklet in booklets:
        booklet_pages = pages_by_booklet[booklet.booklet_id]
        allowed = _allowed_sequences(booklet.machine_sequence)

        # 每页：兼容路径（代数/机器在允许集合内）与不兼容原因。
        compatible: dict[str, list[CandidatePath]] = {}
        rejected_by_page: dict[str, list[tuple[str, str]]] = {}
        for page in booklet_pages:
            kept, rejected = [], []
            for path in page.candidate_paths:
                reason = _path_compatible(path, booklet)
                if reason is None:
                    kept.append(path)
                else:
                    rejected.append((path.path_id, reason))
            compatible[page.page_id] = kept
            rejected_by_page[page.page_id] = rejected

        # 每条允许序列下逐页求成功解释。
        page_options: dict[str, list[PageOption]] = {
            page.page_id: [] for page in booklet_pages
        }
        for page in booklet_pages:
            for path in compatible[page.page_id]:
                seq = tuple(path.machines)
                options = _page_options_for_path(
                    page, path, originals, original_order
                )
                page_options[page.page_id].extend(options)
            page_options[page.page_id].sort(key=lambda o: o.key())

        # 可行序列 = 允许序列中，册内每页都至少有成功解释的序列。
        # 注意：机器序列的身份是签名（名称 + 倍率），不能只按名称比较，
        # 否则同代同名但设置不同的机器会被错误地视为同一条序列。
        feasible: list[SequenceKey] = []
        for seq in allowed:
            signature = _sequence_signature(seq)
            if all(
                any(
                    opt.machine_signature == signature
                    for opt in page_options[p.page_id]
                )
                for p in booklet_pages
            ):
                feasible.append(seq)

        feasible_sequences = tuple(
            (_sequence_signature(seq), _sequence_names(seq)) for seq in feasible
        )
        booklet_verdicts[booklet.booklet_id] = BookletVerdict(
            booklet.booklet_id,
            bool(feasible),
            tuple(names for _sig, names in feasible_sequences),
            "" if feasible else _booklet_reason(booklet_pages, page_options),
        )

        for page in booklet_pages:
            feasible_signatures = {
                signature for signature, _names in feasible_sequences
            }
            # 只保留来自“可满足册级序列”的解释；其余作为被拒路径记录。
            options = tuple(
                opt
                for opt in page_options[page.page_id]
                if opt.machine_signature in feasible_signatures
            )
            by_sequence = []
            for signature, names in feasible_sequences:
                originals_for_seq = sorted(
                    {
                        opt.original_id
                        for opt in options
                        if opt.machine_signature == signature
                    }
                )
                by_sequence.append(
                    (signature, names, tuple(originals_for_seq))
                )
            # 可能原件集合只统计来自“可满足册级序列”的解释：
            # 没有任何可行共用序列时，该页不可能给出任何原件结论。
            possible = tuple(sorted({opt.original_id for opt in options}, key=str))
            rejected = list(rejected_by_page[page.page_id])
            for path in compatible[page.page_id]:
                sig = _sequence_signature(tuple(path.machines))
                if sig not in feasible_signatures:
                    rejected.append(
                        (
                            path.path_id,
                            "该路径的机器序列未被册内所有页面共同实现",
                        )
                    )
            if not options:
                note = "没有任何候选原稿能对齐全部可见刻度"
            elif not by_sequence:
                note = "没有可满足的册级机器序列"
            elif not possible:
                note = "所有可满足机器序列下都没有匹配原稿"
            else:
                note = ""
            page_verdicts[page.page_id] = PageVerdict(
                page.page_id,
                page.booklet_id,
                possible,
                options,
                tuple(by_sequence),
                tuple(sorted(rejected, key=lambda item: item[0])),
                note=note,
            )

    page_ids = sorted(page_verdicts)
    pairs: list[PairVerdict] = []
    for page_a, page_b in combinations(page_ids, 2):
        pairs.append(
            _pair_status(page_verdicts[page_a], page_verdicts[page_b])
        )

    return SolveResult(
        pages={pid: page_verdicts[pid] for pid in page_ids},
        pairs=tuple(pairs),
        booklets={bid: booklet_verdicts[bid] for bid in sorted(booklet_verdicts)},
    )


def _booklet_reason(
    pages: Sequence[Page], page_options: Mapping[str, Sequence[PageOption]]
) -> str:
    """说明为何没有可行的共用机器序列。"""

    if not pages:
        return "册内没有页面"
    failed = [
        page.page_id for page in pages if not page_options[page.page_id]
    ]
    if failed:
        return (
            "页面 " + ", ".join(failed) + " 没有任何能对齐全部可见刻度的解释"
        )
    return "各页成功解释所需的机器序列互不相交，无法共用同一条序列"
