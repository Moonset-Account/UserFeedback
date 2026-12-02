"""Data validation, state predicates and declarative effect handling.

The orchestrator is deliberately pure-Python and standard-library only.  All
workbench state is JSON-compatible so plans and evidence can be serialised.
"""

from __future__ import annotations

import copy
import json
from typing import Any

MAX_CASES = 12
MAX_TRAJECTORY_STEPS = 20
ALLOWED_VERDICTS = ("allow", "deny", "audit")


class OrchestratorError(Exception):
    """Base class for all orchestration errors."""


class InputValidationError(OrchestratorError):
    """Raised when a synthetic workbench payload violates the input contract."""


class PlanningError(OrchestratorError):
    """Raised when no legal ordered plan covers every mandatory case."""


def is_integer(value: Any) -> bool:
    """Return True for real JSON integers (booleans are not integers here)."""
    return isinstance(value, int) and not isinstance(value, bool)


def deep_copy(value: Any) -> Any:
    return copy.deepcopy(value)


def canonical_key(value: Any) -> str:
    """Canonical JSON key used for exact environment-state deduplication."""
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )


def state_key(state: dict[str, Any]) -> str:
    return canonical_key(state)


def step_duration(step: dict[str, Any], default: int = 1) -> int:
    value = step.get("duration", step.get("time_cost", default))
    if value is None:
        return default
    if not is_integer(value) or value < 0:
        raise InputValidationError(
            f"trajectory step {step.get('index', '?')} has invalid duration {value!r}"
        )
    return value


def action_duration(action: dict[str, Any]) -> int:
    value = action.get("duration", action.get("time_cost", 1))
    if value is None:
        return 1
    if not is_integer(value) or value < 0:
        raise InputValidationError(
            f"preparation action {action.get('id', '?')} has invalid duration {value!r}"
        )
    return value


def case_duration(case: dict[str, Any]) -> int:
    return sum(step_duration(step) for step in case.get("trajectory", []))


def _normalize_rules(policy: dict[str, Any], policy_id: str) -> dict[str, dict[str, str]]:
    raw_rules = policy.get("rules", policy.get("verdicts", {}))
    if raw_rules is None:
        raw_rules = {}
    if not isinstance(raw_rules, dict):
        raise InputValidationError(f"policy {policy_id!r} rules must be an object")

    normalized: dict[str, dict[str, str]] = {}
    for rule_key, rule_value in raw_rules.items():
        if isinstance(rule_value, dict):
            control = str(rule_key)
            bucket = normalized.setdefault(control, {})
            for operation, verdict in rule_value.items():
                verdict = _normalize_verdict(verdict, policy_id, f"{control}:{operation}")
                bucket[str(operation)] = verdict
            continue

        text = str(rule_key)
        if ":" in text:
            control, operation = text.split(":", 1)
            verdict = _normalize_verdict(rule_value, policy_id, text)
            normalized.setdefault(control, {})[operation] = verdict
        else:
            # A bare operation rule applies to every control.
            verdict = _normalize_verdict(rule_value, policy_id, text)
            normalized.setdefault("*", {})[text] = verdict
    return normalized


def _normalize_verdict(value: Any, policy_id: str, rule_name: str) -> str:
    verdict = str(value).strip().lower()
    if verdict not in ALLOWED_VERDICTS:
        raise InputValidationError(
            f"policy {policy_id!r} rule {rule_name!r} has unsupported verdict {value!r}; "
            f"expected one of {', '.join(ALLOWED_VERDICTS)}"
        )
    return verdict


