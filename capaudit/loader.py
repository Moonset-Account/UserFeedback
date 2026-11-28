"""从普通嵌套字典（例如 JSON/YAML 解析结果）装载发布清单。

期望的结构::

    {
      "architectures": {
        "aa64": {
          "capability_map": {"12": "net_raw", "7": "setuid"},
          "services": {
            "svc_a": {
              "parent": null,
              "grants": [12],
              "mode_grants": [["boot", [7]]],
              "clears": [],
              "minimum": [12],
              "modes": ["boot", "normal"]
            }
          }
        }
      }
    }

装载阶段只做结构归一化，不做语义判定；未声明编号、未知父服务等
全部由 :class:`~capaudit.engine.Reconciler` 在核对时记入待核清单。
"""

from __future__ import annotations

from typing import Any

from .models import ArchitectureSpec, Package, ServiceSpec


def _as_int_keyed_map(raw: Any, arch: str) -> dict[int, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise TypeError(f"架构 {arch!r} 的 capability_map 必须是对象/字典")
    out: dict[int, str] = {}
    for key, value in raw.items():
        try:
            number = int(key)
        except (TypeError, ValueError) as exc:
            raise TypeError(
                f"架构 {arch!r} 的 capability_map 键必须是整数编号，得到 {key!r}"
            ) from exc
        out[number] = str(value)
    return out


def _as_service(name: str, raw: Any) -> ServiceSpec:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise TypeError(f"服务 {name!r} 的声明必须是对象/字典")

    grants = tuple(int(n) for n in raw.get("grants", ()) or ())

    mode_grants_raw = raw.get("mode_grants", ()) or ()
    mode_grants_parts: list[tuple[str, tuple[int, ...]]] = []
    for entry in mode_grants_raw:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise TypeError(
                f"服务 {name!r} 的 mode_grants 条目必须是 [模式, [编号...]] 形式"
            )
        mode, numbers = entry
        mode_grants_parts.append((str(mode), tuple(int(n) for n in numbers)))

    clears = tuple(int(n) for n in raw.get("clears", ()) or ())
    minimum = tuple(int(n) for n in raw.get("minimum", ()) or ())

    modes_raw = raw.get("modes")
    modes = None if modes_raw is None else tuple(str(m) for m in modes_raw)

    parent = raw.get("parent")
    return ServiceSpec(
        name=name,
        parent=None if parent is None else str(parent),
        grants=grants,
        mode_grants=tuple(mode_grants_parts),
        clears=clears,
        minimum=minimum,
        modes=modes,
    )


def load_package(data: dict[str, Any]) -> Package:
    """把字典形式的发布包转换为 :class:`Package`。"""
    if not isinstance(data, dict):
        raise TypeError("发布包必须是对象/字典")
    archs_raw = data.get("architectures", {}) or {}
    if not isinstance(archs_raw, dict):
        raise TypeError("architectures 必须是对象/字典")

    architectures: dict[str, ArchitectureSpec] = {}
    for arch_name, arch_raw in archs_raw.items():
        if not isinstance(arch_raw, dict):
            raise TypeError(f"架构 {arch_name!r} 的声明必须是对象/字典")
        cap_map = _as_int_keyed_map(arch_raw.get("capability_map"), arch_name)
        services_raw = arch_raw.get("services", {}) or {}
        if not isinstance(services_raw, dict):
            raise TypeError(f"架构 {arch_name!r} 的 services 必须是对象/字典")
        services = {
            str(svc_name): _as_service(str(svc_name), svc_raw)
            for svc_name, svc_raw in services_raw.items()
        }
        architectures[str(arch_name)] = ArchitectureSpec(
            name=str(arch_name), capability_map=cap_map, services=services
        )
    return Package(architectures=architectures)
