"""案件 JSON 的读写与 schema 校验。

输入文件 schema（版本 ``forensic-recipe-case/1.0``）::

    {
      "schema": "forensic-recipe-case/1.0",
      "bands": ["b1", "b2", ...],
      "tolerance": 1e-9,
      "relative_tolerance": 0.0,
      "range_max": 1.0,
      "recipe_limits": {"share_min": 1, "share_max": 5,
                         "max_colorants": 3, "min_colorants": 1},
      "calibration": {
        "gain_candidates": [1.0, 2.0],
        "dark_candidates": [0.0, 0.02]
      },
      "colorants": [{"id": "C1", "response": [....]}],
      "papers":    [{"id": "P1", "response": [....]}],
      "records": [
        {"id": "ink_A", "role": "unknown_ink", "scan_id": "S1",
         "paper_id": "P1", "reading": [...], "saturated_bands": []},
        {"id": "card_1", "role": "calibration_card", "scan_id": "S1",
         "paper_id": "P1", "reading": [...],
         "saturated_bands": [],
         "recipe": {"colorants": [{"id": "C1", "share": 2}]}}
      ],
      "query": {"ink_ids": ["ink_A", "ink_B"]}
    }
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .model import (
    CaseConfig,
    CaseData,
    Colorant,
    Paper,
    Recipe,
    Record,
    ROLE_CALIBRATION_CARD,
    ROLE_UNKNOWN_INK,
)

SCHEMA_NAME = "forensic-recipe-case/1.0"


class CaseFormatError(ValueError):
    """输入 JSON 不符合 schema 或物理约束时抛出。"""


def _as_float_list(value: Any, what: str) -> Tuple[float, ...]:
    if not isinstance(value, list) or not value:
        raise CaseFormatError(f"{what} must be a non-empty list of numbers")
    out: List[float] = []
    for i, x in enumerate(value):
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            raise CaseFormatError(f"{what}[{i}] must be a number, got {x!r}")
        out.append(float(x))
    return tuple(out)


def case_from_dict(data: Dict[str, Any], source_path: Optional[str] = None) -> CaseData:
    if not isinstance(data, dict):
        raise CaseFormatError("Top-level JSON value must be an object")

    schema = data.get("schema", SCHEMA_NAME)
    if schema != SCHEMA_NAME:
        raise CaseFormatError(
            f"Unsupported schema {schema!r}; expected {SCHEMA_NAME!r}"
        )

    bands = tuple(str(b) for b in data.get("bands", []))
    if not bands:
        raise CaseFormatError("bands must be a non-empty list")

    rl = data.get("recipe_limits", {}) or {}
    cfg = CaseConfig(
        bands=bands,
        tolerance=float(data.get("tolerance", 1e-9)),
        relative_tolerance=float(data.get("relative_tolerance", 0.0)),
        range_max=float(data.get("range_max", 1.0)),
        share_min=int(rl.get("share_min", 1)),
        share_max=int(rl.get("share_max", 5)),
        max_colorants=int(rl.get("max_colorants", 3)),
        min_colorants=int(rl.get("min_colorants", 1)),
    )

    cal = data.get("calibration") or {}
    gain_candidates = _as_float_list(cal.get("gain_candidates"), "calibration.gain_candidates")
    dark_candidates = _as_float_list(cal.get("dark_candidates"), "calibration.dark_candidates")

    colorants: Dict[str, Colorant] = {}
    for i, item in enumerate(data.get("colorants", [])):
        if not isinstance(item, dict) or "id" not in item or "response" not in item:
            raise CaseFormatError(f"colorants[{i}] must have id and response")
        cid = str(item["id"])
        if cid in colorants:
            raise CaseFormatError(f"Duplicate colorant id {cid!r}")
        colorants[cid] = Colorant(id=cid, response=_as_float_list(item["response"], f"colorant {cid!r} response"))

    papers: Dict[str, Paper] = {}
    for i, item in enumerate(data.get("papers", [])):
        if not isinstance(item, dict) or "id" not in item or "response" not in item:
            raise CaseFormatError(f"papers[{i}] must have id and response")
        pid = str(item["id"])
        if pid in papers:
            raise CaseFormatError(f"Duplicate paper id {pid!r}")
        papers[pid] = Paper(id=pid, response=_as_float_list(item["response"], f"paper {pid!r} response"))

    records: List[Record] = []
    for i, item in enumerate(data.get("records", [])):
        if not isinstance(item, dict):
            raise CaseFormatError(f"records[{i}] must be an object")
        try:
            rid = str(item["id"])
            role = str(item["role"])
            scan_id = str(item.get("scan_id", "S1"))
            paper_id = str(item["paper_id"])
            reading = _as_float_list(item["reading"], f"record {rid!r} reading")
            sat_raw = item.get("saturated_bands", []) or []
            saturated = tuple(int(b) for b in sat_raw)
            recipe = None
            if role == ROLE_CALIBRATION_CARD:
                if "recipe" not in item:
                    raise CaseFormatError(f"Card record {rid!r} requires 'recipe'")
                recipe = Recipe.from_dict(item["recipe"])
            elif role != ROLE_UNKNOWN_INK:
                raise CaseFormatError(
                    f"Record {rid!r} role must be {ROLE_UNKNOWN_INK!r} or {ROLE_CALIBRATION_CARD!r}"
                )
            records.append(
                Record(
                    id=rid,
                    role=role,
                    scan_id=scan_id,
                    paper_id=paper_id,
                    reading=reading,
                    saturated_bands=saturated,
                    recipe=recipe,
                    label=str(item.get("label", "")),
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise CaseFormatError(f"Invalid record at index {i}: {exc}") from exc

    query = data.get("query") or {}
    qids = query.get("ink_ids")
    query_ink_ids: Optional[Tuple[str, str]] = None
    if qids is not None:
        if not isinstance(qids, list) or len(qids) != 2:
            raise CaseFormatError("query.ink_ids must be a list of exactly two record ids")
        query_ink_ids = (str(qids[0]), str(qids[1]))

    case = CaseData(
        config=cfg,
        colorants=colorants,
        papers=papers,
        gain_candidates=gain_candidates,
        dark_candidates=dark_candidates,
        records=records,
        query_ink_ids=query_ink_ids,
        source_path=source_path,
    )
    case.validate()
    return case


def load_case(path: str | Path) -> CaseData:
    p = Path(path)
    try:
        with p.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except json.JSONDecodeError as exc:
        raise CaseFormatError(f"Invalid JSON in {p}: {exc}") from exc
    except OSError as exc:
        raise CaseFormatError(f"Cannot read case file {p}: {exc}") from exc
    return case_from_dict(data, source_path=str(p))


def case_to_dict(case: CaseData) -> Dict[str, Any]:
    return {
        "schema": SCHEMA_NAME,
        "bands": list(case.config.bands),
        "tolerance": case.config.tolerance,
        "relative_tolerance": case.config.relative_tolerance,
        "range_max": case.config.range_max,
        "recipe_limits": {
            "share_min": case.config.share_min,
            "share_max": case.config.share_max,
            "max_colorants": case.config.max_colorants,
            "min_colorants": case.config.min_colorants,
        },
        "calibration": {
            "gain_candidates": list(case.gain_candidates),
            "dark_candidates": list(case.dark_candidates),
        },
        "colorants": [
            {"id": c.id, "response": list(c.response)}
            for c in sorted(case.colorants.values(), key=lambda c: c.id)
        ],
        "papers": [
            {"id": p.id, "response": list(p.response)}
            for p in sorted(case.papers.values(), key=lambda p: p.id)
        ],
        "records": [
            {
                "id": r.id,
                "role": r.role,
                "scan_id": r.scan_id,
                "paper_id": r.paper_id,
                "reading": list(r.reading),
                "saturated_bands": list(r.saturated_bands),
                **({"recipe": r.recipe.to_dict()} if r.recipe is not None else {}),
                **({"label": r.label} if r.label else {}),
            }
            for r in case.records
        ],
        **({"query": {"ink_ids": list(case.query_ink_ids)}} if case.query_ink_ids else {}),
    }


def save_case(case: CaseData, path: str | Path, indent: int = 2) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as fh:
        json.dump(case_to_dict(case), fh, ensure_ascii=False, indent=indent)
        fh.write("\n")
    return p


def save_result(result: Any, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as fh:
        json.dump(result.to_dict(), fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return p
