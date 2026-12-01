"""Data model for the generation-rule reviewer.

Semantics (also documented in README.md)
-----------------------------------------

* A binary secret pattern is a sequence of ``N`` bits in row-major order,
  ``N <= 6``.  Bit ``1`` means opaque black, bit ``0`` means transparent.
* The pattern is laid out on a grid of ``width`` secret pixels per row
  (``height = N / width``).
* Every secret pixel is expanded into ``m`` microcells on each card.  The
  ``m`` microcells of one pixel form one horizontal strip (micro-row) in the
  printed raster; card raster width is ``width * m`` microcells and raster
  height is ``height`` micro-rows.
* For each secret pixel and each secret colour (0 = white, 1 = black) the
  rule gives a finite candidate table.  Each :class:`Candidate` carries an
  exact weight (a probability; the table weights sum to exactly 1) and the
  pair of pre-permutation microcell vectors ``(card_a, card_b)`` — one
  length-``m`` bit vector for each custodian's card.
* Printing applies a permutation of the ``m`` microcell slots to BOTH cards
  of a pixel block.  ``permutation_mode`` is either:

  - ``"shared"``: one permutation is drawn once for the whole batch and
    applied to every secret pixel (this is the correlation that a reviewer
    must check at the whole-card level);
  - ``"independent"``: an independent permutation is drawn for every secret
    pixel.

  By default the permutation is uniform over all ``m!`` slot permutations;
  an explicit weighted finite permutation list may be supplied instead.
* A :class:`RegistrationOffset` ``(dx, dy)`` shifts card B's microcell raster
  relative to card A.  ``unit="microcell"`` (default) treats ``dx``/``dy`` as
  microcell columns / micro-rows; ``unit="pixel"`` converts ``dx`` to
  ``dx * m`` microcell columns (one secret-pixel block is ``m`` columns
  wide) while ``dy`` stays in micro-rows (a block is one micro-row tall).
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Mapping, Sequence

from .errors import RequestValidationError, RuleValidationError

Bit = int
Observation = tuple[int, ...]

#: The problem statement bounds one review batch to at most six secret pixels.
MAX_SECRET_PIXELS = 6


def parse_exact_fraction(value: Any, *, what: str = "weight") -> Fraction:
    """Parse an exact rational weight/probability.

    Accepted forms:

    * :class:`fractions.Fraction`;
    * ``int`` (e.g. ``1``);
    * ``str`` such as ``"1/2"``, ``" 1 / 3 "`` or ``"0.25"``;
    * a two-element sequence ``[numerator, denominator]``.

    Floats are accepted but converted via :class:`Fraction`'s exact binary
    value; callers should prefer the exact forms above.
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):
        raise RuleValidationError(f"{what} must be a rational number, got bool {value!r}")
    if isinstance(value, int):
        return Fraction(value, 1)
    if isinstance(value, float):
        return Fraction(value)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            raise RuleValidationError(f"{what} is an empty string")
        if "/" in s:
            num_s, den_s = s.split("/", 1)
            try:
                return Fraction(int(num_s.strip()), int(den_s.strip()))
            except (ValueError, ZeroDivisionError) as exc:
                raise RuleValidationError(f"invalid rational {what} {value!r}: {exc}") from exc
        try:
            return Fraction(s)
        except (ValueError, ZeroDivisionError) as exc:
            raise RuleValidationError(f"invalid rational {what} {value!r}: {exc}") from exc
    if isinstance(value, (list, tuple)) and len(value) == 2:
        try:
            return Fraction(int(value[0]), int(value[1]))
        except (ValueError, ZeroDivisionError, TypeError) as exc:
            raise RuleValidationError(f"invalid rational {what} {value!r}: {exc}") from exc
    raise RuleValidationError(
        f"cannot parse {what} from {value!r}; use e.g. '1/2', 1, or [1, 2]"
    )


