"""Draft generation, alignment and selection.

Legal-alignment rule
--------------------

For a group, a public draft must be a subsequence of the group's original
ordered term string. A legal alignment (the mapping from draft terms back to
original positions) must additionally:

* keep every protected anchor position, and
* only remove positions listed as deletable (mandatory, non-deletable
  positions are always kept).

Equivalently, every legal alignment retains all positions in
``group.mandatory_positions`` and chooses any subset of
``group.optional_positions`` around them.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from .errors import InvalidInputError
from .model import DraftResult, Group

# A scorer maps a draft (tuple of terms) to its total retained weight.
Scorer = Callable[[tuple[str, ...]], float]


def word_weight_scorer(weights: Mapping[str, float]) -> Scorer:
    """Build a scorer summing per-term weights.

    Each occurrence contributes the term's weight, so repeated terms count
    repeatedly. Terms absent from ``weights`` contribute 1.0.
    """
    table = dict(weights)

    def scorer(draft: tuple[str, ...]) -> float:
        return sum(table.get(term, 1.0) for term in draft)

    return scorer


def all_alignments(group: Group, draft: Sequence[str]) -> list[tuple[int, ...]]:
    """Return every legal alignment of ``draft`` inside ``group``.

    A legal alignment is a strictly increasing tuple of original positions
    whose terms equal ``draft`` in order, containing every mandatory
    position (non-deletable positions and protected anchors).

    Returns an empty list when the group cannot produce the draft legally.
    The group's different alignments are distinct entries here, even though
    they contribute only a single vote during selection.
    """
    words = group.words
    mandatory = group.mandatory_positions
    results: list[tuple[int, ...]] = []
    path: list[int] = []
    n = len(words)
    target = len(draft)

    def backtrack(term_index: int, start: int) -> None:
        if term_index == target:
            # Trailing positions must all be optional, otherwise a mandatory
            # position would be missing from the alignment.
            if all(pos not in mandatory for pos in range(start, n)):
                results.append(tuple(path))
            return

        term = draft[term_index]
        for pos in range(start, n):
            if words[pos] != term:
                continue
            # Every mandatory position skipped before this match would be
            # deleted, which no legal alignment may do.
            if any(skip in mandatory for skip in range(start, pos)):
                continue
            path.append(pos)
            backtrack(term_index + 1, pos + 1)
            path.pop()

    backtrack(0, 0)
    return results


def supports(group: Group, draft: Sequence[str]) -> bool:
    """Return whether the group has at least one legal alignment for the draft.

    Multiple alignments from the same group still count as a single vote.
    """
    words = group.words
    mandatory = group.mandatory_positions
    n = len(words)
    target = len(draft)

    def backtrack(term_index: int, start: int) -> bool:
        if term_index == target:
            return all(pos not in mandatory for pos in range(start, n))
        term = draft[term_index]
        for pos in range(start, n):
            if words[pos] != term:
                continue
            if any(skip in mandatory for skip in range(start, pos)):
                continue
            if backtrack(term_index + 1, pos + 1):
                return True
        return False

    return backtrack(0, 0)


def legal_drafts(group: Group) -> dict[tuple[str, ...], tuple[int, ...]]:
    """Enumerate every distinct legal draft the group can produce.

    The value stored for each draft is its lexicographically smallest
    alignment (the canonical positions). Repeated terms may let one draft
    have several alignments; the draft itself appears only once, matching
    the "one group, one vote" rule.
    """
    words = group.words
    mandatory = group.mandatory_positions
    options = sorted(group.optional_positions)
    drafts: dict[tuple[str, ...], tuple[int, ...]] = {}
    retained: list[int] = []

    def build(option_index: int) -> None:
        if option_index == len(options):
            positions = tuple(sorted(mandatory | set(retained)))
            draft = tuple(words[p] for p in positions)
            previous = drafts.get(draft)
            if previous is None or positions < previous:
                drafts[draft] = positions
            return

        # Exclude this optional position ...
        build(option_index + 1)
        # ... or retain it.
        retained.append(options[option_index])
        build(option_index + 1)
        retained.pop()

    build(0)
    return drafts


def generate(
    groups: Sequence[Group],
    min_groups: int,
    scorer: Scorer | None = None,
    *,
    max_candidates: int = 1_000_000,
) -> DraftResult | None:
    """Select the highest-total-weight public draft.

    Args:
        groups: Hearing panels with their term strings, deletable positions
            and protected anchor positions.
        min_groups: Minimum number of panels whose legal alignments can
            produce the draft for it to be eligible.
        scorer: Function mapping a draft to its total retained weight.
            Defaults to one unit of weight per term occurrence. Use
            :func:`word_weight_scorer` for a global term-weight table.
        max_candidates: Safety limit on the number of distinct drafts
            accumulated across all groups.

    Returns:
        The winning :class:`DraftResult`, or ``None`` when no draft reaches
        ``min_groups`` supporters.

    Selection order on eligible drafts:
        1. highest total weight,
        2. then the longer draft,
        3. then the lexicographically smaller term sequence.
    """
    if not groups:
        raise InvalidInputError("at least one group is required")
    if not isinstance(min_groups, int) or isinstance(min_groups, bool):
        raise InvalidInputError("min_groups must be an integer")
    if min_groups <= 0:
        raise InvalidInputError("min_groups must be positive")

    names = [group.name for group in groups]
    if len(set(names)) != len(names):
        raise InvalidInputError("group names must be unique")
    if min_groups > len(groups):
        raise InvalidInputError(
            f"min_groups={min_groups} exceeds the number of groups ({len(groups)})"
        )

    score_draft = scorer or (lambda draft: float(len(draft)))

    # draft -> supporting group name -> canonical alignment positions.
    candidate_support: dict[
        tuple[str, ...], dict[str, tuple[int, ...]]
    ] = {}
    for group in groups:
        for draft, positions in legal_drafts(group).items():
            support = candidate_support.setdefault(draft, {})
            # legal_drafts already collapses the group's multiple alignments
            # into one entry, so this is exactly one vote per group.
            support[group.name] = positions
        if len(candidate_support) > max_candidates:
            raise InvalidInputError(
                f"candidate draft limit {max_candidates} exceeded; narrow the "
                "deletable-position sets or raise max_candidates"
            )

    best_draft: tuple[str, ...] | None = None
    best_key: tuple[float, int, tuple[str, ...]] | None = None
    best_support: dict[str, tuple[int, ...]] = {}

    for draft, support in candidate_support.items():
        if len(support) < min_groups:
            continue
        score = score_draft(draft)
        # Negating score/length turns "highest score, then longest" into the
        # standard smallest-key comparison; the draft itself supplies the
        # lexicographically-smaller tie-break.
        key = (-score, -len(draft), draft)
        if best_key is None or key < best_key:
            best_key = key
            best_draft = draft
            best_support = support

    if best_draft is None:
        return None

    assert best_key is not None
    selected = sorted(best_support)
    return DraftResult(
        draft=best_draft,
        score=-best_key[0],
        supporting_groups=tuple(selected),
        positions={name: best_support[name] for name in selected},
    )