def normalize_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and return a deep-copied, schema-normalised workbench payload."""
    if not isinstance(payload, dict):
        raise InputValidationError("payload must be a JSON object")

    data = deep_copy(payload)

    policies = data.get("policy_versions", data.get("policies"))
    if not isinstance(policies, list) or not policies:
        raise InputValidationError("payload.policy_versions must be a non-empty list")

    policy_ids: set[str] = set()
    normalized_policies: list[dict[str, Any]] = []
    for index, policy in enumerate(policies):
        if not isinstance(policy, dict):
            raise InputValidationError(f"policy #{index} must be an object")
        policy_id = str(policy.get("id") or policy.get("version") or "")
        if not policy_id:
            raise InputValidationError(f"policy #{index} is missing id")
        if policy_id in policy_ids:
            raise InputValidationError(f"duplicate policy id {policy_id!r}")
        policy_ids.add(policy_id)
        if not policy.get("stage"):
            raise InputValidationError(f"policy {policy_id!r} is missing stage")
        policy["id"] = policy_id
        policy["rules"] = _normalize_rules(policy, policy_id)
        policy.setdefault("default_verdict", "allow")
        if policy["default_verdict"] not in ALLOWED_VERDICTS:
            raise InputValidationError(f"policy {policy_id!r} default_verdict invalid")
        policy.setdefault("audit_all", False)
        policy.setdefault("audit_denials", True)
        normalized_policies.append(policy)
    data["policy_versions"] = normalized_policies

    initial = data.get("initial_state")
    if not isinstance(initial, dict):
        raise InputValidationError("payload.initial_state must be an object")
    initial.setdefault("policy_id", initial.get("policy"))
    if not initial.get("policy_id"):
        raise InputValidationError("initial_state.policy_id is required")
    if initial["policy_id"] not in policy_ids:
        raise InputValidationError(
            f"initial policy {initial['policy_id']!r} is not declared in policy_versions"
        )
    initial.setdefault("stage", "baseline")
    initial.setdefault("active_session_id", initial.get("active_session"))
    sessions = initial.setdefault("sessions", {})
    if not isinstance(sessions, dict):
        raise InputValidationError("initial_state.sessions must be an object keyed by session id")
    for session_id, session in sessions.items():
        if not isinstance(session, dict):
            raise InputValidationError(f"session {session_id!r} must be an object")
        session.setdefault("connected", True)
        session.setdefault("isolation_enabled", False)
        session.setdefault("residual", False)
    initial.setdefault("chain_preserved", bool(initial.get("chain_id")))
    initial.setdefault("baseline_generation", 1)
    initial.setdefault("flags", [])
    if not isinstance(initial["flags"], list):
        raise InputValidationError("initial_state.flags must be a list")

    baseline_state = data.get("baseline_state")
    if baseline_state is not None and not isinstance(baseline_state, dict):
        raise InputValidationError("payload.baseline_state must be an object when provided")

    actions = data.get("preparation_actions", data.get("actions", []))
    if not isinstance(actions, list):
        raise InputValidationError("preparation_actions must be a list")
    action_ids: set[str] = set()
    for index, action in enumerate(actions):
        if not isinstance(action, dict):
            raise InputValidationError(f"preparation action #{index} must be an object")
        action_id = str(action.get("id") or "")
        if not action_id:
            raise InputValidationError(f"preparation action #{index} is missing id")
        if action_id in action_ids:
            raise InputValidationError(f"duplicate preparation action id {action_id!r}")
        action_ids.add(action_id)
        action["id"] = action_id
        action.setdefault("name", action_id)
        action.setdefault("approved", True)
        action.setdefault("requires", {})
        action.setdefault("effects", {})
        if not isinstance(action["requires"], dict):
            raise InputValidationError(f"action {action_id!r} requires must be an object")
        if not isinstance(action["effects"], dict):
            raise InputValidationError(f"action {action_id!r} effects must be an object")
        action_duration(action)

    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        raise InputValidationError("payload.cases must be a non-empty list")
    if len(cases) > MAX_CASES:
        raise InputValidationError(f"at most {MAX_CASES} cases are supported, got {len(cases)}")

    case_ids: set[str] = set()
    for index, case in enumerate(cases):
        if not isinstance(case, dict):
            raise InputValidationError(f"case #{index} must be an object")
        case_id = str(case.get("id") or "")
        if not case_id:
            raise InputValidationError(f"case #{index} is missing id")
        if case_id in case_ids:
            raise InputValidationError(f"duplicate case id {case_id!r}")
        case_ids.add(case_id)
        case["id"] = case_id
        case.setdefault("name", case_id)
        control = case.get("control_point", case.get("control"))
        if not control:
            raise InputValidationError(f"case {case_id!r} is missing control_point")
        case["control_point"] = str(control)
        case.setdefault("stage", None)
        case.setdefault("requires", {})
        case.setdefault("effects", {})
        if not isinstance(case["requires"], dict):
            raise InputValidationError(f"case {case_id!r} requires must be an object")
        if not isinstance(case["effects"], dict):
            raise InputValidationError(f"case {case_id!r} effects must be an object")

        trajectory = case.get("trajectory", case.get("steps", []))
        if not isinstance(trajectory, list) or not trajectory:
            raise InputValidationError(f"case {case_id!r} has an empty or missing trajectory")
        if len(trajectory) > MAX_TRAJECTORY_STEPS:
            raise InputValidationError(
                f"case {case_id!r} has {len(trajectory)} trajectory steps; "
                f"at most {MAX_TRAJECTORY_STEPS} are supported"
            )

        normalized_steps: list[dict[str, Any]] = []
        for step_index, raw_step in enumerate(trajectory):
            if not isinstance(raw_step, dict):
                raise InputValidationError(f"case {case_id!r} step #{step_index} must be an object")
            step = deep_copy(raw_step)
            step["index"] = step_index
            operation = step.get("operation", step.get("op"))
            if not operation:
                raise InputValidationError(
                    f"case {case_id!r} step #{step_index} is missing operation"
                )
            step["operation"] = str(operation)
            step["control_point"] = str(
                step.get("control_point", step.get("control", case["control_point"]))
            )
            step.setdefault("target", "")
            step.setdefault("note", "")
            step_duration(step)
            expected = step.get("expected_verdict", step.get("expected", "allow"))
            step["expected_verdict"] = _normalize_verdict(
                expected, f"case {case_id}", f"step {step_index}"
            )
            if "expected_audit" in step and step["expected_audit"] is not None:
                if not isinstance(step["expected_audit"], bool):
                    raise InputValidationError(
                        f"case {case_id!r} step {step_index} expected_audit must be boolean"
                    )
            normalized_steps.append(step)
        case["trajectory"] = normalized_steps

    data.setdefault("metadata", {})
    return data


def get_path(state: dict[str, Any], path: str) -> Any:
    current: Any = state
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def _session_matches(session: Any, condition: dict[str, Any]) -> bool:
    if not isinstance(session, dict):
        return False
    for key, expected in condition.items():
        if key == "id":
            if str(session.get("id", "")) != str(expected):
                return False
        elif session.get(key) != expected:
            return False
    return True


def evaluate_condition(state: dict[str, Any], condition: dict[str, Any]) -> bool:
    """Evaluate one generic condition using ``path``/``op``/``value``."""
    if not isinstance(condition, dict):
        return False
    if "all" in condition:
        return all(evaluate_condition(state, item) for item in condition["all"])
    if "any" in condition:
        return any(evaluate_condition(state, item) for item in condition["any"])
    if "requires" in condition:
        return not check_requirements(state, condition["requires"])

    path = condition.get("path")
    if path is None:
        # Shorthand equality conditions such as {"stage": "upgrade"}.
        return not check_requirements(state, condition)

    actual = get_path(state, str(path))
    op = str(condition.get("op", "eq"))
    expected = condition.get("value")
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op == "gt":
        return isinstance(actual, (int, float)) and actual > expected
    if op == "gte":
        return isinstance(actual, (int, float)) and actual >= expected
    if op == "lt":
        return isinstance(actual, (int, float)) and actual < expected
    if op == "lte":
        return isinstance(actual, (int, float)) and actual <= expected
    if op == "in":
        return actual in expected
    if op == "not_in":
        return actual not in expected
    if op == "contains":
        return expected in actual if isinstance(actual, (list, str, dict)) else False
    if op == "truthy":
        return bool(actual) == bool(expected)
    raise InputValidationError(f"unsupported condition operator {op!r}")


def check_requirements(state: dict[str, Any], requires: dict[str, Any] | list[Any] | None) -> list[str]:
    """Return human-readable reasons for every unmet precondition.

    An empty list means the environment is ready.  The predicate vocabulary is
    intentionally small and maps directly to the synthetic workbench concepts:
    policy/stage/active session, residual session counts, isolation capability,
    upgrade-chain lineage and flags.
    """
    if requires is None:
        return []
    if isinstance(requires, list):
        reasons: list[str] = []
        for condition in requires:
            if not evaluate_condition(state, condition):
                reasons.append(f"generic condition not met: {canonical_key(condition)}")
        return reasons

    if not isinstance(requires, dict):
        raise InputValidationError("requirements must be an object or list")

    reasons = []
    sessions = state.get("sessions", {})
    active_id = state.get("active_session_id")
    active_session = sessions.get(active_id) if isinstance(sessions, dict) else None

    for key, expected in requires.items():
        if key in ("all", "any"):
            continue  # handled by evaluate_condition when used as a generic condition

        if key in ("policy", "policy_version"):
            if state.get("policy_id") != expected:
                reasons.append(
                    f"policy_id is {state.get('policy_id')!r}, required {expected!r}"
                )
        elif key == "stage":
            if state.get("stage") != expected:
                reasons.append(f"stage is {state.get('stage')!r}, required {expected!r}")
        elif key == "active_session":
            if active_id != expected:
                reasons.append(
                    f"active_session is {active_id!r}, required {expected!r}"
                )
        elif key == "session":
            if isinstance(expected, str):
                if expected not in sessions:
                    reasons.append(f"session {expected!r} does not exist")
            elif isinstance(expected, dict):
                sid = expected.get("id")
                session = sessions.get(sid) if sid else None
                if not _session_matches(session, expected):
                    reasons.append(f"session condition {canonical_key(expected)} not met")
            else:
                reasons.append("session requirement must be a session id or condition object")
        elif key == "sessions":
            if not isinstance(expected, list):
                reasons.append("sessions requirement must be a list")
            else:
                for item in expected:
                    if isinstance(item, str):
                        if item not in sessions:
                            reasons.append(f"session {item!r} does not exist")
                    elif isinstance(item, dict) and not _session_matches(
                        sessions.get(item.get("id")), item
                    ):
                        reasons.append(f"session condition {canonical_key(item)} not met")
        elif key == "residual_session_count":
            count = sum(
                1
                for session in sessions.values()
                if isinstance(session, dict) and session.get("residual") is True
            )
            if not is_integer(expected) or count < expected:
                reasons.append(f"residual_session_count is {count}, required >= {expected}")
        elif key == "connected_session_count":
            count = sum(
                1
                for session in sessions.values()
                if isinstance(session, dict) and session.get("connected") is True
            )
            if not is_integer(expected) or count < expected:
                reasons.append(f"connected_session_count is {count}, required >= {expected}")
        elif key == "isolation_session":
            if expected is not True:
                # Explicit false is unusual but supported as a negative predicate.
                if active_session and active_session.get("isolation_enabled") is True:
                    reasons.append("active session unexpectedly has isolation enabled")
            elif not isinstance(active_session, dict) or not active_session.get(
                "isolation_enabled", False
            ):
                reasons.append(
                    f"active session {active_id!r} has no enabled subprocess isolation"
                )
        elif key == "chain_preserved":
            if bool(state.get("chain_preserved", False)) != bool(expected):
                reasons.append(
                    f"chain_preserved is {bool(state.get('chain_preserved', False))}, "
                    f"required {bool(expected)}"
                )
        elif key == "chain_id":
            if state.get("chain_id") != expected:
                reasons.append(
                    f"chain_id is {state.get('chain_id')!r}, required {expected!r}"
                )
        elif key == "baseline_generation":
            if state.get("baseline_generation") != expected:
                reasons.append(
                    f"baseline_generation is {state.get('baseline_generation')!r}, "
                    f"required {expected!r}"
                )
        elif key == "flags_all":
            flags = set(state.get("flags", []))
            missing = [flag for flag in expected if flag not in flags]
            if missing:
                reasons.append(f"missing flags: {', '.join(map(str, missing))}")
        elif key == "flags_any":
            flags = set(state.get("flags", []))
            if not any(flag in flags for flag in expected):
                reasons.append(f"none of required flags are present: {', '.join(map(str, expected))}")
        elif key == "missing_flags":
            flags = set(state.get("flags", []))
            present = [flag for flag in expected if flag in flags]
            if present:
                reasons.append(f"unexpected flags present: {', '.join(map(str, present))}")
        elif key == "state_subset":
            for path, wanted in expected.items():
                if get_path(state, str(path)) != wanted:
                    reasons.append(
                        f"state {path} is {get_path(state, str(path))!r}, required {wanted!r}"
                    )
        else:
            actual = get_path(state, key)
            if actual != expected:
                reasons.append(f"state {key} is {actual!r}, required {expected!r}")

    if "all" in requires and not all(
        evaluate_condition(state, item) for item in requires["all"]
    ):
        reasons.append("all generic conditions are not satisfied")
    if "any" in requires and not any(
        evaluate_condition(state, item) for item in requires["any"]
    ):
        reasons.append("none of the alternative conditions are satisfied")

    return reasons


def apply_effects(
    state: dict[str, Any],
    effects: dict[str, Any] | None,
    baseline_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a new state after applying declarative preparation/case effects."""
    new_state = deep_copy(state)
    effects = effects or {}

    if effects.get("reset_baseline"):
        if baseline_state is not None:
            new_state = deep_copy(baseline_state)
        new_state.setdefault("sessions", {})
        new_state["baseline_generation"] = int(state.get("baseline_generation", 1)) + 1
        new_state["chain_preserved"] = False
        new_state["chain_id"] = None
        flags = set(new_state.get("flags", []))
        flags.add("baseline_rebuilt")
        new_state["flags"] = sorted(flags)

    if "replace_state" in effects:
        replacement = deep_copy(effects["replace_state"])
        if not isinstance(replacement, dict):
            raise InputValidationError("replace_state effect must be an object")
        new_state = replacement
        new_state.setdefault("sessions", {})

    if "set" in effects:
        if not isinstance(effects["set"], dict):
            raise InputValidationError("effect 'set' must be an object")
        for key, value in effects["set"].items():
            new_state[key] = deep_copy(value)

    for effect_key in ("add_session", "upsert_session"):
        session_effect = effects.get(effect_key)
        if session_effect is None:
            continue
        if not isinstance(session_effect, dict):
            raise InputValidationError(f"effect {effect_key!r} must be an object")
        session_id = session_effect.get("id") or session_effect.get("session_id")
        if not session_id:
            raise InputValidationError(f"effect {effect_key!r} requires id/session_id")
        session_data = {
            key: deep_copy(value)
            for key, value in session_effect.items()
            if key not in ("id", "session_id")
        }
        existing = new_state.setdefault("sessions", {}).get(str(session_id), {})
        if not isinstance(existing, dict):
            existing = {}
        existing.update(session_data)
        existing.setdefault("connected", True)
        existing.setdefault("isolation_enabled", False)
        existing.setdefault("residual", False)
        new_state.setdefault("sessions", {})[str(session_id)] = existing

    update_effect = effects.get("update_session")
    if update_effect is not None:
        if isinstance(update_effect, dict) and "id" not in update_effect and "session_id" not in update_effect:
            # Allow {"session_id": ..., "fields": {...}} or {"id": ..., "set": {...}}.
            pass
        if isinstance(update_effect, list):
            updates = update_effect
        else:
            updates = [update_effect]
        for item in updates:
            if not isinstance(item, dict):
                raise InputValidationError("update_session effect must be an object/list")
            session_id = item.get("id") or item.get("session_id")
            if not session_id:
                raise InputValidationError("update_session effect requires id/session_id")
            fields = item.get("fields", item.get("set", item))
            fields = {k: v for k, v in fields.items() if k not in ("id", "session_id", "fields", "set")}
            session = new_state.setdefault("sessions", {}).setdefault(str(session_id), {})
            if not isinstance(session, dict):
                session = {}
                new_state["sessions"][str(session_id)] = session
            session.update(deep_copy(fields))

    for effect_key in ("remove_session", "close_session"):
        target = effects.get(effect_key)
        if target is None:
            continue
        ids = target if isinstance(target, list) else [target]
        for session_id in ids:
            sid = str(session_id)
            if effect_key == "remove_session":
                new_state.setdefault("sessions", {}).pop(sid, None)
                if new_state.get("active_session_id") == sid:
                    new_state["active_session_id"] = None
            else:
                session = new_state.setdefault("sessions", {}).get(sid)
                if isinstance(session, dict):
                    session["connected"] = False

    if "set_active_session" in effects:
        new_state["active_session_id"] = effects["set_active_session"]

    for effect_key, flag_value in (("add_flags", True), ("remove_flags", False)):
        flags = set(new_state.get("flags", []))
        raw_flags = effects.get(effect_key)
        if raw_flags is None:
            continue
        if isinstance(raw_flags, str):
            raw_flags = [raw_flags]
        for flag in raw_flags:
            if flag_value:
                flags.add(str(flag))
            else:
                flags.discard(str(flag))
        new_state["flags"] = sorted(flags)

    if effects.get("invalidate_chain"):
        new_state["chain_preserved"] = False
        new_state["chain_id"] = None

    increments = effects.get("increment", {})
    if increments:
        if not isinstance(increments, dict):
            raise InputValidationError("effect 'increment' must be an object")
        for path, delta in increments.items():
            if not is_integer(delta):
                raise InputValidationError("increment values must be integers")
            current = get_path(new_state, str(path))
            new_value = (current if is_integer(current) else 0) + delta
            parts = str(path).split(".")
            cursor = new_state
            for part in parts[:-1]:
                cursor = cursor.setdefault(part, {})
            cursor[parts[-1]] = new_value

    return new_state


def public_state(state: dict[str, Any]) -> dict[str, Any]:
    """Return a JSON-safe copy suitable for reports."""
    return deep_copy(state)
