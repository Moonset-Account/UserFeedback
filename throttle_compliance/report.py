"""JSON serialization of :class:`~throttle_compliance.model.ComplianceReport`."""

from __future__ import annotations

import json
from typing import Any, Dict

from .model import ComplianceReport, QuotaWindow, StepResult


def _window(window: QuotaWindow | None) -> Any:
    if window is None:
        return None
    return {
        "rule_id": window.rule_id,
        "start_ns": window.start_ns,
        "end_ns": window.end_ns,
    }


def step_to_dict(step: StepResult) -> Dict[str, Any]:
    return {
        "event_id": step.event_id,
        "kind": step.kind.value,
        "party": step.party.value,
        "ts_ns": step.ts_ns,
        "state": step.state.value,
        "correlation_id": step.correlation_id,
        "paired_event_id": step.paired_event_id,
        "held": step.held,
        "quota_window": _window(step.quota_window),
        "window_event_ids": list(step.window_event_ids),
        "note": step.note,
    }


def report_to_dict(report: ComplianceReport) -> Dict[str, Any]:
    return {
        "compliant": report.is_compliant,
        "order": list(report.order),
        "steps": [step_to_dict(step) for step in report.steps],
        "orphan_request_ids": list(report.orphan_request_ids),
        "exhaustions": [
            {
                "trigger_event_id": ex.trigger_event_id,
                "party": ex.party.value,
                "quota_window": _window(ex.window),
                "event_ids": list(ex.event_ids),
            }
            for ex in report.exhaustions
        ],
        "findings": [
            {
                "code": f.code,
                "severity": f.severity,
                "event_id": f.event_id,
                "party": f.party.value,
                "detail": f.detail,
                "quota_window": _window(f.window),
                "event_ids": list(f.event_ids),
            }
            for f in report.findings
        ],
    }


def report_to_json(report: ComplianceReport, *, indent: int = 2) -> str:
    return json.dumps(report_to_dict(report), indent=indent, sort_keys=False)
