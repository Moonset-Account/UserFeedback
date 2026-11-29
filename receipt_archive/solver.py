"""Pairing engine for the offline receipt archive.

The archive question is a **bipartite matching**:

* left vertices are receipts, and every receipt must claim exactly one
  page;
* right vertices are physical pages, keyed by ``(book, ref)`` because
  every book restarted its numbering from one.  A page may be claimed at
  most once ("同一联只能认领一次");
* an edge ``receipt -> page`` exists when the tear pattern matches, the
  page is not voided, the page lies in the receipt's book scope, the
  confirmed instant (if any) falls in both the receipt window and the
  page's usage windows, and the receipt window meets the page usage
  windows at all.

Confirmed receipts act as pre-assignments.  Matching theory then answers
the brief exactly:

* the pages a receipt may take (edge is in *some* perfect matching);
* the relations true in *every* legal pairing (edge is in *all* perfect
  matchings);
* when pairing is impossible, a minimal set of receipts that no longer
  has enough distinct available pages (a minimal Hall-deficient set).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Mapping

from .errors import ArchiveError
from .model import Archive, Page, PageKey, Receipt, format_key
from .patterns import candidate_positions
from .timewindow import Window

MAX_PAIRINGS_DEFAULT = 1000
MAX_SEARCH_NODES_DEFAULT = 2_000_000


class SearchLimit(ArchiveError):
    """Raised when pairing enumeration exceeds its node budget."""


def windows_overlap(a: Window, b: Window) -> bool:
    """True when two half-open UTC intervals share at least one instant."""

    return a.start_utc < b.end_utc and b.start_utc < a.end_utc


@dataclass(frozen=True)
class Candidate:
    """One page a receipt may claim, with the pattern positions used."""

    page: PageKey
    index: int
    marks: tuple[str, ...]
    positions: tuple[int, ...]

    def as_dict(self) -> dict:
        return {
            "book": self.page[0],
            "ref": self.page[1],
            "page": format_key(self.page),
            "index": self.index,
            "marks": list(self.marks),
            "positions": list(self.positions),
        }


@dataclass(frozen=True)
class Conflict:
    """A set of receipts that cannot all be satisfied.

    ``receipts`` is a minimal Hall-deficient set: its candidate pages are
    fewer than its members, so at least one member must go without a
    page.  ``available_pages`` is the union of those candidate pages.
    """

    receipts: tuple[str, ...]
    available_pages: tuple[PageKey, ...]
    deficiency: int
    reason: str

    def as_dict(self) -> dict:
        return {
            "receipts": list(self.receipts),
            "available_pages": [format_key(k) for k in self.available_pages],
            "deficiency": self.deficiency,
            "reason": self.reason,
        }


@dataclass
class CheckReport:
    feasible: bool
    pattern_mode: str
    candidates: dict[str, tuple[Candidate, ...]]
    feasible_pages: dict[str, tuple[PageKey, ...]]
    forced: dict[str, PageKey]
    conflicts: tuple[Conflict, ...]
    pairings: tuple[dict[str, PageKey], ...] | None = None
    pairings_truncated: bool = False
    warnings: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def possible_pages(self, receipt: str) -> tuple[str, ...]:
        """Flat ``BOOK:REF`` labels of pages the receipt may take."""

        return tuple(format_key(k) for k in self.feasible_pages.get(receipt, ()))

    def forced_relations(self) -> dict[str, str]:
        """``receipt -> page`` claims that hold in every legal pairing."""

        return {rid: format_key(k) for rid, k in self.forced.items()}

    def failed_receipts(self) -> tuple[str, ...]:
        """Receipts that are short of pages when pairing is impossible."""

        if self.feasible:
            return ()
        return tuple(sorted({r for c in self.conflicts for r in c.receipts}))

    def as_dict(self) -> dict:
        return {
            "feasible": self.feasible,
            "pattern_mode": self.pattern_mode,
            "candidates": {
                r: [c.as_dict() for c in cs] for r, cs in sorted(self.candidates.items())
            },
            "feasible_pages": {
                r: [format_key(k) for k in ps] for r, ps in sorted(self.feasible_pages.items())
            },
            "forced": self.forced_relations(),
            "conflicts": [c.as_dict() for c in self.conflicts],
            "pairings": None
            if self.pairings is None
            else [{rid: format_key(k) for rid, k in sorted(p.items())} for p in self.pairings],
            "pairings_truncated": self.pairings_truncated,
            "warnings": list(self.warnings),
            "notes": list(self.notes),
        }


class _Problem:
    """Candidate graph plus matching and search primitives."""

    def __init__(self, archive: Archive, mode: str) -> None:
        self.archive = archive
        self.mode = mode
        self.receipts: list[str] = sorted(archive.receipts)
        self.edges: dict[str, list[PageKey]] = {r: [] for r in self.receipts}
        self.candidates: dict[str, list[Candidate]] = {r: [] for r in self.receipts}
        self.preassign: dict[str, PageKey] = {}
        self.contradictions: dict[str, str] = {}
        self.warnings: list[str] = []
        self._pages: dict[PageKey, Page] = {
            page.key: page for page in archive.all_pages()
        }
        # Hand-over instants: the outgoing book stops serving at the swap,
        # the next book in the manifest's book order starts serving at it.
        # Books are declared in the order they were used, and only
        # transitions that carry a swap time impose the sequence.
        self._swap_out_of: dict[str, datetime] = {}
        self._swap_into: dict[str, datetime] = {}
        book_order = list(archive.books)
        for transition in archive.transitions:
            if transition.at is None:
                continue
            self._swap_out_of[transition.book] = transition.at
            position = book_order.index(transition.book)
            if position + 1 < len(book_order):
                self._swap_into[book_order[position + 1]] = transition.at
        self._build()

    # -- candidate graph -------------------------------------------------
    def _scope(self, receipt: Receipt) -> Iterable[Page]:
        if receipt.book is not None:
            yield from self.archive.books[receipt.book].pages
            return
        for book_id in sorted(self.archive.books):
            yield from self.archive.books[book_id].pages

    def _violations(
        self, receipt: Receipt, page: Page, pattern_positions: tuple[int, ...]
    ) -> list[str]:
        problems: list[str] = []
        if receipt.book is not None and page.book != receipt.book:
            problems.append(f"page {page.label} is outside receipt book {receipt.book}")
        if page.voided:
            problems.append(f"page {page.label} is voided (must not take stock)")

        # Book hand-over order: books become usable one after another.  When
        # a swap time is known, a page is usable only while its book was in
        # service, and the receipt window must share an instant with that
        # period (the same overlap rule as page availability).
        swap_in = self._swap_into.get(page.book)
        if swap_in is not None and receipt.window.end_utc <= swap_in:
            problems.append(
                f"page {page.label} only entered use at the hand-over "
                f"{swap_in.isoformat()}, after the receipt window closed"
            )
        swap_out = self._swap_out_of.get(page.book)
        if swap_out is not None and receipt.window.start_utc >= swap_out:
            problems.append(
                f"page {page.label}'s book was handed over at "
                f"{swap_out.isoformat()}, before the receipt window opened"
            )

        confirmed = receipt.confirmed
        at = confirmed.at if confirmed else None
        if at is not None:
            if not receipt.window.contains(at):
                problems.append(
                    f"confirmed instant {at.isoformat()} is outside the receipt window"
                )
            if page.available and not any(w.contains(at) for w in page.available):
                problems.append(
                    f"confirmed instant {at.isoformat()} is outside page "
                    f"{page.label} availability"
                )
        elif page.available and not any(
            windows_overlap(receipt.window, w) for w in page.available
        ):
            problems.append(
                f"receipt window and page {page.label} availability never meet"
            )
        return problems

    def _build(self) -> None:
        for rid in self.receipts:
            receipt = self.archive.receipts[rid]
            confirmed = receipt.confirmed
            fixed = confirmed.page if confirmed else None

            if fixed is not None:
                page = self._pages.get(fixed)
                if page is None:
                    self.contradictions[rid] = (
                        f"confirmed page {format_key(fixed)} does not exist"
                    )
                    continue
                positions = tuple(
                    candidate_positions(receipt.pattern, page.marks, mode=self.mode)
                )
                hard = self._violations(receipt, page, positions)
                if not positions:
                    # A written confirmation outweighs a fuzzy tear pattern;
                    # keep the page but make the mismatch visible.
                    self.warnings.append(
                        f"{rid}: pattern {list(receipt.pattern)} does not occur on "
                        f"confirmed page {page.label}"
                    )
                hard = [v for v in hard if "does not occur" not in v]
                if hard:
                    # The written confirmation points at a page that the
                    # book/voiding/time rules rule out; the claim fails.
                    self.contradictions[rid] = "; ".join(hard)
                    continue
                self.preassign[rid] = fixed
                self.edges[rid] = [fixed]
                self.candidates[rid] = [
                    Candidate(page=page.key, index=page.index, marks=page.marks, positions=positions)
                ]
                continue

            rejected: list[str] = []
            for page in self._scope(receipt):
                positions = tuple(
                    candidate_positions(receipt.pattern, page.marks, mode=self.mode)
                )
                if not positions:
                    continue
                violations = self._violations(receipt, page, positions)
                if violations:
                    rejected.extend(violations)
                    continue
                self.edges[rid].append(page.key)
                self.candidates[rid].append(
                    Candidate(page=page.key, index=page.index, marks=page.marks, positions=positions)
                )
            if not self.edges[rid] and rejected:
                # The tear pattern matched, but every such page is unusable.
                # Keep the concrete reason for the conflict report.
                self.contradictions[rid] = "; ".join(sorted(set(rejected)))

    # -- matching --------------------------------------------------------
    def _kuhn(
        self,
        left: list[str],
        adj: Mapping[str, list[PageKey]],
        preassign: Mapping[str, PageKey],
    ) -> tuple[dict[str, PageKey], str | None, PageKey | None]:
        """Maximum matching honouring ``preassign`` (Kuhn's algorithm).

        Returns ``(owner, unmatched, duplicate)``.  ``duplicate`` is a page
        claimed by two confirmations, which no pairing can repair.
        """

        page_owner: dict[PageKey, str] = {}
        owner: dict[str, PageKey] = {}
        for rid, key in preassign.items():
            if key in page_owner:
                return {}, None, key
            if rid not in adj or key not in adj[rid]:
                # A confirmation that its own candidate graph rejects.
                return {}, None, key
            page_owner[key] = rid
            owner[rid] = key

        frozen = set(preassign)

        def assign(rid: str, seen: set[PageKey]) -> bool:
            for key in adj[rid]:
                if key in seen:
                    continue
                seen.add(key)
                holder = page_owner.get(key)
                if holder is None:
                    page_owner[key] = rid
                    owner[rid] = key
                    return True
                if holder in frozen:
                    # A confirmed claim is fixed; never displace it.
                    continue
                if assign(holder, seen):
                    page_owner[key] = rid
                    owner[rid] = key
                    return True
            return False

        for rid in left:
            if rid in owner:
                continue
            assign(rid, set())
        unmatched = next((r for r in left if r not in owner), None)
        return owner, unmatched, None

    def feasible(self, preassign: Mapping[str, PageKey] | None = None) -> tuple[bool, str | None]:
        pre = self.preassign if preassign is None else preassign
        _, unmatched, dup = self._kuhn(self.receipts, self.edges, pre)
        if dup is not None:
            return False, f"page {format_key(dup)} is demanded more than once"
        if unmatched is None:
            return True, None
        reason = self.contradictions.get(unmatched)
        return False, reason or f"receipt {unmatched} cannot be matched"

    def perfect_with(self, rid: str, key: PageKey) -> bool:
        """Is there a perfect pairing in which ``rid`` takes exactly ``key``?"""

        if key not in self.edges.get(rid, ()):  # not even a candidate
            return False
        pinned = self.preassign.get(rid)
        if pinned is not None and pinned != key:
            return False
        pre = dict(self.preassign)
        pre[rid] = key
        ok, _ = self.feasible(pre)
        return ok

    # -- deficiency ------------------------------------------------------
    def _neighbours(self, group: Iterable[str]) -> set[PageKey]:
        pages: set[PageKey] = set()
        for rid in group:
            pages.update(self.edges.get(rid, ()))
        return pages

    def deficient_set(self) -> tuple[str, ...] | None:
        """A minimal set of receipts that no longer has enough pages."""

        owner, unmatched, dup = self._kuhn(self.receipts, self.edges, self.preassign)
        if dup is not None:
            holders = sorted(r for r, k in self.preassign.items() if k == dup)
            return tuple(holders) if holders else None
        if unmatched is None:
            return None

        page_owner = {k: r for r, k in owner.items()}
        reach_left: set[str] = {r for r in self.receipts if r not in owner}
        reach_right: set[PageKey] = set()
        queue = list(reach_left)
        while queue:
            rid = queue.pop()
            for key in self.edges.get(rid, ()):
                if key in reach_right:
                    continue
                reach_right.add(key)
                holder = page_owner.get(key)
                if holder is not None and holder not in reach_left:
                    reach_left.add(holder)
                    queue.append(holder)

        group = set(reach_left) or {unmatched}
        # Hall's condition already fails here; shrink to a minimal subset so
        # the report names the smallest conflicting core.
        shrunk = True
        while shrunk:
            shrunk = False
            for rid in sorted(group):
                trial = group - {rid}
                if trial and len(self._neighbours(trial)) < len(trial):
                    group = trial
                    shrunk = True
                    break
        return tuple(sorted(group))

    def conflict_reason(self, group: Iterable[str]) -> str:
        group = list(group)
        notes = [self.contradictions[r] for r in group if r in self.contradictions]
        if notes:
            return "; ".join(sorted(set(notes)))
        single = [r for r in group if not self.edges.get(r)]
        if single:
            # Every page failed for these receipts; the contradictions above
            # already say why when a confirmation was involved.
            return (
                f"receipt {', '.join(single)} has no available page: "
                "every page fails the pattern, voiding, book or time checks"
            )
        pinned: dict[PageKey, list[str]] = {}
        for rid in group:
            key = self.preassign.get(rid)
            if key is not None:
                pinned.setdefault(key, []).append(rid)
        shared = {k: v for k, v in pinned.items() if len(v) > 1}
        if shared:
            parts = [
                f"page {format_key(k)} is demanded more than once by {sorted(v)}"
                for k, v in sorted(shared.items())
            ]
            return "; ".join(parts)
        pages = len(self._neighbours(group))
        return (
            f"{len(group)} receipt(s) share only {pages} distinct available page(s)"
        )

    # -- enumeration -----------------------------------------------------
    def enumerate_pairings(
        self, limit: int = MAX_PAIRINGS_DEFAULT, node_limit: int = MAX_SEARCH_NODES_DEFAULT
    ) -> tuple[list[dict[str, PageKey]], bool]:
        """All perfect pairings, up to ``limit``; returns (pairings, truncated)."""

        results: list[dict[str, PageKey]] = []
        nodes = 0

        def options(rid: str, used: set[PageKey]) -> list[PageKey]:
            pinned = self.preassign.get(rid)
            if pinned is not None:
                return [pinned] if pinned not in used else []
            return [k for k in self.edges[rid] if k not in used]

        def search(assigned: dict[str, PageKey], used: set[PageKey]) -> None:
            nonlocal nodes
            if len(results) >= limit:
                return
            nodes += 1
            if nodes > node_limit:
                raise SearchLimit("pairing search exceeded its node budget")
            free = [r for r in self.receipts if r not in assigned]
            if not free:
                results.append(dict(assigned))
                return
            # Fail-first: branch on the receipt with the fewest options.
            free.sort(key=lambda r: (len(options(r, used)), r))
            rid = free[0]
            for key in options(rid, used):
                assigned[rid] = key
                used.add(key)
                search(assigned, used)
                used.discard(key)
                del assigned[rid]
                if len(results) >= limit:
                    return

        truncated = False
        try:
            search({}, set())
        except SearchLimit:
            truncated = True
        if len(results) >= limit:
            truncated = True
        return results, truncated


def _conflict_for(problem: _Problem) -> Conflict:
    group = problem.deficient_set() or tuple(problem.receipts)
    pages = tuple(sorted(problem._neighbours(group)))
    return Conflict(
        receipts=tuple(group),
        available_pages=pages,
        deficiency=len(group) - len(pages),
        reason=problem.conflict_reason(group),
    )


def analyse(
    archive: Archive,
    *,
    include_pairings: bool = False,
    max_pairings: int = MAX_PAIRINGS_DEFAULT,
) -> CheckReport:
    """Run the full check and build a :class:`CheckReport`."""

    if max_pairings <= 0:
        raise ArchiveError("max_pairings must be positive")
    problem = _Problem(archive, archive.pattern_mode)
    feasible, _ = problem.feasible()

    candidates = {rid: tuple(cs) for rid, cs in problem.candidates.items()}

    if feasible:
        feasible_pages: dict[str, tuple[PageKey, ...]] = {}
        forced: dict[str, PageKey] = {}
        for rid in problem.receipts:
            usable = tuple(
                key for key in problem.edges[rid] if problem.perfect_with(rid, key)
            )
            feasible_pages[rid] = usable
            if len(usable) == 1:
                forced[rid] = usable[0]
        conflicts: tuple[Conflict, ...] = ()
    else:
        feasible_pages = {rid: () for rid in problem.receipts}
        forced = {}
        conflicts = (_conflict_for(problem),)

    pairings: tuple[dict[str, PageKey], ...] | None = None
    truncated = False
    if include_pairings and feasible:
        found, truncated = problem.enumerate_pairings(limit=max_pairings)
        pairings = tuple(found)

    notes = [
        "pattern mode: "
        + (
            "overlap (pattern is a contiguous run anywhere on the page)"
            if problem.mode == "overlap"
            else "strict (whole page must equal the pattern)"
        ),
        "each receipt claims exactly one page; a page is claimed at most once",
    ]
    return CheckReport(
        feasible=feasible,
        pattern_mode=problem.mode,
        candidates=candidates,
        feasible_pages=feasible_pages,
        forced=forced,
        conflicts=conflicts,
        pairings=pairings,
        pairings_truncated=truncated,
        warnings=tuple(problem.warnings),
        notes=tuple(notes),
    )


def pairings_for_claim(
    archive: Archive, receipt: str, page: str | PageKey, *, max_pairings: int = MAX_PAIRINGS_DEFAULT
) -> tuple[list[dict[str, PageKey]], bool]:
    """Every legal pairing (up to the cap) in which ``receipt`` takes ``page``."""

    from .model import parse_page_key

    key = (page[0], page[1]) if isinstance(page, tuple) else parse_page_key(
        page, default_book=archive.receipts[receipt].book
    )
    problem = _Problem(archive, archive.pattern_mode)
    if not problem.perfect_with(receipt, key):
        return [], False
    found, truncated = problem.enumerate_pairings(limit=max_pairings)
    return [p for p in found if p.get(receipt) == key], truncated
