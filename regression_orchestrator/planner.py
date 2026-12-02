"""Exact stateful ordering planner.

The search is a Dijkstra shortest path over nodes
``(covered_case_bitmask, used_action_bitmask, canonical_environment_state)``.
Edges are either an approved preparation action or a mandatory case whose
declared preconditions are satisfied and whose synthetic trajectory passes.
Duration is the edge cost in integer time units.

Each declared preparation action is a scheduled approved operation and is used
at most once in a plan unless it explicitly sets ``"repeatable": true``.  With
at most twelve cases and a small synthetic action catalog this keeps the exact
state graph bounded and deterministic.
"""

from __future__ import annotations

import heapq
from typing import Any

from .model import (
    MAX_CASES,
    PlanningError,
    apply_effects,
    action_duration,
    canonical_key,
    check_requirements,
    deep_copy,
    normalize_payload,
    public_state,
    state_key,
)
from .simulator import execute_case, execute_sequence

Node = tuple[int, int, str]


def plan_regression(
    payload: dict[str, Any],
    *,
    time_horizon: int | None = None,
    max_expansions: int = 200_000,
) -> dict[str, Any]:
    """Find the minimum-duration legal sequence covering every declared case.

    Returns a JSON-serializable plan/report.  The returned ``sequence`` can be
    passed directly to :func:`regression_orchestrator.simulator.execute_sequence`
    to replay the same ordered transitions from the initial workbench.

    ``time_horizon`` optionally caps cumulative integer duration.  The input
    contract itself caps each trajectory at 20 integer steps and the number of
    cases at 12.
    """
    data = normalize_payload(payload)
    if len(data["cases"]) > MAX_CASES:
        raise PlanningError(f"at most {MAX_CASES} cases can be planned")
    if time_horizon is None:
        time_horizon = data.get("time_horizon")
    if time_horizon is not None and (
        not isinstance(time_horizon, int) or isinstance(time_horizon, bool) or time_horizon < 0
    ):
        raise PlanningError("time_horizon must be a non-negative integer or None")

    cases = data["cases"]
    actions = [action for action in data["preparation_actions"] if action.get("approved", True)]
    policies = data["policy_versions"]
    initial_state = deep_copy(data["initial_state"])
    baseline_state = data.get("baseline_state")

    n_cases = len(cases)
    n_actions = len(actions)
    goal_case_mask = (1 << n_cases) - 1
    start_key = state_key(initial_state)
    start_node: Node = (0, 0, start_key)

    distances: dict[Node, int] = {start_node: 0}
    parents: dict[Node, tuple[Node, dict[str, Any]]] = {}
    states: dict[str, dict[str, Any]] = {start_key: initial_state}

    # (cost, insertion sequence, node).  The insertion sequence makes tie
    # handling deterministic without affecting optimality.
    queue: list[tuple[int, int, Node]] = [(0, 0, start_node)]
    insertion_seq = 0
    expanded = 0
    generated_edges = 0
    diagnostic_events: dict[str, dict[str, Any]] = {}
    goal_node: Node | None = None

    while queue:
        cost, _push_seq, node = heapq.heappop(queue)
        if cost != distances.get(node):
            continue
        case_mask, action_mask, key = node
        state = states[key]
        expanded += 1
        if expanded > max_expansions:
            raise PlanningError(
                f"planner expansion limit {max_expansions} exceeded; reduce the synthetic "
                "workbench state space or increase max_expansions"
            )

        if case_mask == goal_case_mask:
            goal_node = node
            break

        # Preparation edges.  Named approved actions are scheduled once unless
        # marked repeatable; positive costs make any additional repeat use only
        # appear when its state transition is genuinely needed.
        for action_index, action in enumerate(actions):
            action_bit = 1 << action_index
            if action_mask & action_bit and not action.get("repeatable", False):
                continue
            reasons = check_requirements(state, action.get("requires", {}))
            if reasons:
                continue

            next_state = apply_effects(state, action.get("effects", {}), baseline_state)
            next_key = state_key(next_state)
            next_action_mask = action_mask | action_bit
            next_node: Node = (case_mask, next_action_mask, next_key)
            next_cost = cost + action_duration(action)
            generated_edges += 1
            if time_horizon is not None and next_cost > time_horizon:
                continue
            if next_cost < distances.get(next_node, float("inf")):
                distances[next_node] = next_cost
                states.setdefault(next_key, next_state)
                transition = {
                    "kind": "preparation",
                    "id": action["id"],
                    "name": action.get("name", action["id"]),
                    "duration": action_duration(action),
                    "before_key": key,
                    "after_key": next_key,
                    "state_after": next_state,
                }
                parents[next_node] = (node, transition)
                insertion_seq += 1
                heapq.heappush(queue, (next_cost, insertion_seq, next_node))

        # Case edges.  A case is a mandatory evidence unit; distinct scenario
        # cases for the same control point (upgrade/reconnect/rollback) are
        # separate bits and therefore cannot be accidentally deduplicated.
        for case_index, case in enumerate(cases):
            case_bit = 1 << case_index
            if case_mask & case_bit:
                continue

            reasons = check_requirements(state, case.get("requires", {}))
            if reasons:
                diagnostic_events[case["id"]] = {
                    "case_id": case["id"],
                    "status": "blocked_by_preconditions",
                    "reasons": reasons,
                    "state": public_state(state),
                }
                continue

            result = execute_case(state, case, policies, baseline_state)
            generated_edges += 1
            if not result["executed"]:
                diagnostic_events[case["id"]] = {
                    "case_id": case["id"],
                    "status": "not_executed",
                    "reasons": result["blocked_reasons"],
                    "state": public_state(state),
                }
                continue
            if not result["passed"]:
                diagnostic_events[case["id"]] = {
                    "case_id": case["id"],
                    "status": "trajectory_mismatch",
                    "mismatches": [
                        {
                            "index": step["index"],
                            "operation": step["operation"],
                            "expected_verdict": step["expected_verdict"],
                            "actual_verdict": step["actual_verdict"],
                            "verdict_match": step["verdict_match"],
                            "audit_match": step["audit_match"],
                        }
                        for step in result["steps"]
                        if not step["passed"]
                    ],
                    "state": public_state(state),
                }
                continue

            next_state = result["state_after"]
            next_key = state_key(next_state)
            next_node: Node = (case_mask | case_bit, action_mask, next_key)
            next_cost = cost + result["duration"]
            if time_horizon is not None and next_cost > time_horizon:
                continue
            if next_cost < distances.get(next_node, float("inf")):
                distances[next_node] = next_cost
                states.setdefault(next_key, next_state)
                transition = {
                    "kind": "case",
                    "id": case["id"],
                    "name": case.get("name", case["id"]),
                    "duration": result["duration"],
                    "before_key": key,
                    "after_key": next_key,
                    "state_after": next_state,
                    "evidence": _public_result(result),
                }
                parents[next_node] = (node, transition)
                insertion_seq += 1
                heapq.heappush(queue, (next_cost, insertion_seq, next_node))

    if goal_node is None:
        raise PlanningError(
            "no feasible ordered plan covers all cases"
            + (f" within time_horizon={time_horizon}" if time_horizon is not None else "")
            + "; diagnostics="
            + canonical_key(
                {
                    key: {k: v for k, v in event.items() if k != "state"}
                    for key, event in sorted(diagnostic_events.items())
                }
            )
        )

    chain: list[dict[str, Any]] = []
    current_node = goal_node
    while current_node != start_node:
        previous_node, transition = parents[current_node]
        chain.append(transition)
        current_node = previous_node
    chain.reverse()

    sequence_steps: list[dict[str, Any]] = []
    coverage: dict[str, list[dict[str, Any]]] = {}
    evidence: list[dict[str, Any]] = []
    case_order: list[str] = []
    preparation_order: list[str] = []
    elapsed = 0

    for position, transition in enumerate(chain, start=1):
        duration = int(transition["duration"])
        start_time = elapsed
        end_time = elapsed + duration
        elapsed = end_time
        before_state = states.get(transition["before_key"], {})
        step_record: dict[str, Any] = {
            "index": position,
            "kind": transition["kind"],
            "id": transition["id"],
            "name": transition["name"],
            "duration": duration,
            "time_start": start_time,
            "time_end": end_time,
            "state_before": public_state(before_state),
            "state_after": public_state(transition["state_after"]),
            "status": "success",
        }

        if transition["kind"] == "case":
            case = next(item for item in cases if item["id"] == transition["id"])
            result = transition["evidence"]
            step_record["evidence"] = result
            case_order.append(transition["id"])
            evidence.append(result)
            coverage.setdefault(case["control_point"], []).append(
                {
                    "case_id": case["id"],
                    "case_name": case.get("name", case["id"]),
                    "stage": case.get("stage")
                    or transition["state_after"].get("stage"),
                    "duration": duration,
                    "passed": True,
                    "time_end": end_time,
                    "audit_events": len(result.get("audit_log", [])),
                }
            )
        else:
            preparation_order.append(transition["id"])
            step_record["evidence"] = {
                "type": "preparation",
                "effects": next(
                    item["effects"]
                    for item in actions
                    if item["id"] == transition["id"]
                ),
            }

        sequence_steps.append(step_record)

    replay = execute_sequence(
        data,
        [{"kind": step["kind"], "id": step["id"]} for step in sequence_steps],
    )
    if not replay["feasible"]:
        raise PlanningError(
            "internal error: reconstructed plan failed replay: "
            + canonical_key(replay["blocked"])
        )

    return {
        "feasible": True,
        "optimal": True,
        "algorithm": "dijkstra-over-(covered_case_mask, used_action_mask, environment_state)",
        "objective": "minimum sum of integer operation durations",
        "action_reuse_policy": "non-repeatable preparation actions are scheduled at most once",
        "total_duration": elapsed,
        "time_unit": "integer_time_step",
        "time_horizon": time_horizon,
        "case_count": n_cases,
        "action_count": n_actions,
        "trajectory_step_limit": 20,
        "control_points": sorted(coverage),
        "coverage": coverage,
        "case_order": case_order,
        "preparation_order": preparation_order,
        "sequence": sequence_steps,
        "evidence": evidence,
        "replay_summary": {
            "feasible": replay["feasible"],
            "total_duration": replay["total_duration"],
            "covered_case_ids": replay["covered_case_ids"],
            "audit_event_count": sum(len(item.get("audit_log", [])) for item in evidence),
            "final_state": replay["final_state"],
        },
        "search_stats": {
            "expanded_nodes": expanded,
            "generated_edges": generated_edges,
            "reachable_nodes": len(distances),
            "goal_node": {
                "mask": goal_node[0],
                "case_mask": goal_node[0],
                "action_mask": goal_node[1],
                "state_key": goal_node[2],
            },
        },
        "warnings": [],
    }


