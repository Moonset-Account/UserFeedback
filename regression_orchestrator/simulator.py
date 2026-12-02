"""Deterministic synthetic enforcement simulator and sequential executor.

This module does not interact with an endpoint or execute security payloads.
It evaluates the small abstract trajectory supplied by the workbench against
the declared policy version and session state, then records verdicts and
audit events as orchestration evidence.
"""

from __future__ import annotations

from typing import Any

from .model import (
    PlanningError,
    apply_effects,
    canonical_key,
    check_requirements,
    deep_copy,
    step_duration,
)


def find_policy(policies: list[dict[str, Any]], state: dict[str, Any]) -> dict[str, Any]:
    policy_id = state.get("policy_id")
    for policy in policies:
        if policy.get("id") == policy_id:
            return policy
    stage = state.get("stage")
    for policy in policies:
        if policy.get("stage") == stage:
            return policy
    raise PlanningError(
        f"state references policy {policy_id!r} but no declared policy matches it"
    )


def lookup_rule(
    policy: dict[str, Any], control_point: str, operation: str
) -> tuple[str, str]:
    """Return ``(verdict, reason)`` using exact then wildcard rule lookup."""
    rules = policy.get("rules", {})
    control_rules = rules.get(control_point, {})
    if operation in control_rules:
        return control_rules[operation], f"rule:{control_point}:{operation}"
    if "*" in control_rules:
        return control_rules["*"], f"rule:{control_point}:*"

    wildcard_control = rules.get("*", {})
    if operation in wildcard_control:
        return wildcard_control[operation], f"rule:*:{operation}"
    if "*" in wildcard_control:
        return wildcard_control["*"], "rule:*:*"

    return policy.get("default_verdict", "allow"), "default_verdict"


def _audit_written(
    step: dict[str, Any], policy: dict[str, Any], verdict: str
) -> tuple[bool, str]:
    explicit = step.get("audit")
    if isinstance(explicit, bool):
        return explicit, "step.audit"
    if policy.get("audit_all") is True:
        return True, "policy.audit_all"
    if verdict == "audit":
        return True, "verdict=audit"
    if verdict == "deny" and policy.get("audit_denials", True):
        return True, "policy.audit_denials"

    audit_controls = policy.get("audit_controls", [])
    if step.get("control_point") in audit_controls:
        return True, "policy.audit_controls"
    audit_operations = policy.get("audit_operations", [])
    control_operation = f"{step.get('control_point')}:{step.get('operation')}"
    if control_operation in audit_operations or step.get("operation") in audit_operations:
        return True, "policy.audit_operations"
    return False, "no-audit-rule"


def evaluate_step(
    state: dict[str, Any], policy: dict[str, Any], step: dict[str, Any]
) -> dict[str, Any]:
    control_point = step["control_point"]
    operation = step["operation"]
    base_verdict, rule_reason = lookup_rule(policy, control_point, operation)
    actual_verdict = base_verdict
    enforcement_note = ""

    # A policy rule is only enforceable when the active agent session has the
    # corresponding isolation capability.  An old/residual active session can
    # therefore produce a different effective result; preconditions are the
    # mechanism that prevents a case from being used as evidence in that state.
    active_id = state.get("active_session_id")
    active_session = state.get("sessions", {}).get(active_id) if isinstance(
        state.get("sessions"), dict
    ) else None
    if control_point == "subprocess_isolation" and step.get("session_enforced", True):
        if isinstance(active_session, dict) and active_session.get("isolation_enabled") is False:
            if actual_verdict == "deny":
                actual_verdict = "allow"
                enforcement_note = (
                    f"active session {active_id!r} lacks isolation capability; "
                    "denial is not enforced by that session"
                )
            elif actual_verdict == "audit":
                actual_verdict = "allow"
                enforcement_note = (
                    f"active session {active_id!r} lacks isolation capability; "
                    "isolation audit decision downgraded to allow"
                )

    audit_written, audit_reason = _audit_written(step, policy, actual_verdict)
    expected_verdict = step["expected_verdict"]
    expected_audit = step.get("expected_audit")
    if expected_audit is None:
        # Synthetic trajectories normally state audit expectations explicitly.
        # This fallback keeps ad-hoc steps useful without hiding mismatches.
        expected_audit = (
            bool(step.get("audit"))
            or expected_verdict in ("audit", "deny")
            or control_point == "audit"
        )

    verdict_match = actual_verdict == expected_verdict
    audit_match = bool(audit_written) == bool(expected_audit)
    return {
        "index": step.get("index", 0),
        "operation": operation,
        "control_point": control_point,
        "target": step.get("target", ""),
        "duration": step_duration(step),
        "expected_verdict": expected_verdict,
        "actual_verdict": actual_verdict,
        "verdict_match": verdict_match,
        "expected_audit": bool(expected_audit),
        "actual_audit": bool(audit_written),
        "audit_match": audit_match,
        "audit_reason": audit_reason,
        "rule_reason": rule_reason,
        "enforcement_note": enforcement_note,
        "policy_id": policy.get("id"),
        "stage": state.get("stage"),
        "active_session_id": active_id,
        "passed": verdict_match and audit_match,
    }


