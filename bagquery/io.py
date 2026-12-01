"""JSON/字典形式的题面输入加载。

输入文件顶层结构::

    {
      "tables": [
        {
          "name": "L",
          "columns": ["k", "a"],
          "candidates": [[1, "x"], [2, "y"]],
          "max_multiplicities": [2, 1],   // 或统一写 "max_multiplicity": 2
          "nullable": ["a"],
          "unique_keys": [["k"]]
        }
      ],
      "queries": {
        "q1": { "op": "project", "columns": ["a"], "child": {...} },
        "q2": { ... }
      }
    }

也接受 ``"left_query"/"right_query"`` 或 ``"query_left"/"query_right"``
等键名。只使用标准库。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from bagquery.ast import QueryNode, query_from_dict
from bagquery.errors import SpecError
from bagquery.model import QueryDomain, TableSpec


def spec_from_dict(data: dict[str, Any]) -> TableSpec:
    """把一张表的字典描述转成 :class:`TableSpec`。"""
    if not isinstance(data, dict):
        raise SpecError(f"表描述必须是字典，得到 {type(data)!r}")
    name = data.get("name") or data.get("table")
    if not isinstance(name, str) or not name:
        raise SpecError(f"表描述缺少 name: {data!r}")

    columns = data.get("columns")
    if not isinstance(columns, list) or not all(isinstance(c, str) for c in columns):
        raise SpecError(f"表 {name!r} 的 columns 必须是字符串列表")

    raw_candidates = data.get("candidates", data.get("tuples"))
    if not isinstance(raw_candidates, list) or not raw_candidates:
        raise SpecError(f"表 {name!r} 需要非空 candidates 列表")
    candidates = tuple(tuple(row) for row in raw_candidates)

    if "max_multiplicities" in data and data["max_multiplicities"] is not None:
        caps = tuple(data["max_multiplicities"])
        if len(caps) != len(candidates):
            raise SpecError(
                f"表 {name!r} max_multiplicities 长度与 candidates 不一致"
            )
    elif "max_multiplicity" in data and data["max_multiplicity"] is not None:
        cap = data["max_multiplicity"]
        caps = (cap,) * len(candidates)
    else:
        caps = (1,) * len(candidates)

    nullable = frozenset(data.get("nullable", ()) or ())
    raw_keys = data.get("unique_keys", data.get("unique_constraints", ()) or ())
    unique_keys = tuple(tuple(key) for key in raw_keys)

    return TableSpec(
        name=name,
        columns=tuple(columns),
        candidates=candidates,
        caps=caps,
        nullable=nullable,
        unique_keys=unique_keys,
    )


def _extract_queries(data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    queries = data.get("queries")
    if isinstance(queries, dict):
        q1 = queries.get("q1") or queries.get("left") or queries.get("first")
        q2 = queries.get("q2") or queries.get("right") or queries.get("second")
    else:
        q1 = data.get("q1") or data.get("query_left") or data.get("left_query")
        q2 = data.get("q2") or data.get("query_right") or data.get("right_query")
    if not isinstance(q1, dict) or not isinstance(q2, dict):
        raise SpecError(
            "输入缺少两棵查询树：需要 queries.q1/queries.q2 或 "
            "q1/q2、query_left/query_right 等键"
        )
    return q1, q2


def problem_from_dict(
    data: dict[str, Any],
) -> tuple[QueryDomain, QueryNode, QueryNode]:
    """从完整题面字典构造 ``(domain, q1, q2)``。"""
    raw_tables = data.get("tables")
    if not isinstance(raw_tables, list) or not raw_tables:
        raise SpecError("题面缺少非空 tables 列表")
    domain = QueryDomain(tuple(spec_from_dict(table) for table in raw_tables))
    q1_dict, q2_dict = _extract_queries(data)
    q1 = query_from_dict(q1_dict, domain)
    q2 = query_from_dict(q2_dict, domain)
    return domain, q1, q2


def load_problem(path: str | Path) -> tuple[QueryDomain, QueryNode, QueryNode]:
    """读取 JSON 题面文件并构造 ``(domain, q1, q2)``。"""
    path = Path(path)
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    return problem_from_dict(data)