def coerce_bits(value: Any, length: int | None = None, *, what: str = "pattern") -> Observation:
    """Coerce a pattern/vector specification into a tuple of 0/1 ints.

    Accepted:

    * a string of ``0``/``1`` characters (whitespace ignored), e.g. ``"1010"``;
    * a sequence of ints/bools;
    * a mapping ``{"rows": ["10", "01"]}`` (row-major flatten) or
      ``{"bits": [1, 0, ...]}``.
    """
    bits: list[int] = []
    if isinstance(value, str):
        s = value.replace(" ", "").replace("\n", "").strip()
        if not s:
            raise RequestValidationError(f"{what} is empty")
        for ch in s:
            if ch == "0":
                bits.append(0)
            elif ch == "1":
                bits.append(1)
            else:
                raise RequestValidationError(
                    f"{what} string {value!r} may only contain '0' and '1'"
                )
    elif isinstance(value, Mapping):
        if "rows" in value:
            for row in value["rows"]:
                bits.extend(coerce_bits(row, what=what))
        elif "bits" in value:
            bits.extend(coerce_bits(value["bits"], what=what))
        else:
            raise RequestValidationError(
                f"{what} mapping must contain 'rows' or 'bits', got {list(value)!r}"
            )
    elif isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, str):
                bits.extend(coerce_bits(item, what=what))
            else:
                try:
                    b = int(item)
                except (TypeError, ValueError) as exc:
                    raise RequestValidationError(f"{what} contains non-binary item {item!r}") from exc
                if b not in (0, 1):
                    raise RequestValidationError(f"{what} may only contain 0/1, got {b}")
                bits.append(b)
    else:
        raise RequestValidationError(f"cannot interpret {what} value {value!r} as a bit pattern")

    out = tuple(bits)
    if length is not None and len(out) != length:
        raise RequestValidationError(
            f"{what} has length {len(out)} but the rule has {length} secret pixels"
        )
    return out


def pattern_to_blocks(pattern: Observation, microcells: int) -> list[str]:
    """Render a flat pixel-major card/pattern as one string per pixel block."""
    if len(pattern) % microcells != 0:
        raise RuleValidationError(
            f"observation length {len(pattern)} is not a multiple of microcells={microcells}"
        )
    return ["".join(str(b) for b in pattern[i : i + microcells]) for i in range(0, len(pattern), microcells)]


@dataclass
class Candidate:
    """One weighted candidate pair of microcell vectors.

    ``card_a`` / ``card_b`` are the pre-permutation microcell patterns printed
    on custodian A's and custodian B's card for one secret pixel.
    """

    weight: Fraction
    card_a: Observation
    card_b: Observation

    def __init__(self, weight: Any, card_a: Sequence[Any], card_b: Sequence[Any]) -> None:
        w = parse_exact_fraction(weight, what="candidate weight")
        if w < 0 or w > 1:
            raise RuleValidationError(f"candidate weight must be in [0, 1], got {w}")
        a = tuple(int(x) for x in card_a)
        b = tuple(int(x) for x in card_b)
        if not a or not b:
            raise RuleValidationError("candidate microcell vectors must be non-empty")
        if any(x not in (0, 1) for x in a + b):
            raise RuleValidationError("candidate microcell entries must be 0/1")
        if len(a) != len(b):
            raise RuleValidationError(
                f"card_a length {len(a)} != card_b length {len(b)} in candidate"
            )
        self.weight = w
        self.card_a = a
        self.card_b = b

    def to_dict(self) -> dict[str, Any]:
        return {
            "weight": f"{self.weight.numerator}/{self.weight.denominator}",
            "card_a": list(self.card_a),
            "card_b": list(self.card_b),
        }


