"""Command-line synthetic validation/demo for ``python3 -m replay_export``."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .costs import ByteCostTable
from .exporter import export_publication
from .scenarios import (
    branching_cost_tree,
    permission_branch_tree,
    same_picture_branch_tree,
    twelve_version_chain,
)


def _print_result(name: str, result) -> None:
    opt = result.optimization
    print(f"\n== {name} ==")
    print(f"verified: {result.verification.ok}")
    print(
        f"versions: {len(result.compiled.tree.nodes)}, "
        f"paths: {result.verification.paths_checked}, "
        f"stops: {result.verification.stops_checked}"
    )
    print(
        f"minimum cost units: {opt.best_bytes} "
        f"(unmerged all-delta baseline {opt.baseline_bytes}, "
        f"candidates {opt.candidates_evaluated}); "
        f"canonical JSON archive: {result.archive_byte_length} bytes"
    )
    print(f"id scheme: {'compact' if result.plan.renumber else 'source'}")
    print("modes: " + ", ".join(f"{k}={v}" for k, v in result.plan.modes.items()))
    print("cost breakdown: " + json.dumps(result.plan.breakdown, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run local synthetic replay export checks")
    parser.add_argument(
        "--write-examples",
        action="store_true",
        help="write JSON archives under examples/",
    )
    parser.add_argument(
        "--cheap-keyframes",
        action="store_true",
        help="also run the zero-coordinate / cheap-keyframe cost stress case",
    )
    args = parser.parse_args(argv)

    examples_dir = Path(__file__).resolve().parents[1] / "examples"
    if args.write_examples:
        examples_dir.mkdir(exist_ok=True)

    tree, policy = permission_branch_tree()
    permission_result = export_publication(tree, policy)
    _print_result("permission / eraser / branch undo", permission_result)
    if args.write_examples:
        permission_result.write_json(examples_dir / "permission-branch.json")

    same_tree = same_picture_branch_tree()
    same_result = export_publication(same_tree)
    _print_result("same tip picture, different undo layers", same_result)
    if args.write_examples:
        same_result.write_json(examples_dir / "same-picture-branches.json")

    chain_tree = twelve_version_chain()
    chain_result = export_publication(chain_tree)
    _print_result("twelve-version exhaustive boundary", chain_result)
    if args.write_examples:
        chain_result.write_json(examples_dir / "twelve-version-chain.json")

    branch_tree = branching_cost_tree()
    branch_result = export_publication(branch_tree)
    _print_result("shared prefix and mixed branches", branch_result)
    if args.write_examples:
        branch_result.write_json(examples_dir / "branching-cost-tree.json")

    if args.cheap_keyframes:
        prices = {key: 0 for key in ByteCostTable().prices}
        prices.update({"operation_record": 100, "keyframe_header": 1, "keyframe_layer": 1})
        cheap_result = export_publication(chain_tree, costs=ByteCostTable(prices))
        _print_result("custom cheap-keyframe table", cheap_result)

    all_ok = all(
        result.verification.ok
        for result in (
            permission_result,
            same_result,
            chain_result,
            branch_result,
        )
    )
    print("\nDEMO_RESULT:", "OK" if all_ok else "FAILED")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