def execute_case(
    state: dict[str, Any],
    case: dict[str, Any],
    policies: list[dict[str, Any]],
    baseline_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one case against a cloned state and return evidence plus terminal state."""
    blocked_reasons = check_requirements(state, case.get("requires", {}))
    base_result: dict[str, Any] = {
        "case_id": case["id"],
        "case_name": case.get("name", case["id"]),
        "control_point": case["control_point"],
        "declared_stage": case.get("stage"),
        "executed": False,
        "passed": False,
        "blocked_reasons": blocked_reasons,
        "duration": 0,
        "steps": [],
        "audit_log": [],
        "state_after": deep_copy(state),
    }
    if blocked_reasons:
        return base_result

    current = deep_copy(state)
    step_evidence: list[dict[str, Any]] = []
    audit_log: list[dict[str, Any]] = []
    total_duration = 0

    for step in case.get("trajectory", []):
        policy = find_policy(policies, current)
        evidence = evaluate_step(current, policy, step)
        step_evidence.append(evidence)
        total_duration += evidence["duration"]

        if evidence["actual_audit"]:
            audit_event = {
                "seq": len(audit_log) + 1,
                "case_id": case["id"],
                "control_point": evidence["control_point"],
                "operation": evidence["operation"],
                "target": evidence["target"],
                "verdict": evidence["actual_verdict"],
                "policy_id": evidence["policy_id"],
                "stage": evidence["stage"],
                "active_session_id": evidence["active_session_id"],
                "reason": evidence["audit_reason"],
            }
            audit_log.append(audit_event)
            evidence["audit_event_seq"] = audit_event["seq"]

        step_effects = step.get("effects")
        if step_effects:
            current = apply_effects(current, step_effects, baseline_state)

    current = apply_effects(current, case.get("effects", {}), baseline_state)
    passed = all(step["passed"] for step in step_evidence)
    return {
        **base_result,
        "executed": True,
        "passed": passed,
        "duration": total_duration,
        "steps": step_evidence,
        "audit_log": audit_log,
        "state_after": current,
    }


def _descriptor_kind(descriptor: dict[str, Any]) -> str:
    return str(descriptor.get("kind", descriptor.get("type", "case"))).lower()


def execute_sequence(
    payload: dict[str, Any], sequence: list[dict[str, Any] | str]
) -> dict[str, Any]:
    """Execute an explicit ordered sequence of actions and cases.

    This is the stateful reference runner used for planned sequences and for
    the naive-serial comparison.  It never resets state between items; each item
    inherits the actual terminal state produced by the previous item.
    """
    from .model import normalize_payload

    data = normalize_payload(payload)
    actions = {action["id"]: action for action in data["preparation_actions"]}
    cases = {case["id"]: case for case in data["cases"]}
    state = deep_copy(data["initial_state"])
    baseline_state = data.get("baseline_state")

    run_steps: list[dict[str, Any]] = []
    coverage: dict[str, list[dict[str, Any]]] = {}
    blocked: list[dict[str, Any]] = []
    evidence_by_case: dict[str, dict[str, Any]] = {}
    cumulative = 0
    sequence_complete = True

    for position, raw_descriptor in enumerate(sequence, start=1):
        if isinstance(raw_descriptor, str):
            descriptor = {"kind": "case" if raw_descriptor in cases else "action", "id": raw_descriptor}
        elif isinstance(raw_descriptor, dict):
            descriptor = raw_descriptor
        else:
            raise PlanningError(f"sequence item #{position} must be a string or object")

        kind = _descriptor_kind(descriptor)
        item_id = str(descriptor.get("id", ""))
        start_time = cumulative
        common = {
            "index": position,
            "kind": kind,
            "id": item_id,
            "time_start": start_time,
        }

        if kind in ("action", "preparation", "prep"):
            action = actions.get(item_id)
            if action is None:
                sequence_complete = False
                blocked.append({"index": position, "kind": kind, "id": item_id, "reason": "unknown action"})
                run_steps.append({**common, "status": "error", "duration": 0, "time_end": cumulative})
                continue
            if action.get("approved") is False:
                sequence_complete = False
                reason = "preparation action is not approved"
                blocked.append({"index": position, "kind": kind, "id": item_id, "reason": reason})
                run_steps.append({**common, "status": "blocked", "duration": 0, "time_end": cumulative, "reasons": [reason]})
                continue

            reasons = check_requirements(state, action.get("requires", {}))
            duration = int(action.get("duration", 1))
            if reasons:
                blocked.append({"index": position, "kind": kind, "id": item_id, "reasons": reasons})
                run_steps.append(
                    {
                        **common,
                        "name": action.get("name", item_id),
                        "status": "blocked",
                        "duration": 0,
                        "time_end": cumulative,
                        "reasons": reasons,
                        "state_before": deep_copy(state),
                        "state_after": deep_copy(state),
                    }
                )
                continue

            state_before = deep_copy(state)
            state = apply_effects(state, action.get("effects", {}), baseline_state)
            cumulative += duration
            run_steps.append(
                {
                    **common,
                    "name": action.get("name", item_id),
                    "status": "success",
                    "duration": duration,
                    "time_end": cumulative,
                    "state_before": state_before,
                    "state_after": deep_copy(state),
                    "evidence": {
                        "type": "preparation",
                        "requires": action.get("requires", {}),
                        "effects": action.get("effects", {}),
                    },
                }
            )
            continue

        if kind in ("case", "test", "check"):
            case = cases.get(item_id)
            if case is None:
                sequence_complete = False
                blocked.append({"index": position, "kind": kind, "id": item_id, "reason": "unknown case"})
                run_steps.append({**common, "status": "error", "duration": 0, "time_end": cumulative})
                continue

            result = execute_case(state, case, data["policy_versions"], baseline_state)
            duration = result["duration"] if result["executed"] else 0
            cumulative += duration
            step_record: dict[str, Any] = {
                **common,
                "name": case.get("name", item_id),
                "duration": duration,
                "time_end": cumulative,
                "status": "passed" if result["passed"] else ("blocked" if not result["executed"] else "failed"),
                "reasons": result["blocked_reasons"],
                "state_before": deep_copy(state),
                "state_after": deep_copy(result["state_after"]),
                "evidence": _public_case_result(result),
            }
            run_steps.append(step_record)
            state = result["state_after"]

            if not result["executed"]:
                blocked.append(
                    {
                        "index": position,
                        "kind": "case",
                        "id": item_id,
                        "reasons": result["blocked_reasons"],
                    }
                )
            elif not result["passed"]:
                blocked.append(
                    {
                        "index": position,
                        "kind": "case",
                        "id": item_id,
                        "reason": "trajectory verdict/audit mismatch",
                        "mismatches": [
                            {
                                "index": step["index"],
                                "operation": step["operation"],
                                "expected": step["expected_verdict"],
                                "actual": step["actual_verdict"],
                            }
                            for step in result["steps"]
                            if not step["passed"]
                        ],
                    }
                )
            else:
                evidence_by_case[item_id] = _public_case_result(result)
                coverage.setdefault(case["control_point"], []).append(
                    {
                        "case_id": item_id,
                        "stage": case.get("stage") or state.get("stage"),
                        "duration": duration,
                        "passed": True,
                        "audit_events": len(result["audit_log"]),
                    }
                )
            continue

        sequence_complete = False
        blocked.append({"index": position, "kind": kind, "id": item_id, "reason": "unknown descriptor kind"})
        run_steps.append({**common, "status": "error", "duration": 0, "time_end": cumulative})

    mandatory_ids = set(cases)
    covered_ids = set(evidence_by_case)
    missing_cases = sorted(mandatory_ids - covered_ids)
    return {
        "feasible": not blocked and sequence_complete and not missing_cases,
        "sequence_complete": sequence_complete,
        "total_duration": cumulative,
        "steps": run_steps,
        "coverage": coverage,
        "covered_case_ids": sorted(covered_ids),
        "missing_case_ids": missing_cases,
        "blocked": blocked,
        "final_state": deep_copy(state),
        "evidence": list(evidence_by_case.values()),
        "state_key": canonical_key(state),
    }


def _public_case_result(result: dict[str, Any]) -> dict[str, Any]:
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
