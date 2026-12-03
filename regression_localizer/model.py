"""Hypothesis space, consistency filtering and equivalence classes.

Modelling assumptions (these are the whole point of the tool, so they are
spelled out here and repeated in the README):

* Exactly one commit is the *first* commit that introduced the fault.
  If ``c`` is that commit, then ``c`` and every descendant of ``c`` fail,
  and every commit that is not a descendant of ``c`` passes.  Because the
  ancestor relation is reflexive, ``c`` itself fails.
* At most one recorded test outcome in the whole investigation is inverted
  (a pass recorded for a failing run, or the other way round).
* Candidate ``c`` is *consistent* with the recorded observations when at
  most one observation disagrees with what ``c`` predicts.
"""

from __future__ import annotations

from .graph import FAIL, PASS, CommitGraph

MAX_FLIPS = 1


def implied_outcome(ancestors: dict[str, frozenset[str]], first_fail: str, commit: str) -> str:
    """Outcome a commit must show when ``first_fail`` is the broken commit.

    The broken commit and all of its descendants fail; everything else
    passes.  ``ancestors[commit]`` contains ``commit`` and every ancestor,
    so ``first_fail`` being in it means ``commit`` contains the fault.
    """
    return FAIL if first_fail in ancestors[commit] else PASS


class State:
    """An immutable snapshot: graph, rerunnable set and observation records.

    ``records`` is a sequence of ``(commit, outcome)`` pairs.  Duplicate
    commits are kept on purpose: a commit can be re-run, and every recorded
    result counts separately against the one-inverted-record budget.
    """

    def __init__(
        self,
        graph: CommitGraph,
        rerunnable,
        records,
    ) -> None:
        graph.validate()
        self.graph = graph
        self.rerunnable = frozenset(rerunnable)
        unknown = set(self.rerunnable) - set(graph.commits)
        if unknown:
            raise ValueError(f"rerunnable commits not in graph: {sorted(unknown)}")
        self.records: list[tuple[str, str]] = []
        for commit, outcome in records:
            if commit not in graph:
                raise ValueError(f"observed commit {commit!r} is not in the graph")
            if outcome not in (FAIL, PASS):
                raise ValueError(
                    f"outcome for {commit!r} must be 'pass' or 'fail', got {outcome!r}"
                )
            self.records.append((commit, outcome))
        self._anc = {c: graph.ancestors(c) for c in graph.commits}
        self._mismatch = {c: self._count_mismatches(c) for c in graph.commits}

    @property
    def observations(self) -> dict[str, str]:
        """Latest recorded outcome per commit (convenience view)."""
        view: dict[str, str] = {}
        for commit, outcome in self.records:
            view[commit] = outcome
        return view

    # ------------------------------------------------------------------
    # consistency
    # ------------------------------------------------------------------
    def _count_mismatches(self, candidate: str) -> int:
        return sum(
            1
            for commit, observed in self.records
            if implied_outcome(self._anc, candidate, commit) != observed
        )

    def mismatch(self, candidate: str) -> int:
        """How many records this candidate would have to explain wrongly."""
        return self._mismatch[candidate]

    @property
    def candidates(self) -> frozenset[str]:
        """Commits that could be the first failure within the flip budget."""
        return frozenset(c for c, m in self._mismatch.items() if m <= MAX_FLIPS)

    @property
    def min_mismatches(self) -> int:
        return min(self._mismatch.values()) if self._mismatch else 0

    @property
    def consistent(self) -> bool:
        """True when some hypothesis explains the observations within budget."""
        return bool(self.candidates)

    def blame_counts(self) -> dict[str, int]:
        """Number of recorded observations each candidate explains wrongly."""
        return dict(self._mismatch)

    def definite_failures(self) -> frozenset[str]:
        """Observed failures that every surviving hypothesis agrees failed.

        These are the observations we may treat as genuinely failed.  Any
        hypothesis whose first failure is *after* such a commit would predict
        that commit passes, so it uses up its single flip on that record and
        is only admissible if nothing else disagrees.  The exclusion is
        enforced by consistency filtering; this helper exposes the judgement.
        """
        surviving = self.candidates
        return frozenset(
            commit
            for commit, observed in self.records
            if observed == FAIL
            and all(
                implied_outcome(self._anc, c, commit) == FAIL for c in surviving
            )
        )

    def latest_definite_failure(self) -> str | None:
        """The latest observed failure every surviving hypothesis agrees on."""
        definite = self.definite_failures()
        if not definite:
            return None
        # "Latest" = no other definite failure is a descendant of it.
        return max(
            definite,
            key=lambda c: (len(self._anc[c]), c),
        )


    # ------------------------------------------------------------------
    # equivalence classes
    # ------------------------------------------------------------------
    def signature(self, candidate: str) -> tuple[str, ...]:
        """What every rerunnable commit would show under this hypothesis."""
        return tuple(
            implied_outcome(self._anc, candidate, probe)
            for probe in sorted(self.rerunnable)
        )

    def classes(self, subset=None) -> tuple[frozenset[str], ...]:
        """Group candidates the rerunnable set can never tell apart.

        Two candidates belong together when they predict the same outcome on
        every rerunnable commit.  A differing flip count does not separate
        them: a probe whose answer matches their (identical) prediction leaves
        both unchanged, and the adversary may always give that answer, so the
        pair can never be forced apart.
        """
        members = self.candidates if subset is None else frozenset(subset)
        by_key: dict[tuple, set[str]] = {}
        for candidate in members:
            by_key.setdefault(self.signature(candidate), set()).add(candidate)
        return tuple(
            frozenset(group)
            for group in sorted(by_key.values(), key=lambda g: min(g))
        )
