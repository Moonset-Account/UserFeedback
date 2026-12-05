"""保全包 JSON 加载器（只处理本地合成数据，不做任何网络访问）。

支持的包结构::

    {
      "step_range": {"min": 0.08, "max": 0.12},
      "receipt": {
        "markers": [
          {"marker_id": "M0", "required": true},
          {"marker_id": "M1", "required": false}
        ],
        "constraints": [
          {"left": 0, "right": 1, "distance": 12.5}
        ]
      },
      "sessions": [
        {
          "session_id": "printer-A",
          "events": [
            {"line": 1, "steps": 100},
            {"line": 2, "steps": 250}
          ]
        }
      ]
    }

事件也可以用增量形式 ``"step_delta"`` 给出，加载器会沿打印顺序把增量
积分成累计步数（负增量即回退）；两种形式不能在同一会话内混用。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .model import (
    DistanceConstraint,
    Marker,
    PrintEvent,
    PrintSession,
    ReceiptEvidence,
)


def _require_mapping(obj: Any, context: str) -> dict:
    if not isinstance(obj, dict):
        raise ValueError(f"{context} 必须是 JSON 对象")
    return obj


def _load_evidence(raw: dict) -> ReceiptEvidence:
    receipt = _require_mapping(raw.get("receipt"), "receipt")
    raw_markers = receipt.get("markers")
    if not isinstance(raw_markers, list) or not raw_markers:
        raise ValueError("receipt.markers 必须是非空数组")

    markers: list[Marker] = []
    for item in raw_markers:
        item = _require_mapping(item, "marker")
        marker_id = item.get("marker_id")
        if not isinstance(marker_id, str) or not marker_id:
            raise ValueError("marker.marker_id 必须是非空字符串")
        required = item.get("required", True)
        if not isinstance(required, bool):
            raise ValueError("marker.required 必须是布尔值")
        markers.append(Marker(marker_id=marker_id, required=required))

    raw_constraints = receipt.get("constraints", [])
    if not isinstance(raw_constraints, list):
        raise ValueError("receipt.constraints 必须是数组")
    constraints: list[DistanceConstraint] = []
    for item in raw_constraints:
        item = _require_mapping(item, "constraint")
        constraints.append(
            DistanceConstraint(
                left=item["left"],
                right=item["right"],
                distance=item["distance"],
            )
        )

    step_range = _require_mapping(raw.get("step_range"), "step_range")
    return ReceiptEvidence(
        markers=tuple(markers),
        constraints=tuple(constraints),
        step_min=step_range["min"],
        step_max=step_range["max"],
    )


def _load_events(raw_session: dict, session_id: str) -> tuple[PrintEvent, ...]:
    raw_events = raw_session.get("events")
    if not isinstance(raw_events, list) or not raw_events:
        raise ValueError(f"会话 {session_id!r} 的 events 必须是非空数组")

    has_cumulative = any("steps" in item for item in raw_events)
    has_delta = any("step_delta" in item for item in raw_events)
    if has_cumulative and has_delta:
        raise ValueError(
            f"会话 {session_id!r} 不能同时使用 steps 与 step_delta"
        )

    events: list[PrintEvent] = []
    cumulative = 0
    for item in raw_events:
        item = _require_mapping(item, "event")
        line = item["line"]
        if has_delta:
            delta = item["step_delta"]
            if not isinstance(delta, int) or isinstance(delta, bool):
                raise ValueError("step_delta 必须是整数")
            cumulative += delta
            steps = cumulative
        else:
            steps = item["steps"]
        if not isinstance(steps, int) or isinstance(steps, bool):
            raise ValueError("累计步数 steps 必须是整数")
        events.append(PrintEvent(line=line, steps=steps))
    return tuple(events)


def _load_sessions(raw: dict) -> list[PrintSession]:
    raw_sessions = raw.get("sessions")
    if not isinstance(raw_sessions, list) or not raw_sessions:
        raise ValueError("sessions 必须是非空数组")
    sessions: list[PrintSession] = []
    seen_ids: set[str] = set()
    for item in raw_sessions:
        item = _require_mapping(item, "session")
        session_id = item.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("session.session_id 必须是非空字符串")
        if session_id in seen_ids:
            raise ValueError(f"session_id {session_id!r} 重复")
        seen_ids.add(session_id)
        sessions.append(
            PrintSession(
                session_id=session_id,
                events=_load_events(item, session_id),
            )
        )
    return sessions


def load_package(path: str | Path) -> tuple[ReceiptEvidence, list[PrintSession]]:
    """从本地 JSON 文件加载保全包，返回 ``(证据, 会话列表)``。"""
    path = Path(path)
    with path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    raw = _require_mapping(raw, "保全包根对象")
    return _load_evidence(raw), _load_sessions(raw)
