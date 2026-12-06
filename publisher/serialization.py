"""JSON 输入/输出，便于把合成或外部构造的问题交给发布器。

JSON  schema（所有坐标为 ``[x, y]`` 整数）::

    {
      "floor": {"cells": [[x, y], ...]}   // 或 {"ascii": ["....", ...]}
      "actual": [2, 2],
      "candidates": [[2, 2], ...],
      "k": 5,
      "landmarks": [
        {"id": "L1", "name": "东门", "position": [4, 2],
         "sector_width_deg": 45, "error_cost": 1, "mute_cost": 10}
      ],
      "default_mute_cost": 0
    }

输出 :func:`solution_to_dict` 把“访客播报”与“审核员候选集”放在不同键下，
避免审核信息混入播报。
"""

from __future__ import annotations

import json
from fractions import Fraction
from pathlib import Path
from typing import Any

from .model import Floor, Landmark, Problem
from .solver import Solution


def json_number(value: Fraction) -> int | float | str:
    """Fraction → JSON 友好的数值：整数返回 int，否则返回 float；精确串另存。"""
    if value.denominator == 1:
        return value.numerator
    return float(value)


def _cell_list(cell: tuple[int, int]) -> list[int]:
    return [cell[0], cell[1]]


def problem_to_dict(problem: Problem) -> dict[str, Any]:
    return {
        "floor": {"cells": [_cell_list(c) for c in sorted(problem.floor.cells)]},
        "actual": _cell_list(problem.actual),
        "candidates": [_cell_list(c) for c in problem.candidates],
        "k": problem.k,
        "default_mute_cost": json_number(problem.default_mute_cost),
        "landmarks": [
            {
                "id": lm.id,
                "name": lm.name,
                "position": _cell_list(lm.position),
                "sector_width_deg": lm.sector_width_deg
                if isinstance(lm.sector_width_deg, (int, float, str))
                else str(lm.sector_width_deg),
                "error_cost": json_number(lm.error_cost),
                "mute_cost": json_number(lm.mute_cost) if lm.mute_cost is not None else None,
            }
            for lm in problem.landmarks
        ],
    }


def _floor_from_dict(data: dict[str, Any]) -> Floor:
    floor_data = data.get("floor")
    if floor_data is None:
        # 允许直接把可通行格列表放在顶层 "passable" / "cells"。
        cells = data.get("passable", data.get("cells"))
        if cells is None:
            raise ValueError("JSON 问题缺少 floor（需含 cells 或 ascii）")
        return Floor.from_cells((tuple(c) for c in cells))
    if isinstance(floor_data, list):
        return Floor.from_cells((tuple(c) for c in floor_data))
    if "ascii" in floor_data:
        return Floor.from_ascii(list(floor_data["ascii"]))
    if "cells" in floor_data:
        return Floor.from_cells((tuple(c) for c in floor_data["cells"]))
    raise ValueError(f"无法识别的 floor 表示：{floor_data!r}")


def _pick(d: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for key in keys:
        if key in d and d[key] is not None:
            return d[key]
    return default


def problem_from_dict(data: dict[str, Any], check_floor: bool = True) -> Problem:
    floor = _floor_from_dict(data)
    actual = tuple(data["actual"])
    candidates = [tuple(c) for c in data["candidates"]]
    k = int(data["k"])
    landmarks: list[Landmark] = []
    for ld in data["landmarks"]:
        width = _pick(ld, "sector_width_deg", "width_deg", "sector_width", default=45)
        landmarks.append(
            Landmark(
                id=str(ld["id"]),
                name=ld.get("name"),
                position=tuple(ld["position"]),
                sector_width_deg=width,
                error_cost=_pick(ld, "error_cost", "cost", default=1),
                mute_cost=ld.get("mute_cost"),
            )
        )
    return Problem(
        floor=floor,
        actual=actual,
        candidates=candidates,
        k=k,
        landmarks=landmarks,
        default_mute_cost=_pick(data, "default_mute_cost", "mute_cost_default", default=0),
        check_floor=check_floor,
    )


def load_problem(path: str | Path) -> Problem:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    return problem_from_dict(data)


def solution_to_dict(solution: Solution) -> dict[str, Any]:
    out: dict[str, Any] = {
        "feasible": solution.feasible,
        "k": solution.k,
        "candidate_count": solution.candidate_count,
        "anonymity_size": solution.anonymity_size,
        "total_plans": solution.total_plans,
        "examined_leaves": solution.examined_leaves,
        "note": solution.note,
    }
    if solution.plan is not None:
        out["cost"] = json_number(solution.plan.cost)
        out["cost_exact"] = str(solution.plan.cost)
        out["plan"] = {
            "pattern": list(solution.plan.pattern),
            "actions": [
                {
                    "landmark_id": a.landmark_id,
                    "choice": a.choice,
                    "sector": a.sector,
                    "cost": json_number(a.cost),
                }
                for a in solution.plan.actions
            ],
        }
    if solution.broadcast is not None:
        out["broadcast"] = {
            "sequence": list(solution.broadcast.sequence),
            "compact": solution.broadcast.compact,
            "visitor_message": solution.broadcast.visitor_message(),
        }
    # 审核员专用：与访客播报严格分离。
    out["auditor_only"] = {
        "candidates": [_cell_list(c) for c in solution.auditor],
        "size": len(solution.auditor),
        "warning": "本集合仅供审核员核对，不得放入访客播报。",
    }
    return out


def dump_solution(solution: Solution, path: str | Path) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(solution_to_dict(solution), fh, ensure_ascii=False, indent=2)
        fh.write("\n")
