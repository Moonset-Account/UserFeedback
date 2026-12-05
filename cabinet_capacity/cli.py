"""Command line interface for the offline cabinet capacity model.

Examples
--------
    python3 -m cabinet_capacity.cli solve examples/synthetic_cabinet.json \\
        -o examples/sample_report.json
    python3 -m cabinet_capacity.cli evaluate input.json \\
        --placement placement.json -o evaluation.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .evaluate import PlacementError, evaluate_placement
from .model import ModelError, build_model, load_input
from .search import find_best_arrangement


def _write_json(path: str | None, payload: dict[str, Any]) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    if path:
        Path(path).write_text(text + "\n", encoding="utf-8")
    else:
        sys.stdout.write(text + "\n")


def _fmt(value: float | None, digits: int = 3) -> str:
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}"


def _print_solve_summary(report: dict[str, Any]) -> None:
    search = report["search"]
    best = report.get("best")
    print(f"Cabinet capacity search  (cabinet: {report['title']}, tool v{__version__})")
    print(
        f"scope: {search['state_scope']}"
        + (f" state={search['state_id']}" if search["state_id"] else "")
        + f"; cross-feed pairs enforced: {search['require_cross_feed']}"
    )
    print(
        f"search: nodes={search['nodes_explored']} leaves={search['leaf_assignments']} "
        f"exact={search['exact']} truncated={search['truncated']} "
        f"optimal_arrangements={search['optimal_arrangement_count']}"
    )
    if not best:
        print("RESULT: no feasible arrangement found (even placing zero devices is unexpected).")
        return
    print(
        f"RESULT: maximum devices placed = {best['device_count']} / "
        f"{search['device_count_total']}  (best worst utilization "
        f"{_fmt(best['worst_utilization'] * 100 if best['worst_utilization'] is not None else None, 1)}%)"
    )
    print("Best phase/socket arrangement:")
    for item in best["placement"]:
        sockets = item["sockets"]
        print(f"  - {item['device_id']:<8} sockets {sockets[0]} + {sockets[1]}")

    bottleneck = best.get("bottleneck")
    if bottleneck and bottleneck.get("conductor"):
        print(
            f"Bottleneck: scenario={bottleneck['scenario_id']} state={bottleneck['state_id']} "
            f"conductor={bottleneck['conductor']} RMS={_fmt(bottleneck['rms'])} A "
            f"limit={_fmt(bottleneck['limit'])} A utilization="
            f"{_fmt(bottleneck['utilization'] * 100 if bottleneck['utilization'] is not None else None, 1)}%"
        )
        print("  per-order contributions at bottleneck:")
        total_sq = bottleneck.get("sum_sq", 0.0)
        for contribution in bottleneck.get("order_contributions", []):
            share = contribution["share_of_sum_sq"] * 100
            ph = contribution["phasor"]
            print(
                f"    h={contribution['order']:<2} |I_h|={_fmt(contribution['magnitude'])} A "
                f"phasor=({_fmt(ph['re'], 4)}, {_fmt(ph['im'], 4)}) "
                f"|I_h|^2={_fmt(contribution['sum_sq'], 3)} share={share:5.1f}%"
            )
        if total_sq > 0:
            print(f"    sum_h |I_h|^2 = {_fmt(total_sq, 3)}  -> RMS = {_fmt(bottleneck['rms'])} A")

    # Compact per-case feasibility table.
    print("All evaluated cases:")
    for case in best["cases"]:
        flags = []
        for conductor, data in case["conductors"].items():
            mark = "OK " if data["within_limit"] else "VIOL"
            flags.append(
                f"{conductor}:{mark} {_fmt(data['rms'])}/{_fmt(data['limit'])}"
            )
        print(
            f"  [{case['scenario_id']} / {case['state_id']}] "
            f"{'feasible' if case['feasible'] else 'INFEASIBLE'} | "
            + "  ".join(flags)
        )
    if report.get("alternatives"):
        print(f"Top alternatives: {len(report['alternatives'])} (full JSON report has details)")


def _load_placement(path: str) -> list[dict[str, Any]]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise PlacementError(f"cannot read placement file {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise PlacementError(f"invalid JSON in placement file {path}: {exc}") from exc
    if isinstance(data, dict) and "placement" in data:
        placement = data["placement"]
    else:
        placement = data
    if not isinstance(placement, list):
        raise PlacementError("placement file must contain a list or {'placement': [...]}")
    return placement


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cabinet_capacity",
        description="Offline three-phase cabinet capacity model with failover scenarios",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    solve = sub.add_parser("solve", help="search the maximum-device phase arrangement")
    solve.add_argument("input", help="path to the input JSON document")
    solve.add_argument("-o", "--output", help="write full JSON report to this path")
    solve.add_argument("--state", help="evaluate only this operating state id")
    solve.add_argument("--max-results", type=int, default=None, help="number of top arrangements kept")
    solve.add_argument("--node-limit", type=int, default=None, help="DFS node budget guard")
    solve.add_argument(
        "--allow-same-feed-pair",
        action="store_true",
        help="do not require the two sockets of a device to be on distinct feed groups",
    )
    solve.add_argument("--json", action="store_true", help="print the full JSON report to stdout")

    evaluate = sub.add_parser("evaluate", help="evaluate one explicit placement")
    evaluate.add_argument("input", help="path to the input JSON document")
    evaluate.add_argument("--placement", required=True, help="path to placement JSON")
    evaluate.add_argument("-o", "--output", help="write evaluation JSON to this path")
    evaluate.add_argument("--state", help="evaluate only this operating state id")
    evaluate.add_argument("--json", action="store_true", help="print JSON even with -o absent (default)")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "solve":
            document = load_input(args.input)
            result = find_best_arrangement(
                document,
                state_id=args.state,
                require_cross_feed=False if args.allow_same_feed_pair else None,
                max_results=args.max_results,
                node_limit=args.node_limit,
            )
            report = result.to_dict()
            if args.output:
                _write_json(args.output, report)
                if not args.json:
                    _print_solve_summary(report)
                    print(f"\nFull JSON report written to {args.output}")
                else:
                    _write_json(None, report)
            else:
                if args.json:
                    _write_json(None, report)
                else:
                    _print_solve_summary(report)
                    print("\nUse -o report.json to save the full machine-readable report.")
            return 0 if result.best is not None and not result.truncated else 1

        if args.command == "evaluate":
            model = build_model(load_input(args.input))
            placement = _load_placement(args.placement)
            evaluation = evaluate_placement(model, placement, state_id=args.state)
            payload = evaluation.to_dict()
            if args.output:
                _write_json(args.output, payload)
                print(
                    f"Evaluation feasible={payload['feasible']} "
                    f"bottleneck={payload['bottleneck']['conductor'] if payload['bottleneck'] else None}"
                )
                print(f"JSON written to {args.output}")
            else:
                _write_json(None, payload)
            return 0 if evaluation.feasible else 1

    except (ModelError, PlacementError, json.JSONDecodeError, ValueError) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    parser.error(f"unknown command {args.command!r}")  # pragma: no cover
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
