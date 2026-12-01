"""输入数据模型: 虚构角色、有向亲属边与合成背景片段。

约定
----
* 图最多包含九名角色 (题面硬限制)。
* 边是有向的, ``source`` 指向 ``target``, 例如 parent -> child。
* ``family_key`` 表示家庭相等关系: 同一键的角色属于同一匿名家庭;
  发布时只保留"哪些顶点的家庭相等", 不保留真实键本身。
* ``name`` 只是内部演示标签, 不进入发布特征, 也不参与片段匹配;
  两个不同顶点即使同名也绝不允许被当成同一个人 (匹配恒为一对一)。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

MAX_PEOPLE = 9
MIN_AGE = 0
MAX_AGE = 150


@dataclass(frozen=True)
class Person:
    """一名虚构角色。

    Attributes:
        person_id: 内部唯一标识。
        age: 真实整数年龄, 必须在 [MIN_AGE, MAX_AGE]。
        family_key: 家庭键, 相等即同家庭; None 表示不归属任何命名家庭。
        name: 内部演示名, 不发布、不参与匹配。
    """

    person_id: str
    age: int
    family_key: Optional[str] = None
    name: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.person_id, str) or not self.person_id:
            raise ValueError("person_id 必须是非空字符串")
        if not isinstance(self.age, int) or isinstance(self.age, bool):
            raise ValueError("age 必须是整数")
        if not (MIN_AGE <= self.age <= MAX_AGE):
            raise ValueError(f"age 必须在 [{MIN_AGE}, {MAX_AGE}] 之间")
        if self.family_key is not None and not isinstance(self.family_key, str):
            raise ValueError("family_key 必须是字符串或 None")


@dataclass(frozen=True)
class KinEdge:
    """一条有向亲属边。

    Attributes:
        source: 起点 person_id。
        target: 终点 person_id。
        relation: 可选关系标签 (如 "parent"); None 表示未指明关系。
        consent_public: True 表示该亲属事实已获同意, 发布图中必须保持可见,
            即不允许被隐去, 也不允许只以"未知"出现。
    """

    source: str
    target: str
    relation: Optional[str] = None
    consent_public: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.source, str) or not self.source:
            raise ValueError("edge source 必须是非空字符串")
        if not isinstance(self.target, str) or not self.target:
            raise ValueError("edge target 必须是非空字符串")
        if self.source == self.target:
            raise ValueError("不允许自环边")


@dataclass(frozen=True)
class Role:
    """背景片段里的一个受保护角色。

    Attributes:
        role_id: 片段内角色标识。
        age_band: 观看者掌握的年龄区间 (闭区间, 含两端)。
        family_key: 片段内的家庭键; 同键角色必须映射到同一匿名家庭。
        required_candidates: k-匿名要求, 该角色至少要能映射到多少个不同
            顶点; None 或 0 表示该角色不受候选数约束。
    """

    role_id: str
    age_band: tuple[int, int]
    family_key: Optional[str] = None
    required_candidates: Optional[int] = None

    def __post_init__(self) -> None:
        if not isinstance(self.role_id, str) or not self.role_id:
            raise ValueError("role_id 必须是非空字符串")
        if (
            not isinstance(self.age_band, tuple)
            or len(self.age_band) != 2
            or not all(isinstance(x, int) and not isinstance(x, bool) for x in self.age_band)
        ):
            raise ValueError("age_band 必须是 (low, high) 整数二元组")
        low, high = self.age_band
        if low > high:
            raise ValueError("age_band 的下界不能大于上界")
        if self.required_candidates is not None:
            if (
                not isinstance(self.required_candidates, int)
                or isinstance(self.required_candidates, bool)
                or self.required_candidates < 0
            ):
                raise ValueError("required_candidates 必须是非负整数或 None")


@dataclass(frozen=True)
class Snippet:
    """一份合成背景片段。

    同一片段的所有角色共用同一次一对一映射; 不同片段分别评估, 互不共享
    映射。片段边表示背景声称存在的有向亲属事实。

    Attributes:
        snippet_id: 片段标识。
        roles: 片段角色列表。
        edges: 片段内有向边, 元素为 (source_role_id, target_role_id, relation)。
    """

    snippet_id: str
    roles: tuple[Role, ...]
    edges: tuple[tuple[str, str, Optional[str]], ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not isinstance(self.snippet_id, str) or not self.snippet_id:
            raise ValueError("snippet_id 必须是非空字符串")
        if not self.roles:
            raise ValueError("片段至少包含一个角色")
        role_ids = [r.role_id for r in self.roles]
        if len(set(role_ids)) != len(role_ids):
            raise ValueError("片段内 role_id 必须唯一")
        known = set(role_ids)
        for edge in self.edges:
            if len(edge) != 3:
                raise ValueError("片段边必须是 (source, target, relation) 三元组")
            src, dst, _ = edge
            if src not in known or dst not in known:
                raise ValueError("片段边的端点必须是片段内已声明的角色")
            if src == dst:
                raise ValueError("片段不允许自环边")

    def role(self, role_id: str) -> Role:
        for role in self.roles:
            if role.role_id == role_id:
                return role
        raise KeyError(role_id)


class FamilyGraph:
    """待发布的虚构家庭关系图 (不可变)。"""

    def __init__(self, people: list[Person] | tuple[Person, ...],
                 edges: list[KinEdge] | tuple[KinEdge, ...]) -> None:
        people = tuple(people)
        edges = tuple(edges)
        if not people:
            raise ValueError("图至少包含一名角色")
        if len(people) > MAX_PEOPLE:
            raise ValueError(f"图最多包含 {MAX_PEOPLE} 名角色")
        ids = [p.person_id for p in people]
        if len(set(ids)) != len(ids):
            raise ValueError("person_id 必须唯一")
        id_set = set(ids)
        seen_edges: set[tuple[str, str, Optional[str]]] = set()
        for edge in edges:
            if edge.source not in id_set or edge.target not in id_set:
                raise ValueError("边的端点必须是图中已声明的角色")
            key = (edge.source, edge.target, edge.relation)
            if key in seen_edges:
                raise ValueError(f"重复边: {key}")
            seen_edges.add(key)
        self._people = people
        self._edges = edges
        self._by_id = {p.person_id: p for p in people}

    @property
    def people(self) -> tuple[Person, ...]:
        return self._people

    @property
    def edges(self) -> tuple[KinEdge, ...]:
        return self._edges

    @property
    def person_ids(self) -> tuple[str, ...]:
        return tuple(p.person_id for p in self._people)

    def person(self, person_id: str) -> Person:
        return self._by_id[person_id]

    def __len__(self) -> int:
        return len(self._people)

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return f"FamilyGraph(people={len(self._people)}, edges={len(self._edges)})"
