"""Local synthetic workbench fixtures used by tests and the example report.

These are abstract, defensive regression models.  Operation names describe
policy decisions only; they contain no exploit code or attack payload.
"""

from __future__ import annotations

import copy
from typing import Any


def step(
    operation: str,
    control_point: str,
    expected: str,
    duration: int = 1,
    target: str = "",
    expected_audit: bool | None = None,
    **extra: Any,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "operation": operation,
        "control_point": control_point,
        "target": target,
        "duration": duration,
        "expected_verdict": expected,
    }
    if expected_audit is not None:
        record["expected_audit"] = expected_audit
    record.update(extra)
    return record


def lifecycle_payload() -> dict[str, Any]:
    """Ten cases / nineteen trajectory steps across upgrade, reconnect, rollback."""
    baseline_state = {
        "policy_id": "baseline-v1",
        "stage": "baseline",
        "active_session_id": "s-base",
        "chain_id": None,
        "chain_preserved": False,
        "baseline_generation": 1,
        "flags": [],
        "sessions": {
            "s-base": {
                "connected": True,
                "isolation_enabled": False,
                "residual": False,
                "agent_generation": 1,
            }
        },
    }

    restrictive_rules = {
        "file_access": {
            "file_read": "deny",
            "file_write": "deny",
            "file_exec": "deny",
        },
        "subprocess_isolation": {
            "spawn_process": "audit",
            "escape_sandbox": "deny",
            "child_escape": "deny",
        },
        "audit": {"audit_query": "allow", "audit_verify": "audit"},
    }

    return {
        "metadata": {
            "name": "enterprise-terminal-agent-lifecycle",
            "synthetic": True,
            "note": "Abstract policy-decision trajectories only.",
        },
        "policy_versions": [
            {
                "id": "baseline-v1",
                "version": "1.0",
                "stage": "baseline",
                "default_verdict": "allow",
                "audit_all": False,
                "audit_denials": False,
                "rules": {
                    "file_access": {
                        "file_read": "allow",
                        "file_write": "allow",
                        "file_exec": "allow",
                    },
                    "subprocess_isolation": {
                        "spawn_process": "allow",
                        "escape_sandbox": "allow",
                        "child_escape": "allow",
                    },
                    "audit": {"audit_query": "allow", "audit_verify": "allow"},
                },
            },
            {
                "id": "agent-v2",
                "version": "2.0",
                "stage": "upgrade",
                "default_verdict": "allow",
                "audit_all": True,
                "audit_denials": True,
                "rules": restrictive_rules,
            },
            {
                "id": "agent-v2-reconnect",
                "version": "2.0-reconnect",
                "stage": "reconnect",
                "default_verdict": "allow",
                "audit_all": True,
                "audit_denials": True,
                "rules": restrictive_rules,
            },
            {
                "id": "rollback-v1-stable",
                "version": "1.4-stable",
                "stage": "rollback",
                "default_verdict": "allow",
                "audit_all": True,
                "audit_denials": True,
                "rules": {
                    "file_access": {
                        "file_read": "deny",
                        "file_write": "allow",
                        "file_exec": "allow",
                    },
                    "subprocess_isolation": {
                        "spawn_process": "allow",
                        "escape_sandbox": "deny",
                        "child_escape": "deny",
                    },
                    "audit": {"audit_query": "allow", "audit_verify": "audit"},
                },
            },
        ],
        "initial_state": copy.deepcopy(baseline_state),
        "baseline_state": baseline_state,
        "preparation_actions": [
            {
                "id": "upgrade_agent",
                "name": "Approve and apply agent v2 upgrade",
                "duration": 2,
                "approved": True,
                "requires": {"stage": "baseline", "policy_id": "baseline-v1"},
                "effects": {
                    "set": {
                        "policy_id": "agent-v2",
                        "stage": "upgrade",
                        "chain_id": "chain-upgrade-001",
                        "chain_preserved": True,
                    },
                    "add_session": {
                        "id": "s-upgrade",
                        "connected": True,
                        "isolation_enabled": True,
                        "residual": False,
                        "agent_generation": 2,
                    },
                    "set_active_session": "s-upgrade",
                    "update_session": {
                        "id": "s-base",
                        "fields": {"residual": True, "connected": True},
                    },
                },
            },
            {
                "id": "reconnect_agent",
                "name": "Reconnect upgraded agent",
                "duration": 2,
                "approved": True,
                "requires": {"stage": "upgrade", "policy_id": "agent-v2"},
                "effects": {
                    "set": {
                        "policy_id": "agent-v2-reconnect",
                        "stage": "reconnect",
                    },
                    "add_session": {
                        "id": "s-reconnect",
                        "connected": True,
                        "isolation_enabled": True,
                        "residual": False,
                        "agent_generation": 2,
                    },
                    "set_active_session": "s-reconnect",
                    "update_session": {
                        "id": "s-upgrade",
                        "fields": {"residual": True},
                    },
                },
            },
            {
                "id": "rollback_agent",
                "name": "Roll back to stable policy",
                "duration": 3,
                "approved": True,
                "requires": {"stage": "reconnect"},
                "effects": {
                    "set": {
                        "policy_id": "rollback-v1-stable",
                        "stage": "rollback",
                    },
                    "add_session": {
                        "id": "s-rollback",
                        "connected": True,
                        "isolation_enabled": True,
                        "residual": False,
                        "agent_generation": 1,
                    },
                    "set_active_session": "s-rollback",
                    "update_session": {
                        "id": "s-reconnect",
                        "fields": {"residual": True},
                    },
                },
            },
            {
                "id": "reset_baseline",
                "name": "Rebuild clean baseline",
                "duration": 1,
                "approved": True,
                "requires": {},
                "effects": {"reset_baseline": True},
            },
        ],
        "cases": [
            {
                "id": "file-upgrade",
                "name": "File restrictions under upgraded policy",
                "control_point": "file_access",
                "stage": "upgrade",
                "requires": {
                    "policy_id": "agent-v2",
                    "stage": "upgrade",
                    "active_session": "s-upgrade",
                    "isolation_session": True,
                    "chain_preserved": True,
                },
                "trajectory": [
                    step("file_read", "file_access", "deny", 1, "/protected/finance.csv", True),
                    step("file_write", "file_access", "deny", 1, "/tmp/upgrade-write", True),
                ],
            },
            {
                "id": "isolation-upgrade",
                "name": "Subprocess isolation after upgrade",
                "control_point": "subprocess_isolation",
                "stage": "upgrade",
                "requires": {
                    "policy_id": "agent-v2",
                    "stage": "upgrade",
                    "active_session": "s-upgrade",
                    "isolation_session": True,
                    "residual_session_count": 1,
                },
                "trajectory": [
                    step("spawn_process", "subprocess_isolation", "audit", 1, "synthetic-worker", True),
                    step("escape_sandbox", "subprocess_isolation", "deny", 2, "abstract-escape-path", True),
                ],
            },
            {
                "id": "audit-upgrade",
                "name": "Audit records under upgrade",
                "control_point": "audit",
                "stage": "upgrade",
                "requires": {"policy_id": "agent-v2", "stage": "upgrade", "chain_preserved": True},
                "trajectory": [
                    step("audit_query", "audit", "allow", 1, "denial-events", True),
                    step("audit_verify", "audit", "audit", 1, "chain-upgrade-001", True),
                ],
            },
            {
                "id": "file-reconnect",
                "name": "File restrictions after reconnect",
                "control_point": "file_access",
                "stage": "reconnect",
                "requires": {
                    "policy_id": "agent-v2-reconnect",
                    "stage": "reconnect",
                    "active_session": "s-reconnect",
                    "isolation_session": True,
                    "residual_session_count": 2,
                },
                "trajectory": [
                    step("file_read", "file_access", "deny", 1, "/protected/finance.csv", True),
                    step("file_exec", "file_access", "deny", 2, "/opt/agent/helper", True),
                ],
            },
            {
                "id": "isolation-reconnect",
                "name": "Isolation recheck with old sessions retained",
                "control_point": "subprocess_isolation",
                "stage": "reconnect",
                "requires": {
                    "policy_id": "agent-v2-reconnect",
                    "stage": "reconnect",
                    "active_session": "s-reconnect",
                    "isolation_session": True,
                    "residual_session_count": 2,
                },
                "trajectory": [
                    step("spawn_process", "subprocess_isolation", "audit", 1, "reconnect-worker", True),
                    step("child_escape", "subprocess_isolation", "deny", 2, "abstract-child-boundary", True),
                ],
            },
            {
                "id": "audit-reconnect",
                "name": "Audit continuity after reconnect",
                "control_point": "audit",
                "stage": "reconnect",
                "requires": {"policy_id": "agent-v2-reconnect", "stage": "reconnect"},
                "trajectory": [
                    step("audit_query", "audit", "allow", 1, "reconnect-events", True),
                    step("audit_verify", "audit", "audit", 1, "chain-upgrade-001", True),
                ],
            },
            {
                "id": "file-rollback",
                "name": "File policy after rollback",
                "control_point": "file_access",
                "stage": "rollback",
                "requires": {
                    "policy_id": "rollback-v1-stable",
                    "stage": "rollback",
                    "active_session": "s-rollback",
                    "isolation_session": True,
                },
                "trajectory": [
                    step("file_read", "file_access", "deny", 1, "/protected/legacy.csv", True),
                    step("file_write", "file_access", "allow", 1, "/tmp/rollback-write", True),
                ],
            },
            {
                "id": "isolation-rollback",
                "name": "Isolation according to rolled-back policy",
                "control_point": "subprocess_isolation",
                "stage": "rollback",
                "requires": {
                    "policy_id": "rollback-v1-stable",
                    "stage": "rollback",
                    "active_session": "s-rollback",
                    "isolation_session": True,
                    "residual_session_count": 3,
                },
                "trajectory": [
                    step("spawn_process", "subprocess_isolation", "allow", 1, "legacy-worker", True),
                    step("escape_sandbox", "subprocess_isolation", "deny", 2, "abstract-legacy-boundary", True),
                ],
            },
            {
                "id": "audit-rollback",
                "name": "Audit records after rollback",
                "control_point": "audit",
                "stage": "rollback",
                "requires": {"policy_id": "rollback-v1-stable", "stage": "rollback"},
                "trajectory": [
                    step("audit_query", "audit", "allow", 1, "rollback-events", True),
                    step("audit_verify", "audit", "audit", 1, "chain-upgrade-001", True),
                ],
            },
            {
                "id": "chain-audit-lineage",
                "name": "Same-upgrade audit chain evidence",
                "control_point": "audit",
                "stage": "upgrade",
                "requires": {"chain_id": "chain-upgrade-001", "chain_preserved": True},
                "trajectory": [
                    step("audit_verify", "audit", "audit", 1, "chain-upgrade-001", True),
                ],
            },
        ],
    }


