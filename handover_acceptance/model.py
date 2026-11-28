"""合成状态表的数据模型与静态校验。

状态表结构（仅接受合成数据，见 README「合成状态表结构」）::

    {
      "schema_version": 1,
      "device_id": "...",
      "pages":      [{"page_id", "total_fields", "internal_ranges",
                      "required_accessory": null | "..."}],
      "modes":      [{"mode_id", "safe", "inherits", "inherit_detail",
                      "page_grants": [{"page_id", "detail": "public|full"}]}],
      "boot_defaults": {"soft_reset": "mode_id", "hard_reset": "mode_id"},
      "accessories": [{"accessory_id", "mounted": true}],
      "role_claims": [{"claim_id", "roles": [...]}],
      "switch_rules": [{"from_mode", "event", "to_mode",
                        "roles": null | [...]}],
      "approved_processes": [{"process_id", "role_claim", "entry_mode",
                              "reset_event", "hot_unplug",
                              "events": [...], "approved_pages": [...]}]
    }
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .ranges import normalize_ranges

DETAIL_PUBLIC = "public"
DETAIL_FULL = "full"
_VALID_DETAILS = (DETAIL_PUBLIC, DETAIL_FULL)

EVENT_SOFT_RESET = "soft_reset"
EVENT_HARD_RESET = "hard_reset"
RESET_EVENTS = frozenset({EVENT_SOFT_RESET, EVENT_HARD_RESET})


class ValidationError(ValueError):
    """合成状态表结构或引用不合法时抛出。"""


@dataclass(frozen=True)
class PageGrant:
    """某模式对某诊断页的授权声明。"""

    page_id: str
    detail: str = DETAIL_PUBLIC


@dataclass(frozen=True)
class Page:
    page_id: str
    total_fields: int
    internal_ranges: tuple[tuple[int, int], ...]
    required_accessory: str | None = None


@dataclass(frozen=True)
class Mode:
    mode_id: str
    safe: bool = False
    inherits: tuple[str, ...] = ()
    inherit_detail: str = DETAIL_PUBLIC
    page_grants: tuple[PageGrant, ...] = ()

    def grant_for(self, page_id: str) -> PageGrant | None:
        for grant in self.page_grants:
            if grant.page_id == page_id:
                return grant
        return None


@dataclass(frozen=True)
class Accessory:
    accessory_id: str
    mounted: bool = True


@dataclass(frozen=True)
class RoleClaim:
    claim_id: str
    roles: tuple[str, ...]


@dataclass(frozen=True)
class SwitchRule:
    from_mode: str
    event: str
    to_mode: str
    roles: tuple[str, ...] | None = None  # None 表示任意角色均可


@dataclass(frozen=True)
class ApprovedProcess:
    process_id: str
    role_claim: str
    entry_mode: str
    reset_event: str
    hot_unplug: str | None
    events: tuple[str, ...]
    approved_pages: tuple[str, ...]


@dataclass
class State:
    schema_version: int
    device_id: str
    pages: dict[str, Page]
    modes: dict[str, Mode]
    boot_defaults: dict[str, str]
    accessories: dict[str, Accessory]
    role_claims: dict[str, RoleClaim]
    switch_rules: list[SwitchRule]
    processes: dict[str, ApprovedProcess]
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    # ---- 查询辅助 ----
    def public_ranges(self, page_id: str) -> list[tuple[int, int]]:
        page = self.pages[page_id]
        from .ranges import complement_ranges

        return complement_ranges(page.internal_ranges, page.total_fields)

    def rules_for(self, from_mode: str, event: str) -> list[SwitchRule]:
        return [
            rule
            for rule in self.switch_rules
            if rule.from_mode == from_mode and rule.event == event
        ]

    @classmethod
    def build(cls, data: dict[str, Any]) -> "State":
        if not isinstance(data, dict):
            raise ValidationError("状态表必须是 JSON 对象")

        schema_version = data.get("schema_version", 1)
        if not isinstance(schema_version, int) or isinstance(schema_version, bool):
            raise ValidationError("schema_version 必须是整数")
        device_id = _require_str(data, "device_id")

        pages = _build_pages(data.get("pages", []))
        accessories = _build_accessories(data.get("accessories", []))
        modes = _build_modes(data.get("modes", []), pages)
        boot_defaults = _build_boot_defaults(data.get("boot_defaults", {}), modes)
        role_claims = _build_role_claims(data.get("role_claims", []))
        switch_rules = _build_switch_rules(
            data.get("switch_rules", []), modes
        )
        processes = _build_processes(
            data.get("approved_processes", []),
            modes=modes,
            pages=pages,
            accessories=accessories,
            role_claims=role_claims,
        )

        return cls(
            schema_version=schema_version,
            device_id=device_id,
            pages=pages,
            modes=modes,
            boot_defaults=dict(boot_defaults),
            accessories=accessories,
            role_claims=role_claims,
            switch_rules=switch_rules,
            processes=processes,
            raw=data,
        )


# --------------------------------------------------------------------------- #
# 局部构造与校验
# --------------------------------------------------------------------------- #
def _require_str(data: dict[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise ValidationError(f"字段 {key!r} 必须是非空字符串")
    return value


def _build_pages(rows: Any) -> dict[str, Page]:
    if not isinstance(rows, list) or not rows:
        raise ValidationError("pages 必须是非空数组")
    pages: dict[str, Page] = {}
    for row in rows:
        page_id = _require_str(row, "page_id")
        if page_id in pages:
            raise ValidationError(f"页面 ID 重复: {page_id}")
        total = row.get("total_fields")
        if not isinstance(total, int) or isinstance(total, bool) or total <= 0:
            raise ValidationError(f"页面 {page_id} 的 total_fields 必须是正整数")
        internal = normalize_ranges(row.get("internal_ranges", []))
        for start, end in internal:
            if end > total + 1 or start > total:
                raise ValidationError(
                    f"页面 {page_id} 的内部区间 [{start}, {end}) 超出字段范围 "
                    f"[1, {total}]"
                )
        accessory = row.get("required_accessory")
        if accessory is not None and not isinstance(accessory, str):
            raise ValidationError(f"页面 {page_id} 的 required_accessory 必须是字符串或 null")
        pages[page_id] = Page(
            page_id=page_id,
            total_fields=total,
            internal_ranges=tuple(internal),
            required_accessory=accessory,
        )
    return pages


def _build_accessories(rows: Any) -> dict[str, Accessory]:
    if not isinstance(rows, list):
        raise ValidationError("accessories 必须是数组")
    accessories: dict[str, Accessory] = {}
    for row in rows:
        accessory_id = _require_str(row, "accessory_id")
        if accessory_id in accessories:
            raise ValidationError(f"配件 ID 重复: {accessory_id}")
        mounted = row.get("mounted", True)
        if not isinstance(mounted, bool):
            raise ValidationError(f"配件 {accessory_id} 的 mounted 必须是布尔值")
        accessories[accessory_id] = Accessory(accessory_id, mounted)
    return accessories


def _build_modes(rows: Any, pages: dict[str, Page]) -> dict[str, Mode]:
    if not isinstance(rows, list) or not rows:
        raise ValidationError("modes 必须是非空数组")
    modes: dict[str, Mode] = {}
    for row in rows:
        mode_id = _require_str(row, "mode_id")
        if mode_id in modes:
            raise ValidationError(f"模式 ID 重复: {mode_id}")
        safe = row.get("safe", False)
        if not isinstance(safe, bool):
            raise ValidationError(f"模式 {mode_id} 的 safe 必须是布尔值")
        inherits = row.get("inherits", [])
        if not isinstance(inherits, list) or not all(
            isinstance(item, str) and item for item in inherits
        ):
            raise ValidationError(f"模式 {mode_id} 的 inherits 必须是字符串数组")
        inherit_detail = row.get("inherit_detail", DETAIL_PUBLIC)
        if inherit_detail not in _VALID_DETAILS:
            raise ValidationError(
                f"模式 {mode_id} 的 inherit_detail 必须是 {_VALID_DETAILS} 之一"
            )
        grants: list[PageGrant] = []
        grant_rows = row.get("page_grants", [])
        if not isinstance(grant_rows, list):
            raise ValidationError(f"模式 {mode_id} 的 page_grants 必须是数组")
        granted_pages: set[str] = set()
        for grant_row in grant_rows:
            page_id = _require_str(grant_row, "page_id")
            if page_id not in pages:
                raise ValidationError(
                    f"模式 {mode_id} 授权了不存在的页面: {page_id}"
                )
            if page_id in granted_pages:
                raise ValidationError(
                    f"模式 {mode_id} 对页面 {page_id} 重复授权"
                )
            granted_pages.add(page_id)
            detail = grant_row.get("detail", DETAIL_PUBLIC)
            if detail not in _VALID_DETAILS:
                raise ValidationError(
                    f"模式 {mode_id} 对页面 {page_id} 的 detail 必须是 "
                    f"{_VALID_DETAILS} 之一"
                )
            grants.append(PageGrant(page_id, detail))
        modes[mode_id] = Mode(
            mode_id=mode_id,
            safe=safe,
            inherits=tuple(inherits),
            inherit_detail=inherit_detail,
            page_grants=tuple(grants),
        )

    # 继承引用与环检测
    for mode in modes.values():
        for parent in mode.inherits:
            if parent not in modes:
                raise ValidationError(
                    f"模式 {mode.mode_id} 继承了不存在的模式: {parent}"
                )
        _check_inheritance_cycle(mode.mode_id, modes)
    return modes


def _check_inheritance_cycle(mode_id: str, modes: dict[str, Mode]) -> None:
    visiting: set[str] = set()
    stack = [mode_id]
    while stack:
        current = stack.pop()
        if current in visiting:
            raise ValidationError(
                f"模式继承存在环（涉及 {current}）"
            )
        visiting.add(current)
        stack.extend(modes[current].inherits)


def _build_boot_defaults(
    rows: Any, modes: dict[str, Mode]
) -> dict[str, str]:
    if not isinstance(rows, dict):
        raise ValidationError("boot_defaults 必须是对象")
    defaults: dict[str, str] = {}
    for event, mode_id in rows.items():
        if event not in RESET_EVENTS:
            raise ValidationError(
                f"boot_defaults 只支持 {sorted(RESET_EVENTS)}，收到 {event!r}"
            )
        if not isinstance(mode_id, str) or mode_id not in modes:
            raise ValidationError(
                f"boot_defaults.{event} 指向不存在的模式: {mode_id!r}"
            )
        defaults[event] = mode_id
    return defaults


def _build_role_claims(rows: Any) -> dict[str, RoleClaim]:
    if not isinstance(rows, list) or not rows:
        raise ValidationError("role_claims 必须是非空数组")
    claims: dict[str, RoleClaim] = {}
    for row in rows:
        claim_id = _require_str(row, "claim_id")
        if claim_id in claims:
            raise ValidationError(f"角色声明 ID 重复: {claim_id}")
        roles = row.get("roles", [])
        if not isinstance(roles, list) or not all(
            isinstance(item, str) and item for item in roles
        ):
            raise ValidationError(f"角色声明 {claim_id} 的 roles 必须是字符串数组")
        claims[claim_id] = RoleClaim(claim_id, tuple(roles))
    return claims


def _build_switch_rules(
    rows: Any, modes: dict[str, Mode]
) -> list[SwitchRule]:
    if not isinstance(rows, list):
        raise ValidationError("switch_rules 必须是数组")
    rules: list[SwitchRule] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        from_mode = _require_str(row, "from_mode")
        event = _require_str(row, "event")
        to_mode = _require_str(row, "to_mode")
        for ident, bucket in ((from_mode, modes), (to_mode, modes)):
            if ident not in bucket:
                raise ValidationError(
                    f"切换规则 {from_mode} --{event}--> {to_mode} 引用了不存在的模式"
                )
        if (from_mode, event) in seen:
            raise ValidationError(
                f"切换规则 {from_mode} --{event}--> 存在多条定义"
            )
        seen.add((from_mode, event))
        roles = row.get("roles")
        if roles is not None:
            if not isinstance(roles, list) or not all(
                isinstance(item, str) and item for item in roles
            ):
                raise ValidationError(
                    f"切换规则 {from_mode} --{event}--> 的 roles 必须是字符串数组或 null"
                )
            roles = tuple(roles)
        rules.append(SwitchRule(from_mode, event, to_mode, roles))
    return rules


def _build_processes(
    rows: Any,
    *,
    modes: dict[str, Mode],
    pages: dict[str, Page],
    accessories: dict[str, Accessory],
    role_claims: dict[str, RoleClaim],
) -> dict[str, ApprovedProcess]:
    if not isinstance(rows, list) or not rows:
        raise ValidationError("approved_processes 必须是非空数组")
    processes: dict[str, ApprovedProcess] = {}
    for row in rows:
        process_id = _require_str(row, "process_id")
        if process_id in processes:
            raise ValidationError(f"维修流程 ID 重复: {process_id}")
        claim_id = _require_str(row, "role_claim")
        if claim_id not in role_claims:
            raise ValidationError(
                f"流程 {process_id} 引用了不存在的角色声明: {claim_id}"
            )
        entry_mode = _require_str(row, "entry_mode")
        if entry_mode not in modes:
            raise ValidationError(
                f"流程 {process_id} 引用了不存在的入口模式: {entry_mode}"
            )
        reset_event = _require_str(row, "reset_event")
        if reset_event not in RESET_EVENTS:
            raise ValidationError(
                f"流程 {process_id} 的 reset_event 必须是 {sorted(RESET_EVENTS)} 之一"
            )
        hot_unplug = row.get("hot_unplug")
        if hot_unplug is not None:
            if not isinstance(hot_unplug, str) or not hot_unplug:
                raise ValidationError(
                    f"流程 {process_id} 的 hot_unplug 必须是字符串或 null"
                )
            if hot_unplug not in accessories:
                raise ValidationError(
                    f"流程 {process_id} 热拔了不存在的配件: {hot_unplug}"
                )
        events = row.get("events", [])
        if not isinstance(events, list) or not all(
            isinstance(item, str) and item for item in events
        ):
            raise ValidationError(f"流程 {process_id} 的 events 必须是字符串数组")
        approved_pages = row.get("approved_pages", [])
        if not isinstance(approved_pages, list) or not all(
            isinstance(item, str) and item for item in approved_pages
        ):
            raise ValidationError(
                f"流程 {process_id} 的 approved_pages 必须是字符串数组"
            )
        for page_id in approved_pages:
            if page_id not in pages:
                raise ValidationError(
                    f"流程 {process_id} 批准了不存在的页面: {page_id}"
                )
        processes[process_id] = ApprovedProcess(
            process_id=process_id,
            role_claim=claim_id,
            entry_mode=entry_mode,
            reset_event=reset_event,
            hot_unplug=hot_unplug,
            events=tuple(events),
            approved_pages=tuple(approved_pages),
        )

    # 页面配件引用闭环校验
    for page in pages.values():
        if page.required_accessory and page.required_accessory not in accessories:
            raise ValidationError(
                f"页面 {page.page_id} 依赖不存在的配件: {page.required_accessory}"
            )
    return processes
