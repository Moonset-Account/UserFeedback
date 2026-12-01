"""Human-readable rendering of interpreter event traces."""

from __future__ import annotations

from typing import List

from .engine import RunResult


def render_trace(result: RunResult) -> str:
    """Render every event of ``result`` as compact, ordered text lines.

    The output is intended for debugging and documentation; tests assert on
    the structured ``events`` rather than on this exact formatting.
    """
    lines: List[str] = []
    for event in result.events:
        kind = event["type"]
        if kind == "step":
            frames = " > ".join(event["frame"])
            resources = _fmt_stack(event["resources"])
            lines.append(
                f"{event['step']:>4}. [{frames}] {event['instruction']}"
                f"  | stack: {resources}"
            )
        elif kind == "hook":
            lines.append(
                f"      hook {event['kind']}:{event['domain']}"
                f" (instance {event['instance']}) -> {event['outcome']}"
            )
        elif kind in ("enter", "exit"):
            reason = f", reason={event['reason']}" if "reason" in event else ""
            lines.append(
                f"      {kind} instance {event['instance']} ({event['domain']}){reason}"
            )
        elif kind == "capture":
            lines.append(
                f"      capture {event['continuation']}"
                f" ({'one-shot' if event['oneshot'] else 'multi'})"
                f" stack={event['stack']}"
            )
        elif kind == "jump":
            lines.append(
                f"      jump -> {event['continuation']}"
                f" ({'one-shot' if event['oneshot'] else 'multi'})"
                f" target_stack={event['target_stack']}"
            )
        elif kind == "branch":
            lines.append(
                f"      branch {event['decision']}"
                f" (remaining before={event['remaining_before']})"
            )
        elif kind == "error":
            lines.append(f"      ERROR [{event['kind']}] {event['message']}")
        else:  # pragma: no cover - defensive
            lines.append(f"      ? {event}")

    lines.append(
        f"done: ok={result.ok} steps={result.steps}"
        + (f" error={result.error!r}" if result.error else "")
    )
    lines.append(f"final stack: {_fmt_stack([_inst(i) for i in result.final_stack])}")
    return "\n".join(lines)


def _inst(instance) -> dict:
    return {"instance": instance.id, "domain": instance.domain}


def _fmt_stack(resources: List[dict]) -> str:
    if not resources:
        return "<empty>"
    return " < ".join(f"{r['domain']}#{r['instance']}" for r in resources)
