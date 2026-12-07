"""End-to-end demonstration on fully synthetic hearing-panel data.

Run from the repository root with:

    python3 -I examples/demo.py

Nothing here touches a network, real accounts or real devices; every term
list is generated inside this file.
"""

from pathlib import Path
import sys

# Make the local package importable under `python3 -I`, which isolates the
# interpreter from PYTHONPATH and site packages. Only a local path is added.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hearing_terms import (
    Group,
    all_alignments,
    generate,
    word_weight_scorer,
)


def main() -> None:
    # Three panels. Position 0-based. Anchors must survive even when they
    # appear inside the deletable-position set.
    panels = [
        Group(
            "panel-1",
            ("open", "budget", "budget", "close"),
            deletable_positions={1, 2},
        ),
        Group(
            "panel-2",
            ("open", "budget", "extra", "close"),
            deletable_positions={1, 2},
            anchor_positions={1},  # "budget" is a protected anchor
        ),
        Group(
            "panel-3",
            ("open", "note", "close"),
            deletable_positions={1},
        ),
    ]

    weights = {"open": 2.0, "budget": 4.0, "close": 2.0,
               "extra": 1.0, "note": 1.0}
    scorer = word_weight_scorer(weights)

    result = generate(panels, min_groups=2, scorer=scorer)
    assert result is not None
    print("winning draft :", result.draft)
    print("total weight  :", result.score)
    print("panels counted:", result.supporting_groups)
    for name in result.supporting_groups:
        print(f"  positions in {name}: {result.positions[name]}")

    # Panel-1 has two distinct alignments for the repeated "budget" term but
    # still contributes only one vote; enumerate all of them explicitly.
    print()
    print(
        "all legal alignments of ('open','budget','close') in panel-1:",
        all_alignments(panels[0], ("open", "budget", "close")),
    )

    # A draft dropping the protected anchor must be rejected.
    print()
    print(
        "panel-2 supports ('open','extra','close') "
        "(drops anchor 'budget')? ->",
        all_alignments(panels[1], ("open", "extra", "close")),
    )


if __name__ == "__main__":
    main()
