"""JSON 输入/输出与字典构造。

题目 JSON  schema（所有字段名均提供常见别名，方便对接不同采集端）::

    {
      "codewords": [
        {"id": 1, "symbols": 3, "deadline": 5, "max_erasures": 1}
      ],
      "availability": {"0": ["A"], "1": ["A", "B"]},
      "windows": [
        {"id": "w1", "line": "A", "start": 1, "end": 2}
      ],
      "groups": [
        {"id": "g1", "windows": ["w1"]}
      ]
    }

窗口也可用 ``{"start": 1, "length": 2}``（length 为时隙数，闭区间终点
= start + length - 1）。组也可直接写成 ``["w1", "w2"]``；若完全省略
``groups``，则每个窗口单独构成一个可能场景（单窗口组）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .model import (
    Codeword,
    ErasureWindow,
    Problem,
    SolveResult,
    WindowGroup,
)


def _first(d: dict[str, Any], keys: tuple[str, ...], default: Any = None) -> Any:
    for key in keys:
        if key in d and d[key] is not None:
            return d[key]
    return default


def _parse_window(raw: dict[str, Any], index: int) -> ErasureWindow:
    wid = _first(raw, ("id", "window_id", "name"), default=f"w{index + 1}")
    line = _first(raw, ("line", "link", "channel"))
    if line is None:
        raise ValueError(f"第 {index + 1} 个窗口缺少 line 字段: {raw!r}")
    start = _first(raw, ("start", "from", "begin", "start_slot"))
    if start is None:
        raise ValueError(f"窗口 {wid} 缺少 start 字段")
    start = int(start)
    end_raw = _first(raw, ("end", "stop", "end_slot", "to"))
    length_raw = _first(raw, ("length", "len", "duration"))
    if end_raw is not None:
        end = int(end_raw)
    elif length_raw is not None:
        end = start + int(length_raw) - 1
    else:
        raise ValueError(f"窗口 {wid} 必须提供 end 或 length")
    return ErasureWindow(line=str(line), start=start, end=end, id=str(wid))


def problem_from_dict(data: dict[str, Any]) -> Problem:
    """从普通字典构造 :class:`Problem`（会触发完整校验）。"""

    if not isinstance(data, dict):
        raise ValueError("题目根节点必须是 JSON 对象")

    raw_codewords = _first(data, ("codewords", "codeword", "codes"))
    if raw_codewords is None:
        raise ValueError("缺少 codewords 字段")
    if isinstance(raw_codewords, dict):
        raw_codewords = [raw_codewords]

    codewords: list[Codeword] = []
    for i, raw_cw in enumerate(raw_codewords):
        if not isinstance(raw_cw, dict):
            raise ValueError(f"第 {i + 1} 个码字必须是对象: {raw_cw!r}")
        cid = int(_first(raw_cw, ("id", "codeword_id", "index", "number"), default=i + 1))
        symbols = int(
            _first(raw_cw, ("symbols", "symbol_count", "n", "length", "size"))
        )
        deadline = int(
            _first(
                raw_cw,
                ("deadline", "latest_slot", "latest_arrival", "due", "max_slot"),
            )
        )
        max_erasures = int(
            _first(
                raw_cw,
                (
                    "max_erasures",
                    "erasure_limit",
                    "erasures",
                    "capacity",
                    "correctable",
                    "repair_capacity",
                    "t",
                ),
                default=0,
            )
        )
        codewords.append(
            Codeword(
                id=cid,
                symbols=symbols,
                deadline=deadline,
                max_erasures=max_erasures,
            )
        )
    # 按码字编号排序，保证字典序并列打破与输入顺序无关。
    codewords.sort(key=lambda c: c.id)

    raw_avail = _first(
        data, ("availability", "lines_per_slot", "slot_lines", "available_lines")
    )
    availability: dict[int, tuple[str, ...]] = {}
    if raw_avail is None:
        raise ValueError("缺少 availability 字段（各时隙可用线路）")
    if isinstance(raw_avail, dict):
        items = raw_avail.items()
    elif isinstance(raw_avail, list):
        # 也接受 [{"slot": 0, "lines": ["A"]}, ...] 形式。
        items = (
            (str(item["slot"]), item.get("lines", item.get("line", [])))
            for item in raw_avail
        )
    else:
        raise ValueError("availability 必须是对象或列表")
    for slot_key, lines_value in items:
        slot = int(slot_key)
        if isinstance(lines_value, str):
            lines = [lines_value]
        elif isinstance(lines_value, (list, tuple)):
            lines = [str(x) for x in lines_value]
        else:
            lines = [str(lines_value)]
        deduped = tuple(dict.fromkeys(lines))
        if slot in availability:
            availability[slot] = tuple(dict.fromkeys(availability[slot] + deduped))
        else:
            availability[slot] = deduped

    windows: list[ErasureWindow] = []
    raw_windows = _first(data, ("windows", "erasure_windows", "erasure")) or []
    for i, raw_w in enumerate(raw_windows):
        if isinstance(raw_w, ErasureWindow):
            windows.append(raw_w)
        elif isinstance(raw_w, dict):
            windows.append(_parse_window(raw_w, i))
        else:
            raise ValueError(f"第 {i + 1} 个窗口格式非法: {raw_w!r}")

    window_ids = {w.id for w in windows if w.id is not None}
    groups: list[WindowGroup] = []
    raw_groups = _first(data, ("groups", "window_groups", "scenarios"))
    if raw_groups is None:
        raw_groups = []
    if isinstance(raw_groups, dict):
        raw_groups = [raw_groups]

    for gi, raw_g in enumerate(raw_groups):
        inline_windows: list[dict[str, Any]] = []
        if isinstance(raw_g, dict):
            gid = str(_first(raw_g, ("id", "group_id", "name"), default=f"g{gi + 1}"))
            members = _first(raw_g, ("windows", "window_ids", "members", "ids")) or []
        else:
            gid = f"g{gi + 1}"
            members = raw_g
        wids: list[str] = []
        for member in members:
            if isinstance(member, dict):
                # 组内联窗口：补一个唯一 id 并登记到全局窗口表。
                inline = _parse_window(member, len(windows) + len(inline_windows))
                if inline.id in window_ids:
                    inline = ErasureWindow(
                        line=inline.line,
                        start=inline.start,
                        end=inline.end,
                        id=f"{inline.id}__g{gi + 1}",
                    )
                windows.append(inline)
                window_ids.add(inline.id)  # type: ignore[arg-type]
                inline_windows.append(member)
                wids.append(inline.id)  # type: ignore[arg-type]
            elif isinstance(member, ErasureWindow):
                windows.append(member)
                window_ids.add(member.id)  # type: ignore[arg-type]
                wids.append(member.id)  # type: ignore[arg-type]
            else:
                wids.append(str(member))
        groups.append(WindowGroup(id=gid, windows=tuple(wids)))

    if not groups:
        # 未显式给出窗口组：每个窗口各自是一个可能同时发生的场景。
        for w in windows:
            groups.append(WindowGroup(id=f"group:{w.id}", windows=(w.id,)))  # type: ignore[arg-type]

    return Problem(
        codewords=tuple(codewords),
        availability=availability,
        windows=tuple(windows),
        groups=tuple(groups),
    )


def load_problem(path: str | Path) -> Problem:
    """从 JSON 文件读取题目。"""

    p = Path(path)
    with p.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    return problem_from_dict(data)


def result_to_dict(result: SolveResult) -> dict[str, Any]:
    """把求解结果序列化为可 JSON 化的字典（供 ``--json`` / 外部集成）。"""

    problem = result.problem
    out: dict[str, Any] = {
        "feasible": result.feasible,
        "total_symbols": problem.total_symbols,
        "states_explored": result.states_explored,
        "horizon_slots_tried": list(result.horizon_slots_tried),
    }
    if not result.feasible or result.schedule is None or result.report is None:
        out["schedule"] = None
        out["report"] = None
        return out

    schedule = result.schedule
    out["finish_slot"] = schedule.last_slot
    out["first_slot"] = schedule.first_slot
    out["span"] = schedule.span
    out["used_slots"] = list(schedule.used_slots)
    out["codeword_order"] = list(schedule.word)
    out["schedule"] = [
        {
            "order": i,
            "codeword": p.codeword_id,
            "symbol_index": p.symbol_index,
            "slot": p.slot,
            "line": p.line,
        }
        for i, p in enumerate(schedule.placements, start=1)
    ]
    out["report"] = [
        {
            "codeword": rep.codeword_id,
            "symbols": rep.symbols,
            "max_erasures": rep.max_erasures,
            "worst_erasures": rep.worst_erasures,
            "recoverable": rep.recoverable,
            "worst_groups": [
                {
                    "group": hit.group_id,
                    "erased_symbol_indices": list(hit.erased_symbol_indices),
                    "erased_count": hit.erased_count,
                    "covering_windows": list(hit.covering_window_ids),
                    "window_details": [
                        {
                            "id": w.id,
                            "line": w.line,
                            "start": w.start,
                            "end": w.end,
                        }
                        for wid in hit.covering_window_ids
                        if (w := problem.window_by_id.get(wid)) is not None
                    ],
                }
                for hit in rep.worst_hits
            ],
        }
        for rep in result.report.codeword_reports
    ]
    out["all_recoverable"] = result.report.all_recoverable
    return out