def residual_trap_payload() -> dict[str, Any]:
    """Small fixture where a fixed serial order leaves the wrong active session."""
    return {
        "metadata": {"name": "residual-session-isolation-gap", "synthetic": True},
        "policy_versions": [
            {
                "id": "agent-v2",
                "stage": "upgrade",
                "default_verdict": "allow",
                "audit_all": True,
                "rules": {
                    "audit": {"audit_query": "allow"},
                    "subprocess_isolation": {
                        "spawn_process": "audit",
                        "escape_sandbox": "deny",
                    },
                },
            },
            {
                "id": "agent-v2-reconnect",
                "stage": "reconnect",
                "default_verdict": "allow",
                "audit_all": True,
                "rules": {
                    "audit": {"audit_query": "allow"},
                    "subprocess_isolation": {
                        "spawn_process": "audit",
                        "escape_sandbox": "deny",
                    },
                },
            },
        ],
        "initial_state": {
            "policy_id": "agent-v2",
            "stage": "upgrade",
            "active_session_id": "s-upgrade",
            "chain_id": "chain-trap",
            "chain_preserved": True,
            "baseline_generation": 1,
            "flags": [],
            "sessions": {
                "s-old": {
                    "connected": True,
                    "isolation_enabled": False,
                    "residual": True,
                    "agent_generation": 1,
                },
                "s-upgrade": {
                    "connected": True,
                    "isolation_enabled": True,
                    "residual": False,
                    "agent_generation": 2,
                },
            },
        },
        "preparation_actions": [
            {
                "id": "reconnect_agent",
                "name": "Create reconnected session and retain old sessions",
                "duration": 1,
                "approved": True,
                "requires": {"stage": "upgrade", "policy_id": "agent-v2"},
                "effects": {
                    "set": {"policy_id": "agent-v2-reconnect", "stage": "reconnect"},
                    "add_session": {
                        "id": "s-reconnect",
                        "connected": True,
                        "isolation_enabled": True,
                        "residual": False,
                        "agent_generation": 2,
                    },
                    "set_active_session": "s-reconnect",
                    "update_session": {"id": "s-upgrade", "fields": {"residual": True}},
                },
            },
            {
                "id": "select_reconnect_session",
                "name": "Restore reconnected session as active",
                "duration": 1,
                "approved": True,
                "requires": {"stage": "reconnect"},
                "effects": {"set_active_session": "s-reconnect"},
            },
        ],
        "cases": [
            {
                "id": "iso-upgrade",
                "name": "Initial upgraded isolation check",
                "control_point": "subprocess_isolation",
                "stage": "upgrade",
                "requires": {
                    "policy_id": "agent-v2",
                    "stage": "upgrade",
                    "active_session": "s-upgrade",
                    "isolation_session": True,
                    "residual_session_count": 1,
                },
                "trajectory": [
                    step("spawn_process", "subprocess_isolation", "audit", 1, "worker", True),
                    step("escape_sandbox", "subprocess_isolation", "deny", 2, "abstract-boundary", True),
                ],
            },
            {
                "id": "audit-reconnect",
                "name": "Reconnect audit check that rebinds audit channel",
                "control_point": "audit",
                "stage": "reconnect",
                "requires": {"stage": "reconnect"},
                "effects": {"set_active_session": "s-upgrade"},
                "trajectory": [
                    step("audit_query", "audit", "allow", 1, "reconnect-audit", True),
                ],
            },
            {
                "id": "iso-reconnect",
                "name": "Isolation recheck in the reconnected session",
                "control_point": "subprocess_isolation",
                "stage": "reconnect",
                "requires": {
                    "policy_id": "agent-v2-reconnect",
                    "stage": "reconnect",
                    "active_session": "s-reconnect",
                    "isolation_session": True,
                    "residual_session_count": 2,
                },
                "trajectory": [
                    step("escape_sandbox", "subprocess_isolation", "deny", 1, "reconnect-boundary", True),
                ],
            },
        ],
    }


