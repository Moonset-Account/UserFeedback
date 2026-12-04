"""字典 / JSON 形式的输入构造与结果序列化辅助。

只依赖标准库；调用方自行负责 ``json.loads`` / ``json.dumps``，
本模块不读取任何外部文件或网络数据。
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .model import (
    CompatibilityMatrix,
    InvalidProblemError,
    PlanResult,
    ReadWriteRequirement,
    ReleaseProblem,
    ReplicaSpec,
)


def _require_mapping(data: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(data, Mapping):
        raise InvalidProblemError(f"{label} 必须是对象/映射，得到 {type(data).__name__}")
    return data


def problem_from_dict(data: Mapping[str, Any]) -> ReleaseProblem:
    """从纯字典数据构造 :class:`ReleaseProblem`。

    期望结构（键名见 README）::

        {
          "replicas": [{"name", "initial_version", "upgrade_edges": [[a, b], ...]}],
          "compatibility": {"a,b": true, ...} 或 {["a", "b"]: ...},
          "requirement": {"min_group_size": 2, "required_replicas": [0]},
          "target_versions": [...],
          "emergency_versions": [...],
          "max_rollback_steps": 3,
        }
    """
    data = _require_mapping(data, "problem")

    raw_replicas = data.get("replicas")
    if not isinstance(raw_replicas, Sequence) or isinstance(raw_replicas, (str, bytes)):
        raise InvalidProblemError("replicas 必须是数组")
    replicas: list[ReplicaSpec] = []
    for raw in raw_replicas:
        raw = _require_mapping(raw, "replicas[]")
        edges_raw = raw.get("upgrade_edges", ())
        if not isinstance(edges_raw, Sequence) or isinstance(edges_raw, (str, bytes)):
            raise InvalidProblemError("upgrade_edges 必须是数组")
        edges: list[tuple[str, str]] = []
        for edge in edges_raw:
            if not isinstance(edge, Sequence) or isinstance(edge, (str, bytes)) or len(edge) != 2:
                raise InvalidProblemError("upgrade_edges 的每个元素必须是长度为 2 的数组")
            edges.append((str(edge[0]), str(edge[1])))
        replicas.append(
            ReplicaSpec(
                name=str(raw["name"]),
                initial_version=str(raw["initial_version"]),
                upgrade_edges=tuple(edges),
            )
        )

    raw_matrix = _require_mapping(data.get("compatibility", {}), "compatibility")
    matrix_entries: dict[tuple[str, str], bool] = {}
    for key, value in raw_matrix.items():
        if isinstance(key, str):
            parts = key.split(",")
            if len(parts) != 2:
                raise InvalidProblemError(
                    f"字符串矩阵键必须形如 'a,b'，得到 {key!r}"
                )
            pair = (parts[0].strip(), parts[1].strip())
        elif isinstance(key, Sequence) and not isinstance(key, (str, bytes)) and len(key) == 2:
            pair = (str(key[0]), str(key[1]))
        else:
            raise InvalidProblemError(f"无法解析的矩阵键 {key!r}")
        if not isinstance(value, bool):
            raise InvalidProblemError(f"矩阵 {pair} 的值必须是布尔值")
        matrix_entries[pair] = value
    matrix = CompatibilityMatrix(matrix_entries)

    raw_req = _require_mapping(data.get("requirement", {}), "requirement")
    min_size = raw_req.get("min_group_size", 1)
    required_raw = raw_req.get("required_replicas", ())
    if not isinstance(required_raw, Sequence) or isinstance(required_raw, (str, bytes)):
        raise InvalidProblemError("required_replicas 必须是数组")
    requirement = ReadWriteRequirement(
        min_group_size=int(min_size),
        required_replicas=frozenset(int(r) for r in required_raw),
    )

    n = len(replicas)
    target = tuple(str(v) for v in data["target_versions"])
    emergency = tuple(str(v) for v in data["emergency_versions"])
    if len(target) != n or len(emergency) != n:
        raise InvalidProblemError(f"版本组合长度必须等于副本数 {n}")

    return ReleaseProblem(
        replicas=tuple(replicas),
        matrix=matrix,
        requirement=requirement,
        target_versions=target,
        emergency_versions=emergency,
        max_rollback_steps=int(data["max_rollback_steps"]),
    )


def result_to_dict(result: PlanResult) -> dict[str, Any]:
    """把规划结果转成可直接 ``json.dumps`` 的纯字典。"""
    return result.to_dict()