@dataclass
class PixelRule:
    """Candidate tables for one secret pixel, keyed by secret colour 0/1."""

    tables: dict[int, list[Candidate]]

    def __init__(self, tables: Mapping[Any, Any]) -> None:
        if not isinstance(tables, Mapping):
            raise RuleValidationError("pixel rule must be a mapping {'0': [...], '1': [...]}")
        normalized: dict[int, list[Candidate]] = {}
        for color in (0, 1):
            key = color if color in tables else str(color)
            if key not in tables:
                raise RuleValidationError(
                    f"pixel rule is missing the candidate table for colour {color}"
                )
            raw_candidates = tables[key]
            if not isinstance(raw_candidates, (list, tuple)) or not raw_candidates:
                raise RuleValidationError(
                    f"candidate table for colour {color} must be a non-empty list"
                )
            candidates: list[Candidate] = []
            for pos, raw in enumerate(raw_candidates):
                if isinstance(raw, Candidate):
                    cand = raw
                elif isinstance(raw, Mapping):
                    try:
                        cand = Candidate(
                            weight=raw.get("weight", raw.get("w")),
                            card_a=raw.get("card_a", raw.get("a", raw.get("share_a"))),
                            card_b=raw.get("card_b", raw.get("b", raw.get("share_b"))),
                        )
                    except RuleValidationError:
                        raise
                    except Exception as exc:  # pragma: no cover - defensive
                        raise RuleValidationError(
                            f"colour {color} candidate #{pos} is malformed: {exc}"
                        ) from exc
                else:
                    raise RuleValidationError(
                        f"colour {color} candidate #{pos} must be a Candidate or mapping"
                    )
                candidates.append(cand)
            total = sum((c.weight for c in candidates), Fraction(0, 1))
            if total != 1:
                raise RuleValidationError(
                    f"candidate weights for colour {color} sum to {total}, "
                    "but exact probability tables must sum to 1"
                )
            lengths = {len(c.card_a) for c in candidates}
            if len(lengths) != 1:
                raise RuleValidationError(
                    f"all candidates for colour {color} must use the same microcell count, "
                    f"got lengths {sorted(lengths)}"
                )
            if not any(c.weight > 0 for c in candidates):
                raise RuleValidationError(
                    f"colour {color} table has no candidate with positive weight"
                )
            normalized[color] = candidates
        self.tables = normalized

    @property
    def microcells(self) -> int:
        return len(self.tables[0][0].card_a)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tables": {
                str(color): [c.to_dict() for c in self.tables[color]] for color in (0, 1)
            }
        }


@dataclass
class RegistrationOffset:
    """A registration shift of card B relative to card A.

    ``dx``/``dy`` are integer shifts; see module docstring for ``unit``.
    """

    dx: int
    dy: int
    unit: str = "microcell"

    def __init__(self, dx: Any, dy: Any, unit: str = "microcell") -> None:
        try:
            self.dx = int(dx)
            self.dy = int(dy)
        except (TypeError, ValueError) as exc:
            raise RequestValidationError("offset dx/dy must be integers") from exc
        if isinstance(dx, bool) or isinstance(dy, bool):
            raise RequestValidationError("offset dx/dy must be integers")
        if unit not in ("microcell", "pixel"):
            raise RequestValidationError(
                f"offset unit must be 'microcell' or 'pixel', got {unit!r}"
            )
        self.unit = unit

    def effective_shift(self, microcells: int) -> tuple[int, int]:
        """Return the shift in microcell columns / micro-rows."""
        if self.unit == "microcell":
            return self.dx, self.dy
        return self.dx * microcells, self.dy

    def to_dict(self) -> dict[str, Any]:
        return {"dx": self.dx, "dy": self.dy, "unit": self.unit}

    def __str__(self) -> str:
        return f"({self.dx}, {self.dy}) {self.unit}"


@dataclass(frozen=True)
class ComparisonItem:
    """One allowed comparison between two binary secret patterns."""

    x: Observation
    y: Observation
    name: str = ""


