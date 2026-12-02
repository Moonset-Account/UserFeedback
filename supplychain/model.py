"""审核输入模型：从字典数据构造并做完整校验。

输入字段约定（详见 README）：

- ``components``：组件版本及其候选使用条款（条款自带义务集合与互斥项）
- ``packages``：安装包及实际打包进去的文件（文件归属到组件版本）
- ``relationships``：组件版本间的 static_inclusion / dynamic_linking /
  separate_process 三种关系
- ``rule_table``：每种关系分别把哪些义务传递给上层
- ``conflicting_obligations``：在同一组件版本上不允许共存的义务对
- ``forbidden_obligations``：任何组件版本都不允许有效持有的义务
- ``notices``：义务 -> 随附声明（声明标识与文本）的映射
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

STATIC_INCLUSION = "static_inclusion"
DYNAMIC_LINKING = "dynamic_linking"
SEPARATE_PROCESS = "separate_process"
RELATION_TYPES = (STATIC_INCLUSION, DYNAMIC_LINKING, SEPARATE_PROCESS)


class ModelError(ValueError):
    """输入数据不合法（结构、引用、环等）。"""


@dataclass(frozen=True)
class Term:
    """一个组件版本上可择一选择的使用条款。"""

    term_id: str
    component: str
    version: str
    obligations: frozenset[str]
    incompatible_terms: frozenset[str]  # 全局 term 标识 component/version#term

    @property
    def global_id(self) -> str:
        return f"{self.component}/{self.version}#{self.term_id}"


@dataclass(frozen=True)
class ComponentVersion:
    component: str
    version: str
    terms: tuple[Term, ...]

    @property
    def key(self) -> tuple[str, str]:
        return self.component, self.version

    @property
    def global_name(self) -> str:
        return f"{self.component}/{self.version}"


@dataclass(frozen=True)
class PackagedFile:
    path: str
    component: str
    version: str
    package_id: str


@dataclass(frozen=True)
class Package:
    package_id: str
    files: tuple[PackagedFile, ...]


@dataclass(frozen=True)
class Relationship:
    """上层 ``upper`` 以 ``relation`` 方式使用下层 ``lower``。"""

    relation: str
    upper: tuple[str, str]
    lower: tuple[str, str]


@dataclass(frozen=True)
class RuleTable:
    """关系 -> 该关系会传递的义务集合。"""

    propagation: dict[str, frozenset[str]]

    def propagates(self, relation: str, obligation: str) -> bool:
        return obligation in self.propagation.get(relation, frozenset())


@dataclass
class AuditModel:
    components: dict[tuple[str, str], ComponentVersion]
    packages: dict[str, Package]
    relationships: tuple[Relationship, ...]
    rule_table: RuleTable
    conflicting_obligations: tuple[frozenset[str], ...]
    forbidden_obligations: frozenset[str]
    notices: dict[str, str]
    # 派生索引
    files: tuple[PackagedFile, ...] = field(default_factory=tuple)
    present_versions: frozenset[tuple[str, str]] = field(default_factory=frozenset)
    files_by_version: dict[tuple[str, str], list[PackagedFile]] = field(
        default_factory=dict
    )

    # ------------------------------------------------------------------ #
    # 构造
    # ------------------------------------------------------------------ #
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AuditModel":
        if not isinstance(data, dict):
            raise ModelError("输入必须是字典对象")

        components = cls._parse_components(data.get("components", []))
        packages, files, present, files_by_version = cls._parse_packages(
            data.get("packages", []), components
        )
        relationships = cls._parse_relationships(
            data.get("relationships", []), components
        )
        rule_table = cls._parse_rule_table(data.get("rule_table", {}))
        conflicts = cls._parse_conflicts(data.get("conflicting_obligations", []))
        forbidden = frozenset(_as_str_list(data.get("forbidden_obligations", [])))
        notices = cls._parse_notices(data.get("notices", {}))

        model = cls(
            components=components,
            packages=packages,
            relationships=relationships,
            rule_table=rule_table,
            conflicting_obligations=conflicts,
            forbidden_obligations=forbidden,
            notices=notices,
            files=tuple(files),
            present_versions=frozenset(present),
            files_by_version=files_by_version,
        )
        model._check_acyclic()
        return model

    # ------------------------------------------------------------------ #
    # 解析各部分
    # ------------------------------------------------------------------ #
    @staticmethod
    def _parse_components(raw: Any) -> dict[tuple[str, str], ComponentVersion]:
        if not isinstance(raw, list):
            raise ModelError("components 必须是列表")
        out: dict[tuple[str, str], ComponentVersion] = {}
        seen_global_terms: set[str] = set()
        for comp in raw:
            if not isinstance(comp, dict):
                raise ModelError("components[] 条目必须是字典")
            cid = _require_str(comp, "component")
            version = _require_str(comp, "version")
            key = (cid, version)
            if key in out:
                raise ModelError(f"组件版本重复定义: {cid}/{version}")
            raw_terms = comp.get("terms", [])
            if not isinstance(raw_terms, list) or not raw_terms:
                raise ModelError(f"{cid}/{version} 至少需要一个使用条款")
            terms: list[Term] = []
            local_ids: set[str] = set()
            for t in raw_terms:
                if not isinstance(t, dict):
                    raise ModelError("terms[] 条目必须是字典")
                tid = _require_str(t, "term_id")
                if tid in local_ids:
                    raise ModelError(f"{cid}/{version} 内条款标识重复: {tid}")
                local_ids.add(tid)
                obligations = frozenset(_as_str_list(t.get("obligations", [])))
                incompat = frozenset(
                    _as_str_list(t.get("incompatible_terms", []))
                )
                term = Term(tid, cid, version, obligations, incompat)
                if term.global_id in seen_global_terms:
                    raise ModelError(f"条款全局标识重复: {term.global_id}")
                seen_global_terms.add(term.global_id)
                terms.append(term)
            out[key] = ComponentVersion(cid, version, tuple(terms))

        # 互斥引用必须指向已存在条款
        for cv in out.values():
            for term in cv.terms:
                for ref in term.incompatible_terms:
                    if ref not in seen_global_terms:
                        raise ModelError(
                            f"条款 {term.global_id} 的互斥项引用了不存在的条款: {ref}"
                        )
        return out

    @staticmethod
    def _parse_packages(
        raw: Any,
        components: dict[tuple[str, str], ComponentVersion],
    ) -> tuple[
        dict[str, Package],
        list[PackagedFile],
        set[tuple[str, str]],
        dict[tuple[str, str], list[PackagedFile]],
    ]:
        if not isinstance(raw, list):
            raise ModelError("packages 必须是列表")
        packages: dict[str, Package] = {}
        all_files: list[PackagedFile] = []
        present: set[tuple[str, str]] = set()
        by_version: dict[tuple[str, str], list[PackagedFile]] = {}
        seen_paths: set[tuple[str, str]] = set()
        for pkg in raw:
            if not isinstance(pkg, dict):
                raise ModelError("packages[] 条目必须是字典")
            pid = _require_str(pkg, "package_id")
            if pid in packages:
                raise ModelError(f"安装包标识重复: {pid}")
            raw_files = pkg.get("files", [])
            if not isinstance(raw_files, list):
                raise ModelError(f"安装包 {pid} 的 files 必须是列表")
            pkg_files: list[PackagedFile] = []
            for f in raw_files:
                if not isinstance(f, dict):
                    raise ModelError("files[] 条目必须是字典")
                path = _require_str(f, "path")
                cid = _require_str(f, "component")
                version = _require_str(f, "version")
                key = (cid, version)
                if key not in components:
                    raise ModelError(
                        f"文件 {path} 引用了未定义的组件版本: {cid}/{version}"
                    )
                if (pid, path) in seen_paths:
                    raise ModelError(f"安装包 {pid} 内文件路径重复: {path}")
                seen_paths.add((pid, path))
                pf = PackagedFile(path, cid, version, pid)
                pkg_files.append(pf)
                all_files.append(pf)
                present.add(key)
                by_version.setdefault(key, []).append(pf)
            packages[pid] = Package(pid, tuple(pkg_files))
        return packages, all_files, present, by_version

    @staticmethod
    def _parse_relationships(
        raw: Any,
        components: dict[tuple[str, str], ComponentVersion],
    ) -> tuple[Relationship, ...]:
        if not isinstance(raw, list):
            raise ModelError("relationships 必须是列表")
        out: list[Relationship] = []
        seen: set[tuple[str, tuple[str, str], tuple[str, str]]] = set()
        for r in raw:
            if not isinstance(r, dict):
                raise ModelError("relationships[] 条目必须是字典")
            relation = _require_str(r, "relation")
            if relation not in RELATION_TYPES:
                raise ModelError(
                    f"未知关系类型 {relation!r}，允许: {', '.join(RELATION_TYPES)}"
                )
            upper = _parse_version_ref(r.get("upper"), "upper")
            lower = _parse_version_ref(r.get("lower"), "lower")
            if upper not in components:
                raise ModelError(f"关系引用了未定义的上层组件版本: {upper}")
            if lower not in components:
                raise ModelError(f"关系引用了未定义的下层组件版本: {lower}")
            if upper == lower:
                raise ModelError(f"组件版本不能与自身建立关系: {upper}")
            sig = (relation, upper, lower)
            if sig in seen:
                raise ModelError(f"关系重复定义: {relation} {upper} -> {lower}")
            seen.add(sig)
            out.append(Relationship(relation, upper, lower))
        return tuple(out)

    @staticmethod
    def _parse_rule_table(raw: Any) -> RuleTable:
        if not isinstance(raw, dict):
            raise ModelError("rule_table 必须是字典")
        propagation: dict[str, frozenset[str]] = {}
        for relation, obligations in raw.items():
            if relation not in RELATION_TYPES:
                raise ModelError(f"rule_table 含未知关系类型: {relation}")
            propagation[relation] = frozenset(_as_str_list(obligations))
        # 未列出的关系默认不传递任何义务
        for relation in RELATION_TYPES:
            propagation.setdefault(relation, frozenset())
        return RuleTable(propagation)

    @staticmethod
    def _parse_conflicts(raw: Any) -> tuple[frozenset[str], ...]:
        if not isinstance(raw, list):
            raise ModelError("conflicting_obligations 必须是列表")
        out: list[frozenset[str]] = []
        for pair in raw:
            items = _as_str_list(pair)
            if len(items) != 2 or items[0] == items[1]:
                raise ModelError(
                    f"冲突义务对必须是两个不同的义务: {pair!r}"
                )
            out.append(frozenset(items))
        # 去重（顺序无关）
        uniq: dict[frozenset[str], None] = {}
        for p in out:
            uniq.setdefault(p, None)
        return tuple(uniq)

    @staticmethod
    def _parse_notices(raw: Any) -> dict[str, str]:
        if not isinstance(raw, dict):
            raise ModelError("notices 必须是字典")
        return {str(k): str(v) for k, v in raw.items()}

    # ------------------------------------------------------------------ #
    # 校验
    # ------------------------------------------------------------------ #
    def _check_acyclic(self) -> None:
        """关系图必须无环（Kahn 算法），环会让义务传递语义不明确。"""
        indegree: dict[tuple[str, str], int] = {k: 0 for k in self.components}
        adj: dict[tuple[str, str], list[tuple[str, str]]] = {
            k: [] for k in self.components
        }
        for rel in self.relationships:
            adj[rel.upper].append(rel.lower)
            indegree[rel.lower] += 1
        queue = [k for k, d in indegree.items() if d == 0]
        visited = 0
        while queue:
            node = queue.pop()
            visited += 1
            for nxt in adj[node]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    queue.append(nxt)
        if visited != len(self.components):
            raise ModelError("组件关系图存在环，义务传递无法确定")

    # ------------------------------------------------------------------ #
    # 派生查询
    # ------------------------------------------------------------------ #
    def term(self, global_term_id: str) -> Term:
        for cv in self.components.values():
            for t in cv.terms:
                if t.global_id == global_term_id:
                    return t
        raise ModelError(f"未知条款标识: {global_term_id}")

    def notice_id_for(self, obligation: str) -> str:
        """义务对应的声明标识；未配置映射时用义务标识本身。"""
        return obligation

    def notice_text(self, notice_id: str) -> str | None:
        return self.notices.get(notice_id)


def _require_str(d: dict, key: str) -> str:
    value = d.get(key)
    if not isinstance(value, str) or not value:
        raise ModelError(f"字段 {key!r} 必须是非空字符串，得到: {value!r}")
    return value


def _as_str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        raise ModelError(f"期望字符串列表，得到: {value!r}")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise ModelError(f"列表元素必须是非空字符串，得到: {item!r}")
        out.append(item)
    return out


def _parse_version_ref(value: Any, field_name: str) -> tuple[str, str]:
    if not isinstance(value, dict):
        raise ModelError(f"{field_name} 必须是含 component/version 的字典")
    return _require_str(value, "component"), _require_str(value, "version")