def replay_plan(payload: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """Re-run a plan returned by :func:`plan_regression` from the initial state."""
    descriptors = [
        {"kind": step["kind"], "id": step["id"]}
        for step in plan.get("sequence", [])
    ]
    return execute_sequence(payload, descriptors)


def naive_case_serial(
    payload: dict[str, Any],
    case_order: list[str] | None = None,
) -> dict[str, Any]:
    """Run cases in a fixed list order with no planner-selected preparation.

    This is a deliberately simple baseline for comparison.  It inherits the
    actual shared state but never inserts actions or reorders cases.  It is
    useful for demonstrating why a manifest-order serial run can skip a state-
    dependent isolation recheck.
    """
    data = normalize_payload(payload)
    order = case_order or [case["id"] for case in data["cases"]]
    return execute_sequence(data, [{"kind": "case", "id": case_id} for case_id in order])


def fastest_order(payload: dict[str, Any]) -> list[str]:
    """Convenience wrapper returning the optimal interleaved item id sequence."""
    plan = plan_regression(payload)
    return [step["id"] for step in plan["sequence"]]


def _public_result(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_id": result["case_id"],
        "case_name": result["case_name"],
        "control_point": result["control_point"],
        "declared_stage": result["declared_stage"],
        "executed": result["executed"],
        "passed": result["passed"],
        "blocked_reasons": result["blocked_reasons"],
        "duration": result["duration"],
        "steps": result["steps"],
        "audit_log": result["audit_log"],
    }
