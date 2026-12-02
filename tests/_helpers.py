"""测试辅助：加载合成数据集、构造固定三元组规则。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

from staticdir.builder import DirectoryEntry
from staticdir.hashing import TripartiteRule, make_tripartite_rule

_DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


@dataclass(frozen=True)
class Dataset:
    vertex_count: int
    entries: tuple[DirectoryEntry, ...]
    triples: tuple[tuple[int, int, int], ...]
    description: str

    @property
    def keys(self) -> tuple[bytes, ...]:
        return tuple(entry.key for entry in self.entries)


def load_dataset(name: str) -> Dataset:
    path = os.path.join(_DATA_DIR, name)
    with open(path, "rb") as fh:
        payload = json.loads(fh.read().decode("utf-8"))
    entries = tuple(
        DirectoryEntry(key=item["key"].encode("utf-8"), offset=item["offset"])
        for item in payload["entries"]
    )
    triples = tuple(tuple(item["triple"]) for item in payload["entries"])
    return Dataset(
        vertex_count=payload["vertex_count"],
        entries=entries,
        triples=triples,
        description=payload["description"],
    )


def dataset_rule(dataset: Dataset) -> TripartiteRule:
    """数据集内键走固定三元组；其他键用确定性哈希兜底（仍落在顶点空间内）。

    这样缺失键查询也能算出三个顶点，从而真正检验“槽中原键核对”防线。
    """
    positions = {entry.key: idx for idx, entry in enumerate(dataset.entries)}
    m = dataset.vertex_count
    fallback = make_tripartite_rule(m)

    def rule(key: bytes, seed: int) -> tuple[int, int, int]:
        idx = positions.get(key)
        if idx is not None:
            return dataset.triples[idx]
        return fallback(key, seed)

    rule.rule_id = -1  # type: ignore[attr-defined]
    return rule  # type: ignore[return-value]
