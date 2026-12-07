"""Data models for a hearing group and a selected public draft."""

from __future__ import annotations

from dataclasses import dataclass, field

from .errors import InvalidGroupError


@dataclass(frozen=True)
class Group:
    """One hearing panel's ordered term list.

    Attributes:
        name: Unique panel identifier.
        words: Ordered sequence of terms. The same term may appear more than
            once; each occurrence keeps its own position (0-based).
        deletable_positions: Positions the external proofreader is allowed to
            remove. Any position outside this set is mandatory and survives
            every legal alignment.
        anchor_positions: Protected anchor positions. They must appear in
            every legal alignment (they cannot be deleted even when listed in
            ``deletable_positions``).
    """

    name: str
    words: tuple[str, ...]
    deletable_positions: frozenset[int]
    anchor_positions: frozenset[int]

    def __init__(
        self,
        name: str,
        words: "tuple[str, ...] | list[str]",
        deletable_positions: "set[int] | frozenset[int] | tuple[int, ...]",
        anchor_positions: "set[int] | frozenset[int] | tuple[int, ...]" = (),
    ) -> None:
        if not isinstance(name, str) or not name:
            raise InvalidGroupError("group name must be a non-empty string")
        words_tuple = tuple(words)
        if not words_tuple:
            raise InvalidGroupError(f"group {name!r} must contain at least one word")
        if any(not isinstance(w, str) for w in words_tuple):
            raise InvalidGroupError(f"group {name!r}: every word must be a string")

        try:
            deletable = frozenset(int(p) for p in deletable_positions)
            anchors = frozenset(int(p) for p in anchor_positions)
        except (TypeError, ValueError) as exc:  # pragma: no cover - defensive
            raise InvalidGroupError(
                f"group {name!r}: positions must be integers"
            ) from exc

        upper = len(words_tuple)
        for label, positions in (
            ("deletable_positions", deletable),
            ("anchor_positions", anchors),
        ):
            bad = [p for p in positions if p < 0 or p >= upper]
            if bad:
                raise InvalidGroupError(
                    f"group {name!r}: {label} contains out-of-range positions "
                    f"{sorted(bad)}; valid range is 0..{upper - 1}"
                )

        # ``object.__setattr__`` is required because the dataclass is frozen.
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "words", words_tuple)
        object.__setattr__(self, "deletable_positions", deletable)
        object.__setattr__(self, "anchor_positions", anchors)

    @property
    def mandatory_positions(self) -> frozenset[int]:
        """Positions every legal alignment must retain.

        These are the non-deletable positions plus every protected anchor.
        """
        return (
            frozenset(range(len(self.words))) - self.deletable_positions
        ) | self.anchor_positions

    @property
    def optional_positions(self) -> frozenset[int]:
        """Positions a legal alignment may either keep or drop."""
        return self.deletable_positions - self.anchor_positions


@dataclass(frozen=True)
class DraftResult:
    """The winning public draft together with its provenance.

    Attributes:
        draft: Ordered terms of the selected public draft (a subsequence of
            every supporting group's original term string).
        score: Total weight of the draft under the configured scorer.
        supporting_groups: Names of the groups that can produce the draft via
            at least one anchor-preserving legal alignment, sorted for
            deterministic output.
        positions: Mapping ``group name -> tuple of original positions``.
            Each tuple is the lexicographically smallest legal alignment that
            group has for the draft; use
            :func:`hearing_terms.generator.all_alignments` to enumerate every
            alignment.
    """

    draft: tuple[str, ...]
    score: float
    supporting_groups: tuple[str, ...]
    positions: dict[str, tuple[int, ...]] = field(default_factory=dict)