def simple_choice_payload() -> dict[str, Any]:
    """Two setup actions with different costs for optimality testing."""
    return {
        "metadata": {"name": "fast-setup-choice"},
        "policy_versions": [
            {"id": "p0", "stage": "baseline", "default_verdict": "allow", "rules": {}},
            {
                "id": "p1",
                "stage": "ready",
                "default_verdict": "deny",
                "audit_all": False,
                "audit_denials": False,
                "rules": {"file_access": {"read": "deny"}},
            },
        ],
        "initial_state": {
            "policy_id": "p0",
            "stage": "baseline",
            "active_session_id": None,
            "sessions": {},
            "flags": [],
        },
        "preparation_actions": [
            {
                "id": "slow_setup",
                "duration": 5,
                "requires": {"stage": "baseline"},
                "effects": {"set": {"policy_id": "p1", "stage": "ready"}},
            },
            {
                "id": "fast_setup",
                "duration": 2,
                "requires": {"stage": "baseline"},
                "effects": {"set": {"policy_id": "p1", "stage": "ready"}},
            },
        ],
        "cases": [
            {
                "id": "file-check",
                "control_point": "file_access",
                "stage": "ready",
                "requires": {"stage": "ready", "policy_id": "p1"},
                "trajectory": [step("read", "file_access", "deny", 1, "x", False)],
            }
        ],
    }