@dataclass
class GenerationRule:
    """A complete generation/printing rule for one batch of secret pixels."""

    pixel_rules: list[PixelRule]
    width: int | None = None
    permutation_mode: str = "shared"
    permutations: tuple[Observation, ...] | None = None
    permutation_weights: tuple[Fraction, ...] | None = None
    name: str = ""

    def __init__(
        self,
        pixel_rules: Sequence[PixelRule | Mapping[Any, Any]],
        width: int | None = None,
        permutation_mode: str = "shared",
        permutations: Sequence[Sequence[int]] | None = None,
        permutation_weights: Sequence[Any] | None = None,
        name: str = "",
    ) -> None:
        if not isinstance(pixel_rules, (list, tuple)) or len(pixel_rules) == 0:
            raise RuleValidationError("rule must contain at least one pixel rule")
        rules: list[PixelRule] = []
        for pos, pr in enumerate(pixel_rules):
            if isinstance(pr, PixelRule):
                rules.append(pr)
            elif isinstance(pr, Mapping):
                rules.append(PixelRule(pr.get("tables", pr)))
            else:
                raise RuleValidationError(f"pixel rule #{pos} must be a PixelRule or mapping")
        n = len(rules)
        if n > MAX_SECRET_PIXELS:
            raise RuleValidationError(
                f"the task scope is at most {MAX_SECRET_PIXELS} secret pixels per batch; "
                f"got N={n}"
            )
        m = rules[0].microcells
        for pos, pr in enumerate(rules[1:], start=1):
            if pr.microcells != m:
                raise RuleValidationError(
                    f"pixel #{pos} uses {pr.microcells} microcells but pixel #0 uses {m}; "
                    "a rule must use one uniform microcell expansion"
                )
        if width is None:
            width = n
        if isinstance(width, bool) or not isinstance(width, int) or width <= 0:
            raise RuleValidationError(f"width must be a positive integer, got {width!r}")
        if n % width != 0:
            raise RuleValidationError(
                f"number of pixels N={n} is not divisible by width={width}; "
                "provide a width dividing N (or omit width for a single row)"
            )
        if permutation_mode not in ("shared", "independent"):
            raise RuleValidationError(
                f"permutation_mode must be 'shared' or 'independent', got {permutation_mode!r}"
            )

        if permutations is None:
            perms = tuple(tuple(p) for p in itertools.permutations(range(m)))
            weights = (Fraction(1, len(perms)),) * len(perms)
        else:
            perms: tuple[Observation, ...] = tuple(tuple(int(v) for v in p) for p in permutations)  # type: ignore[no-redef]
            for pi, perm in enumerate(perms):
                if sorted(perm) != list(range(m)) or len(perm) != m:
                    raise RuleValidationError(
                        f"permutation #{pi} {perm!r} is not a permutation of slots 0..{m - 1}"
                    )
            if permutation_weights is None:
                weights = (Fraction(1, len(perms)),) * len(perms)
            else:
                if len(permutation_weights) != len(perms):
                    raise RuleValidationError(
                        "permutation_weights length must match permutations length"
                    )
                weights = tuple(
                    parse_exact_fraction(w, what=f"permutation weight #{pi}")
                    for pi, w in enumerate(permutation_weights)
                )
                total = sum(weights, Fraction(0, 1))
                if total != 1:
                    raise RuleValidationError(
                        f"permutation weights sum to {total}, expected 1"
                    )
                if any(w < 0 for w in weights):
                    raise RuleValidationError("permutation weights must be non-negative")

        self.pixel_rules = rules
        self.width = width
        self.height = n // width
        self.n_pixels = n
        self.microcells = m
        self.permutation_mode = permutation_mode
        self.permutations = perms
        self.permutation_weights = weights
        self.name = name

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "width": self.width,
            "microcells": self.microcells,
            "permutation_mode": self.permutation_mode,
            "permutations": [list(p) for p in self.permutations],
            "permutation_weights": [
                f"{w.numerator}/{w.denominator}" for w in self.permutation_weights
            ],
            "pixel_rules": [pr.to_dict() for pr in self.pixel_rules],
        }


@dataclass
class ReviewRequest:
    """A fully parsed review request (used by the JSON/CLI layer)."""

    rule: GenerationRule
    comparisons: list[ComparisonItem]
    offsets: list[RegistrationOffset] = field(default_factory=list)
    threshold: int = 2
    transparency: str = "or"
    check_reconstruction: bool = True
    images: list[Observation] = field(default_factory=list)
    name: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.threshold, bool) or not isinstance(self.threshold, int):
            raise RequestValidationError("threshold must be an integer")
        if self.threshold < 0:
            raise RequestValidationError("threshold must be non-negative")
        if self.transparency not in ("or", "and"):
            raise RequestValidationError(
                f"transparency rule must be 'or' (physical transparent overlay) or 'and', "
                f"got {self.transparency!r}"
            )
        if not self.comparisons:
            raise RequestValidationError("at least one comparison item is required")
        if self.check_reconstruction and not self.offsets:
            raise RequestValidationError(
                "offsets must be a non-empty list when the reconstruction check is enabled "
                "(set check_reconstruction=false to run only the distribution review)"
            )
