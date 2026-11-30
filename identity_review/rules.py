"""Rule table and normalisation helpers.

The rule table is deliberately data-driven so that an operator can supply the
authoritative transliterations, character aliases and the marker that flags
day/month ambiguity instead of hard-coding them in the engine.

Rules understood by :func:`load_rules` (a plain mapping):

``name_transliterations``
    ``{canonical_latin: [spelling, ...]}``.  Grouping spellings into one
    canonical form is what lets a subject that matches under an old spelling and
    a new spelling be reported exactly once.

``character_aliases``
    ``{canonical_char: [alias_char, ...]}``.  Applied pairwise when normalising.
    Aliases are treated as symmetric: the first key that lists a character wins
    when collapsing to a canonical character.

``day_month_swap_marker``
    The single marker token that means "the numeric day and month of this
    birthday may have been swapped".  A record carrying it yields two birthday
    candidates instead of one.

``ignored_fields``
    Optional field names that are recorded but never used for matching.

Everything is optional; sensible empty defaults keep the module usable without
a table.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Mapping

DEFAULT_DAY_MONTH_SWAP_MARKER = "day_month_ambiguous"

# Fields that participate in identity matching.
NAME = "name"
CERTIFICATE_ID = "certificate_id"
BIRTHDAY = "birthday"
MATCHING_FIELDS = (NAME, CERTIFICATE_ID, BIRTHDAY)

_NON_WORD = re.compile(r"[\s\-_.·'’]+", re.UNICODE)


@dataclass(frozen=True)
class Rules:
    """Normalised, immutable view of a rule table."""

    name_transliterations: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    character_aliases: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    day_month_swap_marker: str = DEFAULT_DAY_MONTH_SWAP_MARKER
    ignored_fields: frozenset[str] = frozenset()

    # Derived indexes -----------------------------------------------------
    _spelling_to_canonical: Mapping[str, str] = field(
        default_factory=dict, repr=False, compare=False
    )
    _alias_to_canonical: Mapping[str, str] = field(
        default_factory=dict, repr=False, compare=False
    )

    def canonical_spelling(self, spelling: str) -> str:
        """Return the canonical spelling for a (possibly old) name spelling."""
        return self._spelling_to_canonical.get(spelling, spelling)

    def is_known_spelling(self, spelling: str) -> bool:
        return spelling in self._spelling_to_canonical

    def canonical_char(self, char: str) -> str:
        return self._alias_to_canonical.get(char, char)


def _as_str_list(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(str(v) for v in value)


def load_rules(table: Mapping[str, Any] | None) -> Rules:
    """Build a :class:`Rules` from a raw rule-table mapping."""
    table = dict(table or {})

    transliterations: dict[str, tuple[str, ...]] = {}
    spelling_to_canonical: dict[str, str] = {}
    for canonical, spellings in dict(table.get("name_transliterations", {})).items():
        canonical = str(canonical)
        variants = tuple(dict.fromkeys([canonical, *_as_str_list(spellings)]))
        transliterations[canonical] = variants
        for variant in variants:
            # First canonical definition wins; a spelling must not jump groups.
            spelling_to_canonical.setdefault(variant, canonical)

    aliases: dict[str, tuple[str, ...]] = {}
    alias_to_canonical: dict[str, str] = {}
    for canonical, alias_list in dict(table.get("character_aliases", {})).items():
        canonical = str(canonical)
        group = tuple(dict.fromkeys([canonical, *_as_str_list(alias_list)]))
        aliases[canonical] = group
        for ch in group:
            alias_to_canonical.setdefault(ch, canonical)

    marker = table.get("day_month_swap_marker", DEFAULT_DAY_MONTH_SWAP_MARKER)
    ignored = frozenset(str(f) for f in _as_str_list(table.get("ignored_fields")))

    return Rules(
        name_transliterations=transliterations,
        character_aliases=aliases,
        day_month_swap_marker=str(marker),
        ignored_fields=ignored,
        _spelling_to_canonical=spelling_to_canonical,
        _alias_to_canonical=alias_to_canonical,
    )


def _fold_width_and_case(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return text.strip().lower()


def normalise_name(raw: str, rules: Rules) -> str:
    """Normalise a name for comparison.

    Steps: Unicode NFKC + case fold, collapse separators, map character aliases,
    then map whole-string spellings to their canonical transliteration.
    """
    text = _fold_width_and_case(raw)
    text = _NON_WORD.sub(" ", text).strip()
    text = "".join(rules.canonical_char(ch) for ch in text)
    text = _NON_WORD.sub(" ", text).strip()
    return rules.canonical_spelling(text)


def normalise_certificate(raw: str) -> str:
    """Normalise a certificate number.

    Only case and separators are folded; leading zeros are preserved because
    they are meaningful in certificate numbers.
    """
    text = _fold_width_and_case(raw)
    return re.sub(r"[\s\-]+", "", text)


def _parse_numeric_date(raw: str) -> tuple[int, int, int] | None:
    text = raw.strip().replace("-", "/").replace(".", "/")
    parts = text.split("/")
    if len(parts) != 3:
        return None
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if any(n < 0 for n in nums):
        return None
    return nums[0], nums[1], nums[2]


def normalise_birthday(raw: str) -> str | None:
    """Fold a birthday to ``YYYY/MM/DD`` form when unambiguous.

    Only fully numeric ``A/B/C`` dates are folded.  Textual and other formats
    are returned in a compact comparable form so they still match each other
    literally without pretending to know their structure.
    """
    nums = _parse_numeric_date(raw)
    if nums is None:
        compact = re.sub(r"\s+", "", raw.strip().lower())
        return compact or None
    a, b, c = nums
    if a >= 1000:  # YYYY/MM/DD
        return f"{a:04d}/{b:02d}/{c:02d}"
    if c >= 1000:  # DD/MM/YYYY or MM/DD/YYYY
        if 1 <= b <= 12 and 1 <= a <= 31:
            return f"{c:04d}/{b:02d}/{a:02d}"
    return f"{a}/{b}/{c}"


def birthday_candidates(raw: str, rules: Rules, markers: frozenset[str]) -> tuple[str, ...]:
    """Return every admissible birthday reading for a raw value.

    When the record carries the configured day/month-swap marker and the date is
    numeric ``X/Y/YYYY`` in a range where swapping is possible, both
    ``YYYY/MM/DD`` readings are produced.  Otherwise a single normalised reading
    is returned (or an empty tuple when the value is unusable).
    """
    base = normalise_birthday(raw)
    if base is None:
        return ()

    if rules.day_month_swap_marker not in markers:
        return (base,)

    nums = _parse_numeric_date(raw)
    if nums is None:
        return (base,)
    first, second, year = nums
    if year < 1000:
        return (base,)
    readings: list[str] = []
    # DD/MM/YYYY
    if 1 <= second <= 12 and 1 <= first <= 31:
        readings.append(f"{year:04d}/{second:02d}/{first:02d}")
    # MM/DD/YYYY
    if 1 <= first <= 12 and 1 <= second <= 31:
        readings.append(f"{year:04d}/{first:02d}/{second:02d}")
    if not readings:
        return (base,)
    # Preserve order, drop duplicates.
    return tuple(dict.fromkeys(readings))
