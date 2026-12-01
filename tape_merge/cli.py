"""Command-line interface: plan, replay, and verify.

Examples
--------
::

    python3 -m tape_merge plan  examples/basic.json
    python3 -m tape_merge plan  examples/basic.json --json
    python3 -m tape_merge replay examples/basic.json --out /tmp/replay
    python3 -m tape_merge replay examples/basic.json --out /tmp/replay --crash-at-write 3
    python3 -m tape_merge verify examples/basic.json

All output is local JSON/text; nothing is fetched or uploaded.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .fixture import load
from .planner import plan_merge
from .replay import replay_until_quiescent
from .verify import brute_force_best, validate_plan


def _build_plan(path: str):
    fixture = load(path)
    return fixture, plan_merge(
        fixture.segments,
        tape_count=fixture.tape_count,
        read_only=fixture.read_only,
    )


def _print_plan(plan) -> None:
    print("result: %s" % plan.result)
    print("detail: %s" % plan.detail)
    if plan.result != "ok":
        info = plan.infeasibility.as_dict() if plan.infeasibility else {}
        print("infeasibility: %s" % json.dumps(info, sort_keys=True))
        return
    print("result_tape: %s" % plan.result_tape)
    print("copy_bytes: %d  loads: %d  steps: %d"
          % (plan.copy_bytes, plan.load_count, plan.step_count))
    print("result_order (seq): %s" % [r.seq for r in plan.result_records])
    print("")
    print("pass  step  output(tape:pos uid)      inputs")
    for step in plan.steps:
        inputs = ", ".join("%d:%d %s" % (t, p, uid) for t, p, uid in step.inputs)
        print("%4d  %4d  %d:%d %-16s  %s"
              % (step.pass_index, step.index, step.output_tape,
                 step.output_position, step.output_uid, inputs))
    print("")
    print("final catalog:")
    for entry in plan.final_catalog:
        print("  tape %d pos %d uid %s bytes %d records %d keys [%r..%r]"
              % (entry.tape, entry.position, entry.uid, entry.size,
                 entry.count, entry.first_key, entry.last_key))


def cmd_plan(args) -> int:
    _fixture, plan = _build_plan(args.fixture)
    if args.json:
        json.dump(plan.as_dict(), sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        _print_plan(plan)
    return 0 if plan.result == "ok" else 2


def cmd_replay(args) -> int:
    _fixture, plan = _build_plan(args.fixture)
    if plan.result != "ok":
        print("cannot replay an infeasible plan: %s" % plan.detail, file=sys.stderr)
        return 2
    out = Path(args.out)
    faults = []
    if args.crash_at_write:
        faults.append({"crash_at_write": args.crash_at_write})
    if args.crash_after_fence:
        faults.append({"crash_after_fence": args.crash_after_fence})
    if args.crash_after_commit:
        faults.append({"crash_after_commit": args.crash_after_commit})
    result, log = replay_until_quiescent(plan, out, faults)
    payload = result.as_dict()
    payload["episodes"] = log
    expected = [r.seq for r in plan.result_records]
    payload["matches_plan"] = payload["result_seqs"] == expected
    json.dump(payload, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0 if payload["matches_plan"] and not payload["duplicate_seqs"] else 1


def cmd_verify(args) -> int:
    fixture, plan = _build_plan(args.fixture)
    report: dict = {"result": plan.result}
    if plan.result == "ok":
        validate_plan(plan)
        report["plan_valid"] = True
        best = brute_force_best(
            fixture.segments, fixture.tape_count, fixture.read_only
        )
        report["brute_force_best"] = None if best is None else list(best)
        report["plan_cost"] = list(plan.evaluation.as_tuple())
        report["optimal"] = best == plan.evaluation.as_tuple()
        if not report["optimal"]:
            report["error"] = "plan is not optimal"
    else:
        best = brute_force_best(
            fixture.segments, fixture.tape_count, fixture.read_only
        )
        report["brute_force_best"] = None if best is None else list(best)
        report["consistent"] = best is None
    json.dump(report, sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    ok = report.get("optimal", report.get("consistent", False))
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tape_merge", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_plan = sub.add_parser("plan", help="plan an optimal merge")
    p_plan.add_argument("fixture")
    p_plan.add_argument("--json", action="store_true")
    p_plan.set_defaults(func=cmd_plan)

    p_replay = sub.add_parser("replay", help="replay a plan, optionally with a crash")
    p_replay.add_argument("fixture")
    p_replay.add_argument("--out", required=True)
    p_replay.add_argument("--crash-at-write", type=int, default=None)
    p_replay.add_argument("--crash-after-fence", type=int, default=None)
    p_replay.add_argument("--crash-after-commit", type=int, default=None)
    p_replay.set_defaults(func=cmd_replay)

    p_verify = sub.add_parser("verify", help="validate and brute-force-check a plan")
    p_verify.add_argument("fixture")
    p_verify.set_defaults(func=cmd_verify)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
