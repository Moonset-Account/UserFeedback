#!/usr/bin/env python3
"""Offline rotatable retrieval-codebook generator.

Problem model (the formalization of the archive task in the workspace brief):

* There are ``n`` original words.  Word ``w`` has a per-document-category
  occurrence vector ``a_w = (a_{w,0}, ..., a_{w,C-1})`` of non-negative
  integers.
* There are ``N`` available retrieval codeword ids (the pool).  At most ``N``
  codewords may be issued.
* Every issued codeword belongs to exactly one original word.  A codeword
  ``c`` carries a visible category frequency vector ``v_c``.  The vectors of
  the codewords owned by a word partition that word's counts:

      sum_{c owned by w} v_c = a_w   (componentwise).

* A reader query for word ``w`` expands at most ``M`` codewords; the reverse
  query table lists exactly the codewords whose vectors partition ``a_w``,
  so summing the encoded vectors of the expansion restores every category
  total of the original word exactly.
* Privacy / vector-sharing rule: every distinct vector value that is used by
  at least one issued codeword must be carried by codewords belonging to at
  least ``K`` distinct original words.  (K is the "specified number" in the
  brief.)
* Objective: minimize the total frequency (L1 norm over categories) of the
  most frequent codeword, i.e. ``min max_c sum_j v_{c,j}``.

The solver is an exact exhaustive constraint search aimed at the *small
instances* named in the brief:

1. A lower bound ``LB = max_w ceil(||a_w||_1 / M)``.
2. For each candidate bottleneck cap ``B`` from ``LB`` up to
   ``max_w ||a_w||_1`` it enumerates every legal fragment decomposition of
   every word into at most ``M`` pieces whose L1 norm is at most ``B``.
3. A memoized backtracking search picks one decomposition per word while
   enforcing the total codeword budget ``N`` and the per-vector ``K``-word
   support rule (with sound coverage-pruning).
4. The first feasible cap is the global optimum because feasibility is
   monotone in ``B`` and every legal assignment is considered.

Only the Python standard library is used.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

__all__ = [
    "CodebookError",
    "VerificationReport",
    "CodebookResult",
    "enumerate_decompositions",
    "generate_codebook",
    "verify_codebook",
    "main",
]


class CodebookError(ValueError):
    """Raised when the generator receives invalid input."""


@dataclass
class VerificationReport:
    """Outcome of checking a :class:`CodebookResult` against every rule."""

    ok: bool
    errors: list[str] = field(default_factory=list)
    checks: dict[str, bool] = field(default_factory=dict)
    bottleneck: int | None = None
    used_codewords: int = 0


@dataclass
class CodebookResult:
    """The generated codebook and everything needed to audit it."""

    #: ``"optimal"`` (proven minimum bottleneck), ``"infeasible"`` or
    #: ``"limit"`` (search node budget exhausted without a conclusion).
    status: str
    word_vectors: dict[str, tuple[int, ...]]
    codeword_count_limit: int
    max_expansion: int
    min_words_per_vector: int
    #: codeword id -> visible per-category frequency vector
    codeword_vectors: dict[int, tuple[int, ...]] = field(default_factory=dict)
    #: original word -> codeword ids used for one reader query expansion
    reverse_query_table: dict[str, list[int]] = field(default_factory=dict)
    #: codeword id -> owning original word (codewords belong to one word)
    codeword_owner: dict[int, str] = field(default_factory=dict)
    #: distinct vector value -> tuple of distinct words that own it
    vector_support: dict[tuple[int, ...], tuple[str, ...]] = field(
        default_factory=dict
    )
    #: Proven optimal value of max_c ||v_c||_1 for ``status == "optimal"``.
    bottleneck: int | None = None
    used_codewords: int = 0
    search_nodes: int = 0
    message: str = ""

    def decode(self, word: str) -> tuple[int, ...]:
        """Sum the encoded vectors of ``word``'s expansion codewords."""
        if word not in self.word_vectors:
            raise CodebookError(f"unknown original word: {word!r}")
        width = len(next(iter(self.word_vectors.values()))) if self.word_vectors else 0
        total = [0] * width
        for cid in self.reverse_query_table.get(word, []):
            vector = self.codeword_vectors[cid]
            for j, value in enumerate(vector):
                total[j] += value
        return tuple(total)

    def verify(self) -> VerificationReport:
        """Check reconstruction, partitioning, budgets and sharing rules."""
        return verify_codebook(self)

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable projection of the result."""
        return {
            "status": self.status,
            "message": self.message,
            "codeword_count_limit": self.codeword_count_limit,
            "max_expansion": self.max_expansion,
            "min_words_per_vector": self.min_words_per_vector,
            "bottleneck": self.bottleneck,
            "used_codewords": self.used_codewords,
            "search_nodes": self.search_nodes,
            "word_vectors": {w: list(v) for w, v in self.word_vectors.items()},
            "encoded_category_counts": {
                str(cid): list(v) for cid, v in sorted(self.codeword_vectors.items())
            },
            "reverse_query_table": {
                w: list(ids) for w, ids in self.reverse_query_table.items()
            },
            "codeword_owner": {
                str(cid): owner
                for cid, owner in sorted(self.codeword_owner.items())
            },
            "vector_support": [
                {"vector": list(vector), "words": list(words)}
                for vector, words in sorted(
                    self.vector_support.items(),
                    key=lambda item: (sum(item[0]), item[0]),
                )
            ],
        }


# --------------------------------------------------------------------------- #
# Input normalization
# --------------------------------------------------------------------------- #


def _as_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CodebookError(f"{name} must be a positive integer, got {value!r}")
    if value < 1:
        raise CodebookError(f"{name} must be >= 1, got {value}")
    return value


def normalize_word_vectors(
    word_vectors: Mapping[str, Sequence[int]] | Sequence[Sequence[int]],
) -> tuple[list[str], list[tuple[int, ...]], int]:
    """Accept ``{word: [counts...]}`` or ``[[counts...], ...]``."""
    if isinstance(word_vectors, Mapping):
        items: list[tuple[Any, Any]] = list(word_vectors.items())
    elif isinstance(word_vectors, Sequence) and not isinstance(
        word_vectors, (str, bytes, bytearray)
    ):
        items = [(f"word-{i}", row) for i, row in enumerate(word_vectors)]
    else:
        raise CodebookError(
            "word_vectors must be a mapping word -> category counts or a "
            "sequence of category-count vectors"
        )

    names: list[str] = []
    rows: list[tuple[int, ...]] = []
    width: int | None = None
    for name, vector in items:
        if not isinstance(name, str) or not name:
            raise CodebookError("original word names must be non-empty strings")
        if isinstance(vector, (str, bytes, bytearray)) or not isinstance(
            vector, Sequence
        ):
            raise CodebookError(
                f"count vector for word {name!r} must be a sequence of integers"
            )
        row: list[int] = []
        for value in vector:
            if isinstance(value, bool) or not isinstance(value, int):
                raise CodebookError(
                    f"counts for word {name!r} must be integers, got {value!r}"
                )
            if value < 0:
                raise CodebookError(
                    f"counts for word {name!r} must be non-negative, got {value}"
                )
            row.append(value)
        if not row:
            raise CodebookError(f"count vector for word {name!r} must not be empty")
        if width is None:
            width = len(row)
        elif len(row) != width:
            raise CodebookError(
                "all word count vectors must have the same number of categories "
                f"(word {name!r} has {len(row)}, expected {width})"
            )
        names.append(name)
        rows.append(tuple(row))
    return names, rows, width or 0


# --------------------------------------------------------------------------- #
# Fragment decomposition enumeration
# --------------------------------------------------------------------------- #


def enumerate_decompositions(
    target: Sequence[int],
    cap: int,
    max_pieces: int,
    budget: dict[str, int | None] | None = None,
) -> list[tuple[tuple[int, ...], ...]]:
    """Enumerate every multisets of positive integer vectors partitioning ``target``.

    Each fragment ``v`` satisfies ``0 < sum(v) <= cap`` and
    ``v_j <= target_j`` for every category ``j``; the partition has at most
    ``max_pieces`` fragments.  Results are canonical (each multiset once,
    fragments sorted by ``(L1 norm, vector)`` order).

    If ``budget`` is given, every recursive search step increments
    ``budget["nodes"]`` and raising :class:`_LimitReached` once
    ``budget["limit"]`` is exceeded (used by the generator's safety cap).
    """
    target_t = tuple(int(x) for x in target)
    width = len(target_t)
    if width == 0:
        return []
    if cap < 1 or max_pieces < 1:
        return []

    fragments: list[tuple[int, ...]] = []
    current = [0] * width

    def generate_fragments(category: int) -> None:
        if category == width:
            vector = tuple(current)
            total = sum(vector)
            if 0 < total <= cap:
                fragments.append(vector)
            return
        for value in range(target_t[category] + 1):
            current[category] = value
            generate_fragments(category + 1)
        current[category] = 0

    generate_fragments(0)
    fragments.sort(key=lambda v: (sum(v), v))

    results: list[tuple[tuple[int, ...], ...]] = []
    chosen: list[tuple[int, ...]] = []
    residual = list(target_t)

    def count_step() -> None:
        if budget is None:
            return
        budget["nodes"] = int(budget.get("nodes", 0)) + 1
        limit = budget.get("limit")
        if limit is not None and int(budget["nodes"]) > int(limit):
            raise _LimitReached()

    def search(start: int, slots: int) -> None:
        count_step()
        if all(value == 0 for value in residual):
            if chosen:
                results.append(tuple(chosen))
            return
        if slots == 0:
            return
        for index in range(start, len(fragments)):
            fragment = fragments[index]
            if any(fragment[j] > residual[j] for j in range(width)):
                continue
            for j in range(width):
                residual[j] -= fragment[j]
            chosen.append(fragment)
            # start=index keeps fragment indices non-decreasing -> multiset,
            # and allows repeated identical fragments.
            search(index, slots - 1)
            chosen.pop()
            for j in range(width):
                residual[j] += fragment[j]

    search(0, max_pieces)
    return results


class _LimitReached(Exception):
    """Internal signal: the shared search node budget was exhausted."""


#: Default cap on total enumeration + backtracking steps for a call without
#: an explicit ``node_limit``.  The brief asks for exact solving of *small*
#: instances; this valve prevents pathological enumeration on large inputs
#: from hanging and yields an honest ``status="limit"`` result.
_DEFAULT_SEARCH_STEP_LIMIT = 1_000_000


def _feasible_at_cap(
    active_vectors: list[tuple[int, ...]],
    cap: int,
    max_expansion: int,
    codeword_count: int,
    min_words: int,
    budget: dict[str, int | None],
) -> list[tuple[tuple[int, ...], ...]] | None | str:
    """Find one assignment at bottleneck cap ``cap``.

    Returns the per-active-word decomposition list on success, ``None`` when
    the cap is infeasible (exhaustively proven), or ``"limit"`` when the
    node budget was exhausted.
    """
    word_count = len(active_vectors)
    if word_count == 0:
        return []

    options_per_word: list[list[tuple[tuple[int, ...], ...]]] = []
    for vector in active_vectors:
        options = enumerate_decompositions(
            vector, cap, max_expansion, budget=budget
        )
        if not options:
            return None
        options_per_word.append(options)

    min_pieces = [min(len(option) for option in options) for options in options_per_word]
    # Most constrained words first (fewest decomposition options).
    order = sorted(
        range(word_count),
        key=lambda p: (len(options_per_word[p]), min_pieces[p], p),
    )
    suffix_min_pieces = [0] * (word_count + 1)
    for pos in range(word_count - 1, -1, -1):
        suffix_min_pieces[pos] = suffix_min_pieces[pos + 1] + min_pieces[order[pos]]

    # vector value -> bitmask of active word positions that have *some* option
    # containing that vector (used for sound coverage potential pruning).
    possible_support: dict[tuple[int, ...], int] = defaultdict(int)
    for position, options in enumerate(options_per_word):
        bit = 1 << position
        for option in options:
            for vector in set(option):
                possible_support[vector] |= bit

    failed_states: set[tuple[Any, ...]] = set()
    choices: list[int | None] = [None] * word_count

    def dfs(
        pos: int,
        pieces_used: int,
        masks: dict[tuple[int, ...], int],
        assigned_mask: int,
    ) -> bool:
        budget["nodes"] = int(budget["nodes"]) + 1
        limit = budget["limit"]
        if limit is not None and int(budget["nodes"]) > int(limit):
            raise _LimitReached()

        if pieces_used + suffix_min_pieces[pos] > codeword_count:
            return False

        # Sound prune: a vector already introduced whose current support is
        # below K can only gain support from unassigned words whose options
        # may contain it.
        for vector, mask in masks.items():
            current_support = mask.bit_count()
            if current_support < min_words:
                future_words = possible_support.get(vector, 0) & ~assigned_mask
                if current_support + future_words.bit_count() < min_words:
                    return False

        state_key = (
            pos,
            pieces_used,
            tuple(sorted((vector, mask) for vector, mask in masks.items())),
        )
        if state_key in failed_states:
            return False

        if pos == word_count:
            if all(mask.bit_count() >= min_words for mask in masks.values()):
                return True
            failed_states.add(state_key)
            return False

        word_position = order[pos]
        options = options_per_word[word_position]

        def option_rank(option_index: int) -> tuple[int, int, int, int]:
            option = options[option_index]
            distinct = set(option)
            urgent = 0
            overlapping = 0
            for vector in distinct:
                mask = masks.get(vector, 0)
                if mask:
                    overlapping += 1
                    if mask.bit_count() < min_words:
                        urgent += 1
            # Reuse vectors that still need support first, then any shared
            # vector, then fewer pieces, then stable index.
            return (-urgent, -overlapping, len(option), option_index)

        for option_index in sorted(range(len(options)), key=option_rank):
            option = options[option_index]
            piece_count = len(option)
            if pieces_used + piece_count > codeword_count:
                continue
            new_masks = dict(masks)
            for vector in set(option):
                new_masks[vector] = new_masks.get(vector, 0) | (1 << word_position)
            choices[pos] = option_index
            if dfs(
                pos + 1,
                pieces_used + piece_count,
                new_masks,
                assigned_mask | (1 << word_position),
            ):
                return True

        failed_states.add(state_key)
        return False

    try:
        found = dfs(0, 0, {}, 0)
    except _LimitReached:
        return "limit"

    if not found:
        return None

    decompositions: list[tuple[tuple[int, ...], ...] | None] = [None] * word_count
    for pos, word_position in enumerate(order):
        option_index = choices[pos]
        assert option_index is not None
        decompositions[word_position] = options_per_word[word_position][option_index]
    return decompositions  # type: ignore[return-value]


# --------------------------------------------------------------------------- #
# Public generator
# --------------------------------------------------------------------------- #


def _infeasible_result(
    names: list[str],
    rows: list[tuple[int, ...]],
    n_limit: int,
    m_limit: int,
    k: int,
    nodes: int,
    message: str,
) -> CodebookResult:
    return CodebookResult(
        status="infeasible",
        word_vectors={name: row for name, row in zip(names, rows)},
        codeword_count_limit=n_limit,
        max_expansion=m_limit,
        min_words_per_vector=k,
        search_nodes=nodes,
        message=message,
    )


def generate_codebook(
    word_vectors: Mapping[str, Sequence[int]] | Sequence[Sequence[int]],
    codeword_count: int,
    max_expansion: int,
    min_words_per_vector: int = 1,
    *,
    node_limit: int | None = None,
) -> CodebookResult:
    """Generate an optimal feasible rotatable codebook for small instances.

    Parameters
    ----------
    word_vectors:
        Mapping ``original word -> per-category occurrence counts`` (or a
        sequence of count vectors; generated names are ``word-0``, ...).
    codeword_count:
        ``N``, the size of the available codeword pool (upper bound on the
        number of issued codewords).
    max_expansion:
        ``M``, the maximum number of codewords a reader may expand for one
        query; every word receives at most ``M`` codeword fragments.
    min_words_per_vector:
        ``K``, the minimum number of distinct original words that must own a
        codeword carrying each used frequency vector.  Defaults to ``1``
        (sharing rule vacuous).
    node_limit:
        Optional cap on total search steps (fragment enumeration recursion
        plus backtracking nodes) across the cap scan.  If exhausted the
        returned status is ``"limit"`` instead of a proven answer.  When
        omitted a conservative internal guard (``_DEFAULT_SEARCH_STEP_LIMIT``)
        applies so that oversized inputs return ``"limit"`` rather than
        hanging; the exhaustive optimality guarantee applies to instances
        that finish within the budget (the intended small-instance scope).

    Returns
    -------
    CodebookResult
        ``status == "optimal"`` carries the proven minimum-bottleneck
        assignment; ``"infeasible"`` means no assignment satisfies the
        constraints; ``"limit"`` means the search budget was hit.
    """
    names, rows, _width = normalize_word_vectors(word_vectors)
    n_limit = _as_positive_int(codeword_count, "codeword_count")
    m_limit = _as_positive_int(max_expansion, "max_expansion")
    k = _as_positive_int(min_words_per_vector, "min_words_per_vector")
    if node_limit is not None:
        node_limit = _as_positive_int(node_limit, "node_limit")
    effective_step_limit = (
        node_limit if node_limit is not None else _DEFAULT_SEARCH_STEP_LIMIT
    )

    word_map = {name: row for name, row in zip(names, rows)}
    total_nodes = 0

    if not names:
        return CodebookResult(
            status="optimal",
            word_vectors=word_map,
            codeword_count_limit=n_limit,
            max_expansion=m_limit,
            min_words_per_vector=k,
            reverse_query_table={},
            bottleneck=0,
            message="no input words; empty codebook",
        )

    active_indices = [i for i, row in enumerate(rows) if sum(row) > 0]
    zero_indices = [i for i, row in enumerate(rows) if sum(row) == 0]

    if not active_indices:
        # No frequency vectors are used at all, so the sharing rule is
        # vacuously satisfied; zero-total words need no codeword fragments.
        return CodebookResult(
            status="optimal",
            word_vectors=word_map,
            codeword_count_limit=n_limit,
            max_expansion=m_limit,
            min_words_per_vector=k,
            reverse_query_table={name: [] for name in names},
            bottleneck=0,
            message="all input words have zero total counts; empty codebook",
        )

    if k > len(active_indices):
        return _infeasible_result(
            names,
            rows,
            n_limit,
            m_limit,
            k,
            total_nodes,
            f"min_words_per_vector={k} requires each used vector to be shared "
            f"by {k} distinct words, but only {len(active_indices)} words have "
            "positive total counts (zero-count words own no codewords).",
        )

    if len(active_indices) > n_limit:
        return _infeasible_result(
            names,
            rows,
            n_limit,
            m_limit,
            k,
            total_nodes,
            f"{len(active_indices)} positive-count words each need at least one "
            f"codeword, but codeword_count={n_limit} leaves too few codewords.",
        )

    active_vectors = [rows[i] for i in active_indices]
    max_total = max(sum(row) for row in active_vectors)
    lower_bound = max((sum(row) + m_limit - 1) // m_limit for row in active_vectors)

    budget: dict[str, int | None] = {"nodes": 0, "limit": effective_step_limit}
    try:
        for cap in range(lower_bound, max_total + 1):
            decompositions = _feasible_at_cap(
                active_vectors, cap, m_limit, n_limit, k, budget
            )
            if decompositions == "limit":
                return CodebookResult(
                    status="limit",
                    word_vectors=word_map,
                    codeword_count_limit=n_limit,
                    max_expansion=m_limit,
                    min_words_per_vector=k,
                    search_nodes=int(budget["nodes"]),
                    message=(
                        f"search step budget {effective_step_limit} exhausted at "
                        f"bottleneck cap {cap}; no optimality/infeasibility conclusion"
                    ),
                )
            if decompositions is not None:
                return _build_result(
                    names=names,
                    rows=rows,
                    active_indices=active_indices,
                    decompositions=decompositions,
                    n_limit=n_limit,
                    m_limit=m_limit,
                    k=k,
                    proven_bottleneck=cap,
                    nodes=int(budget["nodes"]),
                )
    except _LimitReached:
        return CodebookResult(
            status="limit",
            word_vectors=word_map,
            codeword_count_limit=n_limit,
            max_expansion=m_limit,
            min_words_per_vector=k,
            search_nodes=int(budget["nodes"]),
            message=f"search step budget {effective_step_limit} exhausted",
        )

    return _infeasible_result(
        names,
        rows,
        n_limit,
        m_limit,
        k,
        int(budget["nodes"]),
        "exhaustive search found no assignment satisfying the codeword pool "
        f"N={n_limit}, expansion limit M={m_limit} and vector-sharing K={k}; "
        "the instance is infeasible under the stated model.",
    )


def _build_result(
    names: list[str],
    rows: list[tuple[int, ...]],
    active_indices: list[int],
    decompositions: list[tuple[tuple[int, ...], ...]],
    n_limit: int,
    m_limit: int,
    k: int,
    proven_bottleneck: int,
    nodes: int,
) -> CodebookResult:
    codeword_vectors: dict[int, tuple[int, ...]] = {}
    reverse_query_table: dict[str, list[int]] = {name: [] for name in names}
    codeword_owner: dict[int, str] = {}

    codeword_id = 0
    for active_position, original_index in enumerate(active_indices):
        word = names[original_index]
        expansion_ids: list[int] = []
        for fragment in decompositions[active_position]:
            codeword_vectors[codeword_id] = tuple(fragment)
            codeword_owner[codeword_id] = word
            expansion_ids.append(codeword_id)
            codeword_id += 1
        reverse_query_table[word] = expansion_ids

    used = codeword_id
    support_sets: dict[tuple[int, ...], set[str]] = defaultdict(set)
    for cid, vector in codeword_vectors.items():
        support_sets[vector].add(codeword_owner[cid])
    vector_support = {
        vector: tuple(sorted(words)) for vector, words in support_sets.items()
    }

    actual_bottleneck = max(
        (sum(vector) for vector in codeword_vectors.values()), default=0
    )
    assert actual_bottleneck <= proven_bottleneck
    # The ascending exhaustive scan proves the optimum; the assignment's own
    # largest fragment norm equals the first feasible cap (otherwise an earlier
    # cap would have succeeded).  Keep the stored value and message consistent
    # even if the defensive branch below ever differs.
    reported_bottleneck = (
        proven_bottleneck if actual_bottleneck == proven_bottleneck else actual_bottleneck
    )
    return CodebookResult(
        status="optimal",
        word_vectors={name: row for name, row in zip(names, rows)},
        codeword_count_limit=n_limit,
        max_expansion=m_limit,
        min_words_per_vector=k,
        codeword_vectors=codeword_vectors,
        reverse_query_table=reverse_query_table,
        codeword_owner=codeword_owner,
        vector_support=vector_support,
        bottleneck=reported_bottleneck,
        used_codewords=used,
        search_nodes=nodes,
        message=(
            f"optimal bottleneck {reported_bottleneck}; issued {used}/"
            f"{n_limit} codewords"
        ),
    )


# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #


def verify_codebook(result: CodebookResult) -> VerificationReport:
    """Independently check every invariant required by the brief."""
    errors: list[str] = []
    checks: dict[str, bool] = {}
    word_vectors = result.word_vectors
    width = next((len(vector) for vector in word_vectors.values()), 0)

    checks["dimensions_consistent"] = (
        all(len(vector) == width for vector in word_vectors.values())
        and all(len(vector) == width for vector in result.codeword_vectors.values())
    )
    if not checks["dimensions_consistent"]:
        errors.append("all input and codeword vectors must share one category width")

    checks["counts_are_non_negative_integers"] = all(
        isinstance(value, int) and not isinstance(value, bool) and value >= 0
        for vector in result.codeword_vectors.values()
        for value in vector
    )
    if not checks["counts_are_non_negative_integers"]:
        errors.append("codeword category counts must be non-negative integers")

    ids = set(result.codeword_vectors)
    checks["ids_within_pool"] = all(
        isinstance(cid, int)
        and not isinstance(cid, bool)
        and 0 <= cid < result.codeword_count_limit
        for cid in ids
    )
    if not checks["ids_within_pool"]:
        errors.append(
            f"codeword ids must lie in [0, {result.codeword_count_limit})"
        )

    checks["within_codeword_pool"] = len(ids) <= result.codeword_count_limit
    if not checks["within_codeword_pool"]:
        errors.append(
            f"issued {len(ids)} codewords > pool size {result.codeword_count_limit}"
        )

    reconstruction_ok = True
    expansion_size_ok = True
    unique_expansion_ok = True
    listed_ids: list[int] = []
    for word, original in word_vectors.items():
        expansion = result.reverse_query_table.get(word)
        if expansion is None:
            reconstruction_ok = False
            errors.append(f"reverse query table has no entry for word {word!r}")
            continue
        if len(expansion) > result.max_expansion:
            expansion_size_ok = False
            errors.append(
                f"word {word!r} expands {len(expansion)} codewords > "
                f"max_expansion={result.max_expansion}"
            )
        if len(set(expansion)) != len(expansion):
            unique_expansion_ok = False
            errors.append(f"word {word!r} lists duplicate codeword ids")
        decoded = [0] * width
        for cid in expansion:
            if cid not in result.codeword_vectors:
                reconstruction_ok = False
                errors.append(
                    f"word {word!r} expansion references unknown codeword {cid}"
                )
                continue
            vector = result.codeword_vectors[cid]
            for j, value in enumerate(vector):
                decoded[j] += value
        if tuple(decoded) != original:
            reconstruction_ok = False
            errors.append(
                f"word {word!r}: expansion decodes to {tuple(decoded)} but the "
                f"original category counts are {original}"
            )
        listed_ids.extend(expansion)

    checks["reconstruction_exact_per_category"] = reconstruction_ok
    checks["expansion_within_max"] = expansion_size_ok
    checks["expansion_ids_unique_per_word"] = unique_expansion_ok

    checks["codewords_partitioned_exactly_once"] = (
        len(listed_ids) == len(ids) and sorted(listed_ids) == sorted(ids)
    )
    if not checks["codewords_partitioned_exactly_once"]:
        errors.append(
            "every issued codeword must appear in exactly one word's expansion "
            "list and expansion lists must cover all issued codewords"
        )

    ownership_ok = True
    for cid, owner in result.codeword_owner.items():
        if cid not in ids or owner not in word_vectors:
            ownership_ok = False
            errors.append(f"codeword {cid} has invalid owner {owner!r}")
            continue
        if cid not in result.reverse_query_table.get(owner, []):
            ownership_ok = False
            errors.append(
                f"codeword {cid} owner {owner!r} does not list it in the "
                "reverse query table"
            )
    for word, expansion in result.reverse_query_table.items():
        for cid in expansion:
            if result.codeword_owner.get(cid) != word:
                ownership_ok = False
                errors.append(
                    f"expansion of {word!r} contains codeword {cid} owned by "
                    f"{result.codeword_owner.get(cid)!r}"
                )
    checks["ownership_consistent"] = ownership_ok

    support_sets: dict[tuple[int, ...], set[str]] = defaultdict(set)
    for cid, vector in result.codeword_vectors.items():
        owner = result.codeword_owner.get(cid)
        if owner is not None:
            support_sets[vector].add(owner)
    sharing_ok = True
    for vector, supporters in support_sets.items():
        if len(supporters) < result.min_words_per_vector:
            sharing_ok = False
            errors.append(
                f"used vector {vector} appears on only {len(supporters)} words "
                f"{sorted(supporters)} < min_words_per_vector="
                f"{result.min_words_per_vector}"
            )
    checks["every_used_vector_shared_by_k_words"] = sharing_ok

    actual_bottleneck = max(
        (sum(vector) for vector in result.codeword_vectors.values()), default=0
    )
    bottleneck_consistent = (
        result.status not in ("optimal", "feasible")
        or result.bottleneck is None
        or result.bottleneck == actual_bottleneck
    )
    checks["reported_bottleneck_matches_assignment"] = bottleneck_consistent
    if not bottleneck_consistent:
        errors.append(
            f"reported bottleneck {result.bottleneck} does not match assignment "
            f"max codeword total {actual_bottleneck}"
        )

    checks["used_codeword_count_matches"] = (
        result.used_codewords == len(ids)
    )
    if not checks["used_codeword_count_matches"]:
        errors.append(
            f"used_codewords={result.used_codewords} but {len(ids)} codewords "
            "are present"
        )

    return VerificationReport(
        ok=not errors,
        errors=errors,
        checks=checks,
        bottleneck=actual_bottleneck,
        used_codewords=len(ids),
    )


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate an offline rotatable retrieval codebook."
    )
    parser.add_argument(
        "--input",
        "-i",
        required=True,
        help="JSON file: {word_vectors, codeword_count, max_expansion, "
        "min_words_per_vector?}",
    )
    parser.add_argument("--output", "-o", help="write JSON result here (default: stdout)")
    parser.add_argument(
        "--node-limit",
        type=int,
        default=None,
        help="optional cap on total enumeration/backtracking search steps",
    )
    args = parser.parse_args(argv)

    with open(args.input, "r", encoding="utf-8") as handle:
        spec = json.load(handle)
    if not isinstance(spec, dict) or "word_vectors" not in spec:
        raise CodebookError(
            "input JSON must be an object containing 'word_vectors'"
        )

    result = generate_codebook(
        spec["word_vectors"],
        codeword_count=spec["codeword_count"],
        max_expansion=spec["max_expansion"],
        min_words_per_vector=spec.get("min_words_per_vector", 1),
        node_limit=args.node_limit or spec.get("node_limit"),
    )
    payload = json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as handle:
            handle.write(payload + "\n")
    else:
        print(payload)
    print(
        f"[codebook] status={result.status} bottleneck={result.bottleneck} "
        f"used={result.used_codewords}/{result.codeword_count_limit} "
        f"nodes={result.search_nodes} {result.message}",
        file=sys.stderr,
    )
    if result.status == "optimal":
        return 0
    if result.status == "infeasible":
        return 2
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
