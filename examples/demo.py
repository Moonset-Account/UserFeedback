"""Walk through the headline review example and print the reasoning.

Run with::

    python3 examples/demo.py
"""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from exposure_judge import analyze, puzzle_from_dict  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent


def show(path: pathlib.Path) -> None:
    request = json.loads(path.read_text(encoding="utf-8"))
    report = analyze(puzzle_from_dict(request))
    print(f"== {path.name} ==")
    print(f"satisfiable: {report.satisfiable}")
    print(f"retained parameter assignments: {len(report.assignments)}")
    for assignment in report.assignments:
        rendered = ", ".join(
            f"{name}=(gain {choice.gain}, bias {choice.bias})"
            for name, choice in assignment.items()
        )
        print(f"  {rendered}")
    for pair in report.pairs:
        print(f"  {pair.cell_a} vs {pair.cell_b}: {pair.verdict}")
        if pair.equal_witness is not None:
            originals = pair.equal_witness.originals
            print(
                "    equal witness:      "
                f"{pair.cell_a}={originals[pair.cell_a]}, "
                f"{pair.cell_b}={originals[pair.cell_b]}"
            )
        if pair.differ_witness is not None:
            originals = pair.differ_witness.originals
            print(
                "    differing witness:  "
                f"{pair.cell_a}={originals[pair.cell_a]}, "
                f"{pair.cell_b}={originals[pair.cell_b]}"
            )
    if report.conflict is not None:
        print("  irreducible conflict:")
        for cell, group, value in report.conflict.observations:
            print(f"    cell {cell} group {group} reads {value}")
        print("  replay request:")
        print(json.dumps(report.conflict.to_request(), indent=4))
    print()


if __name__ == "__main__":
    show(HERE / "review_ambiguous.json")
    show(HERE / "review_conflict.json")
