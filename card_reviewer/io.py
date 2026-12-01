"""JSON request/response I/O and the ``python -m card_reviewer`` CLI.

Request schema (all weights may be ``"1/2"`` strings, ``[1, 2]`` arrays or
integers; patterns may be ``"1010"`` strings, bit lists or
``{"rows": [...]}``):

.. code-block:: json

    {
      "name": "example",
      "rule": {
        "width": 2,
        "permutation_mode": "shared",
        "permutations": [[0, 1], [1, 0]],
        "permutation_weights": ["1/2", "1/2"],
        "pixel_rules": [
          {"tables": {
             "0": [{"weight": "1/2", "card_a": [1, 0], "card_b": [1, 0]}],
             "1": [{"weight": "1", "card_a": [1, 0], "card_b": [0, 1]}]
          }}
        ]
      },
      "patterns": ["00", "01"],
      "comparisons": [
        {"name": "pair-1", "x_index": 0, "y_index": 1}
      ],
      "images": ["00", "01"],
      "offsets": [{"dx": 0, "dy": 0, "unit": "microcell"}],
      "threshold": 2,
      "transparency": "or",
      "check_reconstruction": true
    }
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .errors import CardReviewerError, RequestValidationError
from .model import (
    ComparisonItem,
    GenerationRule,
    PixelRule,
    RegistrationOffset,
    ReviewRequest,
    coerce_bits,
)
from .review import ReviewReport, format_report_text, review_rule


def load_json(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    try:
        with p.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError as exc:
        raise RequestValidationError(f"request file not found: {p}") from exc
    except json.JSONDecodeError as exc:
        raise RequestValidationError(f"invalid JSON in {p}: {exc}") from exc
    if not isinstance(data, dict):
        raise RequestValidationError("request JSON must be an object")
    return data


def load_request(path: str | Path) -> ReviewRequest:
    """Load and parse a review request JSON file into a :class:`ReviewRequest`."""
    return request_from_dict(load_json(path))


def _parse_offset(raw: Any) -> RegistrationOffset:
    if isinstance(raw, RegistrationOffset):
        return raw
    if isinstance(raw, (list, tuple)):
        if len(raw) not in (2, 3):
            raise RequestValidationError(f"offset must be [dx, dy] or [dx, dy, unit], got {raw!r}")
        dx, dy = raw[0], raw[1]
        unit = raw[2] if len(raw) == 3 else "microcell"
        return RegistrationOffset(dx, dy, unit)
    if isinstance(raw, dict):
        return RegistrationOffset(
            raw.get("dx", 0),
            raw.get("dy", 0),
            raw.get("unit", "microcell"),
        )
    raise RequestValidationError(f"cannot parse offset {raw!r}")


def _parse_rule(raw: dict[str, Any]) -> GenerationRule:
    if not isinstance(raw, dict):
        raise RequestValidationError("'rule' must be a JSON object")
    pixel_rules = raw.get("pixel_rules")
    if pixel_rules is None:
        # Allow a single inline pixel-rule mapping.
        pixel_rules = [raw]
    return GenerationRule(
        pixel_rules=pixel_rules,
        width=raw.get("width"),
        permutation_mode=raw.get("permutation_mode", "shared"),
        permutations=raw.get("permutations"),
        permutation_weights=raw.get("permutation_weights"),
        name=str(raw.get("name", "")),
    )


def _parse_comparisons(
    raw_items: Any, patterns: list[tuple[int, ...]]
) -> list[ComparisonItem]:
    if not isinstance(raw_items, list) or not raw_items:
        raise RequestValidationError("'comparisons' must be a non-empty list")
    items: list[ComparisonItem] = []
    for index, raw in enumerate(raw_items):
        name = f"item-{index + 1}"
        if isinstance(raw, ComparisonItem):
            items.append(raw)
            continue
        if isinstance(raw, (list, tuple)) and len(raw) == 2:
            x_spec, y_spec = raw
            items.append(
                ComparisonItem(
                    coerce_bits(x_spec, what=f"comparison #{index} x"),
                    coerce_bits(y_spec, what=f"comparison #{index} y"),
                    name=name,
                )
            )
            continue
        if not isinstance(raw, dict):
            raise RequestValidationError(f"comparison #{index} has unsupported form {raw!r}")
        name = str(raw.get("name", name))
        x_spec = raw.get("x", raw.get("pattern_x", raw.get("a")))
        y_spec = raw.get("y", raw.get("pattern_y", raw.get("b")))
        if x_spec is None and "x_index" in raw:
            x_spec = patterns[int(raw["x_index"])]
        if y_spec is None and "y_index" in raw:
            y_spec = patterns[int(raw["y_index"])]
        if x_spec is None or y_spec is None:
            raise RequestValidationError(
                f"comparison #{index} must provide x/y specs or x_index/y_index"
            )
        items.append(
            ComparisonItem(
                coerce_bits(x_spec, what=f"comparison #{index} x"),
                coerce_bits(y_spec, what=f"comparison #{index} y"),
                name=name,
            )
        )
    return items


def request_from_dict(data: dict[str, Any]) -> ReviewRequest:
    """Parse a request mapping (as loaded from JSON) into a ReviewRequest."""
    rule = _parse_rule(data["rule"] if "rule" in data else data)

    raw_patterns = data.get("patterns", [])
    patterns = [coerce_bits(p, length=rule.n_pixels, what=f"patterns[{i}]")
                for i, p in enumerate(raw_patterns)]

    comparisons = _parse_comparisons(data.get("comparisons", []), patterns)
    for item in comparisons:
        if len(item.x) != rule.n_pixels or len(item.y) != rule.n_pixels:
            raise RequestValidationError(
                f"comparison pattern length must equal N={rule.n_pixels}"
            )

    offsets = [_parse_offset(o) for o in data.get("offsets", [])]
    threshold = int(data.get("threshold", 2))
    transparency = str(data.get("transparency", "or"))
    check_reconstruction = bool(data.get("check_reconstruction", True))

    images: list[tuple[int, ...]] = []
    raw_images = data.get("images")
    if raw_images is not None:
        for i, spec in enumerate(raw_images):
            if isinstance(spec, int) and not isinstance(spec, bool):
                if spec < 0 or spec >= len(patterns):
                    raise RequestValidationError(
                        f"images[{i}] index {spec} out of range for patterns"
                    )
                images.append(patterns[spec])
            elif isinstance(spec, dict) and "index" in spec:
                idx = int(spec["index"])
                images.append(patterns[idx])
            else:
                images.append(coerce_bits(spec, length=rule.n_pixels, what=f"images[{i}]"))
    else:
        # Default target images: the union of comparison patterns.
        seen: set[Observation] = set()
        for item in comparisons:
            for pat in (item.x, item.y):
                if pat not in seen:
                    seen.add(pat)
                    images.append(pat)

    return ReviewRequest(
        rule=rule,
        comparisons=comparisons,
        offsets=offsets,
        threshold=threshold,
        transparency=transparency,
        check_reconstruction=check_reconstruction,
        images=images,
        name=str(data.get("name", rule.name)),
    )


def run_request(data_or_path: dict[str, Any] | str | Path | ReviewRequest) -> ReviewReport:
    """Parse a request mapping/path (or accept a parsed ReviewRequest) and run."""
    if isinstance(data_or_path, ReviewRequest):
        request = data_or_path
    elif isinstance(data_or_path, (str, Path)):
        request = load_request(data_or_path)
    else:
        request = request_from_dict(data_or_path)
    return review_rule(
        request.rule,
        request.comparisons,
        offsets=request.offsets,
        threshold=request.threshold,
        transparency=request.transparency,
        images=request.images if request.check_reconstruction else None,
        check_reconstruction=request.check_reconstruction,
        name=request.name,
    )


def report_to_dict(report: ReviewReport, *, max_failures: int | None = 50,
                   max_differences: int | None = 100) -> dict[str, Any]:
    return report.to_dict(max_failures=max_failures, max_differences=max_differences)


def write_report(report: ReviewReport, path: str | Path, *, as_json: bool = True) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if as_json:
        p.write_text(
            json.dumps(report_to_dict(report), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    else:
        p.write_text(format_report_text(report) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Built-in demonstration scenarios (also used by `python -m card_reviewer demo`)
# ---------------------------------------------------------------------------

def mandated_leak_rule() -> GenerationRule:
    """The task's cross-check rule: identical single-cell marginals but a
    batch-shared permutation makes the whole-card distributions differ.

    N=2 pixels (one row), m=2 microcells, shared uniform permutation over
    identity/swap.  Pixel 0 is the same in both compared patterns; pixel 1
    changes colour.  Every printed microcell has P(black)=1/2 under both
    patterns, yet the full-card supports are disjoint.
    """
    pixel0 = PixelRule(
        {
            0: [{"weight": 1, "card_a": [1, 0], "card_b": [0, 1]}],
            1: [{"weight": 1, "card_a": [1, 0], "card_b": [0, 1]}],
        }
    )
    pixel1 = PixelRule(
        {
            0: [{"weight": 1, "card_a": [1, 0], "card_b": [0, 1]}],
            1: [{"weight": 1, "card_a": [0, 1], "card_b": [1, 0]}],
        }
    )
    return GenerationRule(
        name="mandated-marginal-equal-shared-perm-leak",
        width=2,
        permutation_mode="shared",
        permutations=[[0, 1], [1, 0]],
        permutation_weights=["1/2", "1/2"],
        pixel_rules=[pixel0, pixel1],
    )


def sound_vcs_rule(*, mode: str = "independent", n_pixels: int = 4, width: int = 2,
                   weighted: bool = True) -> GenerationRule:
    """A sound (2,2) visual-crypto rule: white pixels stack to one black
    microcell (count=1) and black pixels to two (count=2), so threshold 2
    reads the original back at zero offset for every outcome.

    With ``weighted=True`` the orientation randomness lives in explicit exact
    half-weight candidate tables; the permutation layer still runs.  The
    unweighted variant puts the orientation randomness entirely in the
    uniform permutation.
    """
    if n_pixels > 6:
        raise ValueError("this demo helper is bounded by the task's N<=6")
    rules = []
    for _ in range(n_pixels):
        if weighted:
            tables = {
                0: [
                    {"weight": "1/2", "card_a": [1, 0], "card_b": [1, 0]},
                    {"weight": "1/2", "card_a": [0, 1], "card_b": [0, 1]},
                ],
                1: [
                    {"weight": "1/2", "card_a": [1, 0], "card_b": [0, 1]},
                    {"weight": "1/2", "card_a": [0, 1], "card_b": [1, 0]},
                ],
            }
        else:
            tables = {
                0: [{"weight": 1, "card_a": [1, 0], "card_b": [1, 0]}],
                1: [{"weight": 1, "card_a": [1, 0], "card_b": [0, 1]}],
            }
        rules.append(PixelRule(tables))
    return GenerationRule(
        name=f"sound-2of2-vcs-{mode}-{'weighted' if weighted else 'perm'}",
        width=width,
        permutation_mode=mode,
        permutations=[[0, 1], [1, 0]],
        permutation_weights=["1/2", "1/2"],
        pixel_rules=rules,
    )


def build_demo_reports() -> Sequence[ReviewReport]:
    """Build the two evidence scenarios used by the ``demo`` subcommand."""
    # Scenario 1: the mandated marginal-equal / shared-permutation leak.
    leak_rule = mandated_leak_rule()
    leak_report = review_rule(
        leak_rule,
        [ComparisonItem((0, 0), (0, 1), name="00-vs-01 (pixel 2 flips)")],
        offsets=[RegistrationOffset(0, 0, "microcell")],
        threshold=2,
        check_reconstruction=False,  # this toy rule is the security cross-check fixture
        name="Scenario 1: mandated shared-permutation whole-card leak",
    )

    # Scenario 2: a sound weighted VCS with independent per-pixel permutations;
    # every pattern vs all-white must be indistinguishable, and the public
    # threshold 2 must read every pattern back at zero registration.
    sound = sound_vcs_rule(mode="independent", n_pixels=4, width=2, weighted=True)
    patterns = [
        tuple((p >> k) & 1 for k in range(3, -1, -1)) for p in range(16)
    ]
    comparisons = [
        ComparisonItem((0, 0, 0, 0), pat, name=f"all-white-vs-{''.join(map(str, pat))}")
        for pat in patterns[1:]
    ]
    sound_report = review_rule(
        sound,
        comparisons,
        offsets=[RegistrationOffset(0, 0, "microcell")],
        threshold=2,
        images=patterns,
        name="Scenario 2: sound weighted (2,2) VCS, independent permutations",
    )

    # Scenario 3: same sound basis tables but batch-shared permutation with
    # deterministic candidates (orientation randomness lives only in the one
    # shared permutation).  Card A stays independent of the pattern; card B
    # leaks the pattern at whole-card level even though every single-cell
    # marginal is 1/2.  Reconstruction at zero offset still succeeds (contrast
    # is permutation-invariant).
    shared_sound = sound_vcs_rule(mode="shared", n_pixels=4, width=2, weighted=False)
    shared_report = review_rule(
        shared_sound,
        [ComparisonItem((0, 0, 0, 0), (0, 1, 0, 0), name="0000-vs-0100")],
        offsets=[RegistrationOffset(0, 0, "microcell")],
        threshold=2,
        images=[(0, 0, 0, 0), (0, 1, 0, 0)],
        name="Scenario 3: sound VCS tables with batch-shared permutation (card B leaks)",
    )
    return [leak_report, sound_report, shared_report]


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="card_reviewer",
        description="生成规则审查器: whole-card distribution equivalence + overlay threshold read-back",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_review = sub.add_parser("review", help="review a JSON request file")
    p_review.add_argument("request", help="path to the request JSON")
    p_review.add_argument("--out", help="write the JSON report to this path")
    p_review.add_argument("--text", action="store_true", help="print human-readable text")
    p_review.add_argument(
        "--max-failures", type=int, default=50, help="max failure witnesses in JSON (default 50)"
    )

    p_demo = sub.add_parser("demo", help="run built-in synthetic evidence scenarios")
    p_demo.add_argument("--out", help="write combined JSON report to this path")
    p_demo.add_argument("--json", action="store_true", help="print combined JSON to stdout")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "review":
            report = run_request(args.request)
            if args.out:
                write_report(report, args.out, as_json=not args.text)
                print(f"report written to {args.out}")
            if args.text:
                print(format_report_text(report))
            elif not args.out:
                print(json.dumps(report_to_dict(report), ensure_ascii=False, indent=2))
            elif args.out and not args.text:
                # Report was written; also print a short text summary to stdout.
                print(format_report_text(report))
            return 0 if report.accepted else 2

        if args.command == "demo":
            reports = list(build_demo_reports())
            if args.out:
                combined = {
                    "tool": "card_reviewer demo",
                    "scenarios": [report_to_dict(r) for r in reports],
                    "all_accepted": all(r.accepted for r in reports),
                }
                Path(args.out).write_text(
                    json.dumps(combined, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                print(f"demo report written to {args.out}")
            if args.json:
                combined = {
                    "tool": "card_reviewer demo",
                    "scenarios": [report_to_dict(r) for r in reports],
                    "all_accepted": all(r.accepted for r in reports),
                }
                print(json.dumps(combined, ensure_ascii=False, indent=2))
            else:
                for report in reports:
                    print(format_report_text(report))
                    print()
            # The mandated leak scenario is expected to be rejected; the sound
            # scenario accepted.  Exit 0 because the demo itself ran correctly.
            return 0

        parser.error(f"unknown command {args.command!r}")  # pragma: no cover
        return 1
    except CardReviewerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
