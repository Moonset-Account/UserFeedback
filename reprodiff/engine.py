"""Semantic comparison engine.

Traversal model
---------------
The object directory is the *export root*: every catalog entry is a root
object.  Objects are visited in deterministic logical-id order; each object's
fields are walked in layout order.  Pointer fields are decoded, resolved
through the per-package catalog and compared by
``(target logical id, in-object displacement)``.  Matched pointer targets are
then traversed with an extended path so that differences inside referenced
objects carry the pointer chain.

Cycles are safe: an object already on the active recursion stack is not
re-entered (a :class:`~reprodiff.model.CycleInfo` is recorded instead), and
completed objects are visited once.
"""

from __future__ import annotations

from typing import Any

from .catalog import Catalog
from .model import (
    CompareOptions,
    CycleInfo,
    DiffKind,
    DiffPath,
    DiffReport,
    FieldKind,
    FieldSpec,
    FieldStep,
    IgnoredField,
    Package,
    RootStep,
    SemanticDiff,
    TargetStep,
)
from .spec import Layout

__all__ = ["ComparisonEngine", "compare_packages", "compare"]


class ComparisonEngine:
    def __init__(
        self,
        left: Package,
        right: Package,
        layout: Layout,
        options: CompareOptions | None = None,
    ) -> None:
        if not isinstance(left, Package) or not isinstance(right, Package):
            raise TypeError("left and right must be Package instances")
        if not isinstance(layout, Layout):
            raise TypeError("layout must be a Layout instance")
        self.left = left
        self.right = right
        self.layout = layout
        self.options = options or CompareOptions()

        self.diffs: list[SemanticDiff] = []
        self.ignored: list[IgnoredField] = []
        self.cycles: list[CycleInfo] = []
        self._visited: set[int] = set()
        self._active: list[int] = []

    # -- public entry point -------------------------------------------------

    def run(self) -> DiffReport:
        self._check_catalog_ids()

        root_ids = sorted(
            set(self.left.catalog.ids()) | set(self.right.catalog.ids())
        )
        for object_id in root_ids:
            left_entry = self.left.catalog.get(object_id)
            right_entry = self.right.catalog.get(object_id)
            if left_entry is None or right_entry is None:
                # Already reported by _check_catalog_ids.
                continue
            root_path = DiffPath(
                (RootStep(object_id, left_entry.name or right_entry.name),)
            )
            self._compare_object(object_id, root_path)

        if self.options.check_sharing_topology:
            self._check_sharing_topology()

        return DiffReport(
            equivalent=not self.diffs,
            diffs=list(self.diffs),
            ignored=list(self.ignored),
            cycles=list(self.cycles),
            left_label=self.left.label,
            right_label=self.right.label,
        )

    # -- catalog-level checks ----------------------------------------------

    def _check_catalog_ids(self) -> None:
        if not self.options.check_catalog_ids:
            return
        left_ids = set(self.left.catalog.ids())
        right_ids = set(self.right.catalog.ids())
        for object_id in sorted(left_ids - right_ids):
            entry = self.left.catalog.get(object_id)
            self._add_diff(
                DiffKind.CATALOG_ENTRY_MISSING,
                DiffPath((RootStep(object_id, entry.name if entry else None),)),
                f"逻辑对象 #{object_id} 仅存在于左侧包的对象目录，右侧目录缺少该条目",
                left={"logical_id": object_id, "offset": entry.offset, "size": entry.size}
                if entry else None,
                right=None,
                severity="structural",
            )
        for object_id in sorted(right_ids - left_ids):
            entry = self.right.catalog.get(object_id)
            self._add_diff(
                DiffKind.CATALOG_ENTRY_MISSING,
                DiffPath((RootStep(object_id, entry.name if entry else None),)),
                f"逻辑对象 #{object_id} 仅存在于右侧包的对象目录，左侧目录缺少该条目",
                left=None,
                right={"logical_id": object_id, "offset": entry.offset, "size": entry.size}
                if entry else None,
                severity="structural",
            )

    def _check_sharing_topology(self) -> None:
        left_edges = self.left.catalog.share_edges()
        right_edges = self.right.catalog.share_edges()
        if left_edges == right_edges:
            return
        left_groups = [sorted(g) for g in self.left.catalog.share_groups()]
        right_groups = [sorted(g) for g in self.right.catalog.share_groups()]
        removed = sorted(left_edges - right_edges)
        added = sorted(right_edges - left_edges)
        details: dict[str, Any] = {
            "left_shared_groups": left_groups,
            "right_shared_groups": right_groups,
            "sharing_edges_only_left": [list(e) for e in removed],
            "sharing_edges_only_right": [list(e) for e in added],
        }
        if removed and not added:
            message = (
                "对象共享拓扑发生变化：左侧包中目录项共享同一物理对象 "
                f"{left_groups}，右侧包已拆分为独立副本（共享边消失 {removed}）"
            )
        elif added and not removed:
            message = (
                "对象共享拓扑发生变化：右侧包中目录项共享同一物理对象 "
                f"{right_groups}，左侧包为独立副本（新增共享边 {added}）"
            )
        else:
            message = (
                "对象共享拓扑发生变化：左右两侧的目录项别名关系不一致 "
                f"(left groups={left_groups}, right groups={right_groups})"
            )
        anchor = removed[0][0] if removed else (added[0][0] if added else None)
        path = DiffPath((RootStep(anchor),)) if anchor is not None else DiffPath()
        self._add_diff(
            DiffKind.SHARING_TOPOLOGY_CHANGED,
            path,
            message,
            left=left_groups,
            right=right_groups,
            details=details,
            severity="structural",
        )

    # -- object / field traversal ------------------------------------------

    def _compare_object(self, object_id: int, path: DiffPath) -> None:
        if object_id in self._visited:
            if object_id in self._active:
                cycle = tuple(self._active[self._active.index(object_id):]) + (object_id,)
                self.cycles.append(CycleInfo(path=path, cycle=cycle))
            return
        self._visited.add(object_id)
        self._active.append(object_id)
        try:
            left_entry = self.left.catalog.get(object_id)
            right_entry = self.right.catalog.get(object_id)
            if left_entry is None or right_entry is None:
                return

            if self.options.check_object_size and left_entry.size != right_entry.size:
                self._add_diff(
                    DiffKind.OBJECT_SIZE_MISMATCH,
                    path,
                    f"对象 #{object_id} 的目录尺寸不一致：左侧 {left_entry.size} 字节 "
                    f"(0x{left_entry.size:x})，右侧 {right_entry.size} 字节 "
                    f"(0x{right_entry.size:x})",
                    left=left_entry.size,
                    right=right_entry.size,
                )

            specs = self.layout.get(object_id)
            if specs is None:
                if self.options.compare_unknown_objects:
                    self._compare_whole_object(object_id, path, left_entry, right_entry)
                return

            for spec in specs:
                field_path = path.child(FieldStep(spec.name))
                self._compare_field(object_id, left_entry, right_entry, spec, field_path)
        finally:
            self._active.pop()

    def _compare_whole_object(
        self,
        object_id: int,
        path: DiffPath,
        left_entry: Any,
        right_entry: Any,
    ) -> None:
        left_bytes = self.left.data[left_entry.offset : left_entry.end]
        right_bytes = self.right.data[right_entry.offset : right_entry.end]
        if left_bytes != right_bytes:
            first = self._first_byte_index(left_bytes, right_bytes)
            self._add_diff(
                DiffKind.BUSINESS_BYTES,
                path.child(FieldStep("@whole_object")),
                f"对象 #{object_id} 未提供字段说明，按整对象逐字节比较存在差异"
                + (f"（首个不同字节位于对象内偏移 0x{first:x}）" if first is not None else ""),
                left=left_bytes,
                right=right_bytes,
                details={"first_byte_index": first},
            )

    def _compare_field(
        self,
        object_id: int,
        left_entry: Any,
        right_entry: Any,
        spec: FieldSpec,
        path: DiffPath,
    ) -> None:
        if spec.kind is FieldKind.PADDING:
            self.ignored.append(IgnoredField(object_id, spec.name, FieldKind.PADDING.value))
            return
        if spec.kind is FieldKind.BUILD_TIME:
            self.ignored.append(IgnoredField(object_id, spec.name, FieldKind.BUILD_TIME.value))
            return

        left_raw = self._read_field(self.left, left_entry, spec)
        right_raw = self._read_field(self.right, right_entry, spec)
        if left_raw is None or right_raw is None:
            missing_side = "左侧" if left_raw is None else "右侧"
            self._add_diff(
                DiffKind.FIELD_OUT_OF_BOUNDS,
                path,
                f"字段 {spec.name!r} (对象 #{object_id}, 对象内偏移 0x{spec.offset:x}, "
                f"宽度 {spec.size}) 在{missing_side}包中超出对象范围",
                details={
                    "object_id": object_id,
                    "field_offset": spec.offset,
                    "field_size": spec.size,
                    "left_entry_size": left_entry.size,
                    "right_entry_size": right_entry.size,
                },
            )
            return

        if spec.kind is FieldKind.BYTES:
            if left_raw != right_raw:
                first_index = self._first_byte_index(left_raw, right_raw)
                object_offset = spec.offset + (first_index or 0)
                context = self.options.preview_context
                start = max(0, (first_index or 0) - context)
                end = min(spec.size, (first_index or 0) + context + 1)
                self._add_diff(
                    DiffKind.BUSINESS_BYTES,
                    path,
                    f"业务字段 {spec.name!r} 逐字节比较不一致"
                    + (
                        f"：首个差异位于字段内第 {first_index} 字节、"
                        f"对象内偏移 0x{object_offset:x}"
                        if first_index is not None
                        else "（字段长度不一致）"
                    ),
                    left=left_raw,
                    right=right_raw,
                    details={
                        "object_id": object_id,
                        "field_offset": spec.offset,
                        "field_size": spec.size,
                        "first_byte_index": first_index,
                        "object_byte_offset": object_offset if first_index is not None else None,
                        "left_preview": left_raw[start:end].hex(),
                        "right_preview": right_raw[start:end].hex(),
                    },
                )
            return

        if spec.kind is FieldKind.POINTER:
            self._compare_pointer(object_id, left_entry, right_entry, spec, path, left_raw, right_raw)

    # -- pointers -----------------------------------------------------------

    def _compare_pointer(
        self,
        object_id: int,
        left_entry: Any,
        right_entry: Any,
        spec: FieldSpec,
        path: DiffPath,
        left_raw: bytes,
        right_raw: bytes,
    ) -> None:
        left_value = int.from_bytes(left_raw, spec.endian)
        right_value = int.from_bytes(right_raw, spec.endian)
        left_address = self._pointer_address(left_entry, spec, left_value)
        right_address = self._pointer_address(right_entry, spec, right_value)

        left_hits = self.left.catalog.resolve(left_address)
        right_hits = self.right.catalog.resolve(right_address)
        left_keys = {hit.key for hit in left_hits}
        right_keys = {hit.key for hit in right_hits}

        base_note = {
            "package": "包基址（值即包内偏移）",
            "object": "对象基址（值相对所属对象起点）",
            "field": "字段基址（值相对指针字段自身位置）",
        }[spec.base]

        if not left_hits or not right_hits:
            unresolved_side = []
            if not left_hits:
                unresolved_side.append("左侧")
            if not right_hits:
                unresolved_side.append("右侧")
            self._add_diff(
                DiffKind.POINTER_UNRESOLVED,
                path,
                f"指针字段 {spec.name!r} 在{'/'.join(unresolved_side)}包中未解析到任何目录对象"
                f"（{base_note}；left raw=0x{left_value:x} addr=0x{left_address:x}，"
                f"right raw=0x{right_value:x} addr=0x{right_address:x}）",
                left=sorted(left_keys),
                right=sorted(right_keys),
                details={
                    "object_id": object_id,
                    "endian": spec.endian,
                    "base": spec.base,
                    "left_raw": left_value,
                    "right_raw": right_value,
                    "left_address": left_address,
                    "right_address": right_address,
                    "left_resolved": [list(k) for k in sorted(left_keys)],
                    "right_resolved": [list(k) for k in sorted(right_keys)],
                },
            )
            return

        if left_keys != right_keys:
            common = left_keys & right_keys
            self._add_diff(
                DiffKind.POINTER_TARGET,
                path,
                f"指针字段 {spec.name!r} 的语义目标不一致：按“目标逻辑编号 + 对象内位移”比较，"
                f"左侧目标 {_format_keys(left_keys)}，右侧目标 {_format_keys(right_keys)}"
                + (f"；公共目标 {_format_keys(common)}" if common else "；两侧无公共目标"),
                left=sorted(left_keys),
                right=sorted(right_keys),
                details={
                    "object_id": object_id,
                    "endian": spec.endian,
                    "base": spec.base,
                    "left_raw": left_value,
                    "right_raw": right_value,
                    "left_address": left_address,
                    "right_address": right_address,
                    "left_targets": [list(k) for k in sorted(left_keys)],
                    "right_targets": [list(k) for k in sorted(right_keys)],
                    "common_targets": [list(k) for k in sorted(common)],
                },
            )
        else:
            common = left_keys

        # Traverse the matched logical targets so content differences inside
        # referenced objects carry the pointer chain in their path.  Under an
        # alias set all hit logical ids are traversed; the visited set keeps
        # cycles and shared objects terminating and de-duplicated.
        traverse_ids = sorted({key[0] for key in common})
        for target_id in traverse_ids:
            inner = self._matching_inner(left_hits, right_hits, target_id)
            target_path = path.child(TargetStep(target_id, inner))
            self._compare_object(target_id, target_path)

    @staticmethod
    def _pointer_address(entry: Any, spec: FieldSpec, value: int) -> int:
        if spec.base == "package":
            return value
        if spec.base == "object":
            return entry.offset + value
        # base == "field": address of the pointer field itself plus the value
        return entry.offset + spec.offset + value

    @staticmethod
    def _matching_inner(left_hits: list[Any], right_hits: list[Any], target_id: int) -> int:
        for hit in left_hits:
            if hit.logical_id == target_id:
                return hit.inner_offset
        for hit in right_hits:
            if hit.logical_id == target_id:
                return hit.inner_offset
        return 0

    # -- helpers ------------------------------------------------------------

    @staticmethod
    def _read_field(package: Package, entry: Any, spec: FieldSpec) -> bytes | None:
        start = spec.offset
        end = spec.offset + spec.size
        if start < 0 or end > entry.size:
            return None
        absolute_start = entry.offset + start
        absolute_end = entry.offset + end
        if absolute_end > len(package.data):
            return None
        return bytes(package.data[absolute_start:absolute_end])

    @staticmethod
    def _first_byte_index(left: bytes, right: bytes) -> int | None:
        for index, (a, b) in enumerate(zip(left, right)):
            if a != b:
                return index
        if len(left) != len(right):
            return min(len(left), len(right))
        return None

    def _add_diff(
        self,
        kind: str,
        path: DiffPath,
        message: str,
        *,
        severity: str = "semantic",
        left: Any = None,
        right: Any = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.diffs.append(
            SemanticDiff(
                kind=kind,
                path=path,
                message=message,
                severity=severity,
                left=left,
                right=right,
                details=details or {},
            )
        )


def _format_keys(keys: set[tuple[int, int]]) -> str:
    if not keys:
        return "∅"
    return "{" + ", ".join(f"#{oid}+0x{inner:x}" for oid, inner in sorted(keys)) + "}"


def compare_packages(
    left: Package,
    right: Package,
    layout: Layout,
    options: CompareOptions | None = None,
) -> DiffReport:
    """Compare two packages and return a :class:`DiffReport`."""
    return ComparisonEngine(left, right, layout, options).run()


# Short alias used by the public package API.
compare = compare_packages
