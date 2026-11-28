"""交接清单验收引擎。

验收只基于提交的合成状态表，产出三种结果：

1. 每种已批准维修流程在整个事件序列中可观察到的**公开字段范围**
   （降低精度维修图像允许外部维修人员看到的内容）；
2. 每种流程触达的**高密级（内部）字段范围**及触达方式，维修图像必须
   对这些范围执行精度降低/涂黑；
3. **需要修订的状态规则**（findings），覆盖安全模式违规继承内部详细度、
   越权页面、配件门控失效、软/硬重置默认模式不一致、热拔配件、角色拒绝
   与角色声明未使用等情形。

默认拒绝（default-deny）：没有授权、被门控或未批准的页面不会进入可见范围，
并产出对应 finding。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .model import (
    DETAIL_FULL,
    DETAIL_PUBLIC,
    RESET_EVENTS,
    ApprovedProcess,
    Mode,
    Page,
    PageGrant,
    State,
    SwitchRule,
)
from .ranges import merge_ranges, to_json_ranges

# --------------------------------------------------------------------------- #
# finding 规则编号
# --------------------------------------------------------------------------- #
RULE_UNSAFE_INHERITANCE = "R1-unsafe-internal-inheritance"
RULE_PAGE_NOT_APPROVED = "R2-page-not-approved"
RULE_GATING_FAILED = "R3-accessory-gating-failed"
RULE_RESET_DEFAULT_MISMATCH = "R4-reset-default-mismatch"
RULE_HOT_UNPLUG_GATING = "R5-hot-unplug-gating"
RULE_ROLE_DENIED = "R6-role-denied"
RULE_MISSING_SWITCH_RULE = "R7-missing-switch-rule"
RULE_UNUSED_ROLE_CLAIM = "R8-unused-role-claim"
RULE_RESET_DECLARED_NOT_USED = "R9-reset-event-declared-not-used"

SEVERITY_ERROR = "error"
SEVERITY_WARNING = "warning"


@dataclass
class Finding:
    rule: str
    severity: str
    message: str
    ref: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "severity": self.severity,
            "message": self.message,
            "ref": dict(self.ref),
        }


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def load_state(path: str | Path) -> State:
    """从 JSON 文件加载并校验合成状态表。"""
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    return State.build(data)


def evaluate_file(path: str | Path) -> dict[str, Any]:
    """加载文件并执行验收，返回可 JSON 序列化的报告字典。"""
    return evaluate_state(load_state(path))


def evaluate(data: dict[str, Any]) -> dict[str, Any]:
    """从未经校验的状态表字典执行验收。"""
    return evaluate_state(State.build(data))


def evaluate_state(state: State) -> dict[str, Any]:
    """对已校验的 ``State`` 执行完整验收。"""
    global_findings = _global_checks(state)
    process_reports = [
        _evaluate_process(state, process)
        for process in state.processes.values()
    ]
    all_findings = [item.to_dict() for item in global_findings]
    for report in process_reports:
        all_findings.extend(report["findings"])
    return {
        "device_id": state.device_id,
        "schema_version": state.schema_version,
        "summary": {
            "processes": len(process_reports),
            "findings_total": len(all_findings),
            "findings_error": sum(
                1 for item in all_findings if item["severity"] == SEVERITY_ERROR
            ),
            "findings_warning": sum(
                1 for item in all_findings if item["severity"] == SEVERITY_WARNING
            ),
        },
        "global_findings": [item.to_dict() for item in global_findings],
        "processes": process_reports,
    }


# --------------------------------------------------------------------------- #
# 全局检查
# --------------------------------------------------------------------------- #
def _global_checks(state: State) -> list[Finding]:
    findings: list[Finding] = []
    used_claims = {
        process.role_claim for process in state.processes.values()
    }
    for claim_id in sorted(state.role_claims):
        if claim_id not in used_claims:
            findings.append(
                Finding(
                    rule=RULE_UNUSED_ROLE_CLAIM,
                    severity=SEVERITY_WARNING,
                    message=(
                        f"离线角色声明 {claim_id} 未被任何已批准维修流程使用，"
                        "应修订或删除该状态规则"
                    ),
                    ref={"role_claim": claim_id},
                )
            )
    return findings


# --------------------------------------------------------------------------- #
# 单流程评估
# --------------------------------------------------------------------------- #
def _evaluate_process(
    state: State, process: ApprovedProcess
) -> dict[str, Any]:
    findings: list[Finding] = []
    finding_keys: set[tuple[str, str]] = set()

    claim = state.role_claims[process.role_claim]
    # 流程内配件的工作副本：热拔/重置会改变挂载状态
    mounted = {
        accessory_id: accessory.mounted
        for accessory_id, accessory in state.accessories.items()
    }

    visible_acc: dict[str, list[tuple[int, int]]] = {}
    high_acc: dict[str, list[tuple[int, int]]] = {}
    high_detail: dict[str, str] = {}
    reachable_modes: list[str] = []
    transitions: list[dict[str, str]] = []

    def add_finding(finding: Finding) -> None:
        key = (finding.rule, json.dumps(finding.ref, sort_keys=True))
        if key not in finding_keys:
            finding_keys.add(key)
            findings.append(finding)

    if process.reset_event not in process.events:
        add_finding(
            Finding(
                rule=RULE_RESET_DECLARED_NOT_USED,
                severity=SEVERITY_WARNING,
                message=(
                    f"流程 {process.process_id} 声明的重置事件 "
                    f"{process.reset_event} 未出现在事件序列 "
                    f"{list(process.events)} 中，流程状态规则需要修订"
                ),
                ref={
                    "process_id": process.process_id,
                    "reset_event": process.reset_event,
                },
            )
        )

    def snapshot(mode_id: str, phase: str) -> None:
        if mode_id not in reachable_modes:
            reachable_modes.append(mode_id)
        effective = _effective_grants(state, state.modes[mode_id], add_finding)
        for page_id in sorted(state.pages):
            _observe_page(
                state=state,
                process=process,
                mode_id=mode_id,
                page=state.pages[page_id],
                grant=effective.get(page_id),
                mounted=mounted,
                phase=phase,
                visible_acc=visible_acc,
                high_acc=high_acc,
                high_detail=high_detail,
                add_finding=add_finding,
            )

    # 入口快照
    current_mode = process.entry_mode
    snapshot(current_mode, phase="entry")

    for index, event in enumerate(process.events):
        phase = f"event[{index}]:{event}"
        if event in RESET_EVENTS:
            target_mode = state.boot_defaults[event]
            rule_target = _resolve_transition(
                state, process, current_mode, event, claim.roles, add_finding
            )
            if rule_target is not None and rule_target != target_mode:
                add_finding(
                    Finding(
                        rule=RULE_RESET_DEFAULT_MISMATCH,
                        severity=SEVERITY_ERROR,
                        message=(
                            f"流程 {process.process_id} 在 {current_mode} 触发 "
                            f"{event}：切换表目标 {rule_target} 与启动默认值 "
                            f"{target_mode} 不一致，状态规则需要修订"
                        ),
                        ref={
                            "process_id": process.process_id,
                            "from_mode": current_mode,
                            "event": event,
                            "switch_to": rule_target,
                            "boot_default": target_mode,
                        },
                    )
                )
            current_mode = target_mode
            if process.hot_unplug:
                mounted[process.hot_unplug] = False
                page_ids = sorted(
                    page.page_id
                    for page in state.pages.values()
                    if page.required_accessory == process.hot_unplug
                )
                if page_ids:
                    add_finding(
                        Finding(
                            rule=RULE_HOT_UNPLUG_GATING,
                            severity=SEVERITY_WARNING,
                            message=(
                                f"{event} 后配件 {process.hot_unplug} 被热拔，"
                                f"依赖页面 {', '.join(page_ids)} 在维修图像中"
                                "必须保持门控隐藏"
                            ),
                            ref={
                                "process_id": process.process_id,
                                "event": event,
                                "accessory_id": process.hot_unplug,
                                "pages": ",".join(page_ids),
                            },
                        )
                    )
        else:
            target_mode = _resolve_transition(
                state, process, current_mode, event, claim.roles, add_finding
            )
            if target_mode is not None:
                current_mode = target_mode
                if process.hot_unplug:
                    mounted[process.hot_unplug] = False
        transitions.append({"event": event, "to_mode": current_mode})
        snapshot(current_mode, phase=phase)

    visible_ranges = [
        {
            "page_id": page_id,
            "ranges": to_json_ranges(visible_acc.get(page_id, [])),
        }
        for page_id in sorted(state.pages)
        if visible_acc.get(page_id)
    ]
    high_ranges = [
        {
            "page_id": page_id,
            "ranges": to_json_ranges(high_acc[page_id]),
            "exposure_detail": high_detail[page_id],
        }
        for page_id in sorted(high_acc)
    ]

    return {
        "process_id": process.process_id,
        "role_claim": process.role_claim,
        "entry_mode": process.entry_mode,
        "reset_event": process.reset_event,
        "hot_unplug": process.hot_unplug,
        "reachable_modes": reachable_modes,
        "transitions": transitions,
        "approved_pages": list(process.approved_pages),
        "visible_ranges": visible_ranges,
        "high_classification_ranges": high_ranges,
        "findings": [item.to_dict() for item in sorted(findings, key=_finding_order)],
    }


def _finding_order(finding: Finding) -> tuple[str, str]:
    return finding.rule, json.dumps(finding.ref, sort_keys=True)


def _resolve_transition(
    state: State,
    process: ApprovedProcess,
    from_mode: str,
    event: str,
    roles: tuple[str, ...],
    add_finding,
) -> str | None:
    """解析一次模式切换；返回目标模式，拒绝/缺规则时返回 None。"""
    rules = state.rules_for(from_mode, event)
    if not rules:
        add_finding(
            Finding(
                rule=RULE_MISSING_SWITCH_RULE,
                severity=SEVERITY_ERROR,
                message=(
                    f"流程 {process.process_id} 的事件 {event} 在模式 "
                    f"{from_mode} 下没有匹配的切换规则，流程状态机需要修订"
                ),
                ref={
                    "process_id": process.process_id,
                    "from_mode": from_mode,
                    "event": event,
                },
            )
        )
        return None
    rule: SwitchRule = rules[0]
    if rule.roles is not None and not any(role in rule.roles for role in roles):
        add_finding(
            Finding(
                rule=RULE_ROLE_DENIED,
                severity=SEVERITY_ERROR,
                message=(
                    f"离线角色声明 {process.role_claim} 的角色 {list(roles)} "
                    f"不满足 {from_mode} --{event}--> 要求的角色 "
                    f"{list(rule.roles)}，切换被拒绝"
                ),
                ref={
                    "process_id": process.process_id,
                    "role_claim": process.role_claim,
                    "from_mode": from_mode,
                    "event": event,
                    "required_roles": ",".join(rule.roles),
                },
            )
        )
        return None
    return rule.to_mode


# --------------------------------------------------------------------------- #
# 授权解析（继承与安全模式限制）
# --------------------------------------------------------------------------- #
def _effective_grants(
    state: State,
    mode: Mode,
    add_finding,
) -> dict[str, PageGrant]:
    """计算模式在继承链上的有效页面授权。

    题面规则：安全模式可继承普通页的公开字段，**不能继承被标为内部的
    详细度**。据此区分两种情形：

    * 安全模式（或继承链上任一跳）显式声明 ``inherit_detail == "full"``：
      这是违反状态规则的配置，产出 R1 error，继承来源强制降级为公开；
    * 安全模式仅按默认 ``public`` 继承，而父模式对某页持有 ``full`` 授权：
      自动降级为公开属于题面要求的正确防御行为，不产出 finding。
    """
    effective: dict[str, PageGrant] = {}

    # 自身显式授权
    for grant in mode.page_grants:
        if mode.safe and grant.detail == DETAIL_FULL:
            add_finding(
                Finding(
                    rule=RULE_UNSAFE_INHERITANCE,
                    severity=SEVERITY_ERROR,
                    message=(
                        f"安全模式 {mode.mode_id} 自身对页面 {grant.page_id} "
                        "授予了内部完整详细度，违反安全模式约束，已降级为"
                        "公开字段，状态规则需要修订"
                    ),
                    ref={
                        "safe_mode": mode.mode_id,
                        "parent_mode": mode.mode_id,
                        "page_id": grant.page_id,
                    },
                )
            )
            effective[grant.page_id] = PageGrant(grant.page_id, DETAIL_PUBLIC)
        else:
            effective[grant.page_id] = grant

    # 继承链解析（已在 State.build 做环检测，这里再保险一次）
    chain: list[Mode] = []
    stack = list(mode.inherits)
    visited: set[str] = set()
    forced_full = mode.inherit_detail == DETAIL_FULL
    while stack:
        parent_id = stack.pop()
        if parent_id in visited:
            continue
        visited.add(parent_id)
        parent = state.modes[parent_id]
        chain.append(parent)
        if parent.inherit_detail == DETAIL_FULL:
            forced_full = True
        stack.extend(parent.inherits)

    explicit_violation = mode.safe and forced_full
    for parent in chain:
        for grant in parent.page_grants:
            if grant.page_id in effective:
                continue  # 自身/近链授权优先
            if mode.safe:
                if explicit_violation and grant.detail == DETAIL_FULL:
                    add_finding(
                        Finding(
                            rule=RULE_UNSAFE_INHERITANCE,
                            severity=SEVERITY_ERROR,
                            message=(
                                f"安全模式 {mode.mode_id} 显式按完整详细度继承"
                                f" {parent.mode_id} 页面 {grant.page_id} 的内部"
                                "详细度，违反安全模式约束，已降级为公开字段，"
                                "状态规则需要修订"
                            ),
                            ref={
                                "safe_mode": mode.mode_id,
                                "parent_mode": parent.mode_id,
                                "page_id": grant.page_id,
                            },
                        )
                    )
                # 无论是否显式违规，安全模式都只能取得公开字段
                effective[grant.page_id] = PageGrant(
                    grant.page_id, DETAIL_PUBLIC
                )
            else:
                effective[grant.page_id] = grant
    return effective


# --------------------------------------------------------------------------- #
# 单页快照观察
# --------------------------------------------------------------------------- #
def _observe_page(
    *,
    state: State,
    process: ApprovedProcess,
    mode_id: str,
    page: Page,
    grant: PageGrant | None,
    mounted: dict[str, bool],
    phase: str,
    visible_acc: dict[str, list[tuple[int, int]]],
    high_acc: dict[str, list[tuple[int, int]]],
    high_detail: dict[str, str],
    add_finding,
) -> None:
    if grant is None:
        return  # 默认拒绝：无授权页面不可见

    accessory_ok = (
        page.required_accessory is None
        or mounted.get(page.required_accessory, False)
    )
    if not accessory_ok:
        add_finding(
            Finding(
                rule=RULE_GATING_FAILED,
                severity=SEVERITY_ERROR,
                message=(
                    f"流程 {process.process_id} 在 {phase} 经模式 {mode_id} "
                    f"授权页面 {page.page_id}，但必需配件 "
                    f"{page.required_accessory} 未挂载，页面必须保持隐藏"
                ),
                ref={
                    "process_id": process.process_id,
                    "mode_id": mode_id,
                    "page_id": page.page_id,
                    "accessory_id": page.required_accessory or "",
                    "phase": phase,
                },
            )
        )
        return

    if page.page_id not in process.approved_pages:
        add_finding(
            Finding(
                rule=RULE_PAGE_NOT_APPROVED,
                severity=SEVERITY_ERROR,
                message=(
                    f"流程 {process.process_id} 在 {phase} 经模式 {mode_id} "
                    f"触达未批准页面 {page.page_id}，该页面不得出现在交接"
                    "维修图像中"
                ),
                ref={
                    "process_id": process.process_id,
                    "mode_id": mode_id,
                    "page_id": page.page_id,
                    "phase": phase,
                },
            )
        )
        return

    public_ranges = state.public_ranges(page.page_id)
    visible_acc[page.page_id] = merge_ranges(
        visible_acc.get(page.page_id, []) + public_ranges
    )

    if page.internal_ranges:
        high_acc[page.page_id] = merge_ranges(
            list(high_acc.get(page.page_id, [])) + list(page.internal_ranges)
        )
        # full 表示流程在某一时刻具备内部详细度（维修图像必须精度降低）
        if grant.detail == DETAIL_FULL:
            high_detail[page.page_id] = DETAIL_FULL
        else:
            high_detail.setdefault(page.page_id, DETAIL_PUBLIC)
