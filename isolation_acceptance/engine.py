"""离线验收核心引擎。

建模方式
========

变更单的一次执行被建模为事件偏序（happens-before DAG）上的事件序列：

* ``D:<batch>``      批次原子派发（同批步骤同拍派发，派发本身不改动边）；
* ``OK:<step>``      步骤成功完成，应用其 enable/disable 边效果；
* ``FAIL:<step>``    某个步骤单步失败，不应用其边效果；
* ``RB:<r>:<f>``     失败步骤 ``f`` 的回退范围中，对已完成步骤 ``r`` 的反向动作，
                     可与失败当时仍在途的其它已派发动作同拍完成（偏序只要求其在 FAIL 之后）。

偏序规则：

1. 批次派发先于该批所有步骤的完成/失败事件；
2. 步骤的有效前置（步骤级 ``requires`` ∪ 批次级 ``requires``）全部成功完成后，
   其所属批次才可派发；
3. 失败场景下 ``FAIL(f)`` 先于所有回退事件；失败前必须先派发的批次派发事件
   （``f`` 所属批次及其全部前置批次）先于 ``FAIL(f)``；
4. 失败后不再派发新批次；已派发（在途）步骤仍可完成，未派发步骤永不执行。

引擎对每个场景（1 个全成功场景 + 每个步骤各 1 个单步失败场景）做 BFS，
枚举偏序允许的全部合法线性化，每应用一个事件就校验全部约束。
BFS 保证首次发现的违反是 *事件数最少* 的异常序列；同层按事件 id 字典序展开，
保证最短序列并列时输出确定（字典序最小）。十条以内变更默认穷举，
状态数超过 ``state_cap`` 时该场景返回 ``inconclusive`` 并如实标注未穷举。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Tuple

from .model import Edge, Plan, Step
from .reachability import evaluate_constraints

DEFAULT_STATE_CAP = 200_000

_DISPATCH = "dispatch"
_OK = "ok"
_FAIL = "fail"
_ROLLBACK = "rollback"


@dataclass(frozen=True)
class _Event:
    eid: str
    kind: str
    label: str
    effect: Optional[Tuple[str, Edge]]
    batch_id: Optional[str] = None
    step_id: Optional[str] = None


@dataclass(frozen=True)
class ScenarioResult:
    """单个场景（全成功或某个单步失败）的验收结果。"""

    scenario: str
    status: str  # satisfied | anomaly | inconclusive
    sequence: Tuple[str, ...]
    violations: Tuple[Any, ...]
    states_explored: int
    checks: int
    representative_path: Tuple[str, ...]
    cap_reached: bool = False

    @property
    def is_anomaly(self) -> bool:
        return self.status == "anomaly"


@dataclass(frozen=True)
class AcceptanceResult:
    """整个变更单的验收结果。"""

    status: str  # satisfied | anomaly | inconclusive
    plan_step_count: int
    scenarios: Tuple[ScenarioResult, ...]
    initial_violations: Tuple[Any, ...] = ()
    anomaly: Optional[ScenarioResult] = None
    total_states: int = 0
    total_checks: int = 0
    state_cap: int = DEFAULT_STATE_CAP

    @property
    def exhausted(self) -> bool:
        """是否对全部场景完成了穷举（没有任何场景触及状态上限）。"""

        return all(not s.cap_reached for s in self.scenarios)

    # ------------------------------------------------------------------ #
    # 序列化
    # ------------------------------------------------------------------ #
    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "status": self.status,
            "step_count": self.plan_step_count,
            "exhausted": self.exhausted,
            "state_cap": self.state_cap,
            "totals": {
                "scenarios": len(self.scenarios),
                "states_explored": self.total_states,
                "constraint_checks": self.total_checks,
            },
            "scenarios": [
                {
                    "scenario": s.scenario,
                    "status": s.status,
                    "states_explored": s.states_explored,
                    "constraint_checks": s.checks,
                    "representative_path": list(s.representative_path),
                    "cap_reached": s.cap_reached,
                }
                for s in self.scenarios
            ],
        }
        if self.initial_violations:
            payload["initial_violations"] = [_constraint_dict(c) for c in self.initial_violations]
        if self.anomaly is not None:
            payload["anomaly"] = {
                "scenario": self.anomaly.scenario,
                "length": len(self.anomaly.sequence),
                "sequence": list(self.anomaly.sequence),
                "affected_constraints": [
                    _constraint_dict(c) for c in self.anomaly.violations
                ],
            }
        else:
            success = next((s for s in self.scenarios if s.scenario == "success"), None)
            if success is not None:
                payload["representative_success_path"] = list(success.representative_path)
        return payload


def _constraint_dict(constraint: Any) -> Dict[str, str]:
    return {
        "id": constraint.cid,
        "kind": constraint.kind,
        "src": constraint.src,
        "dst": constraint.dst,
        "description": constraint.describe(),
    }


# ---------------------------------------------------------------------- #
# 事件偏序构建
# ---------------------------------------------------------------------- #
def _step_label(step: Step) -> str:
    return f"{step.sid}({step.action} {step.src}->{step.dst})"


def _build_events(
    plan: Plan, failed_step: Optional[str]
) -> Tuple[Dict[str, _Event], Dict[str, FrozenSet[str]], Dict[str, str]]:
    """构建场景事件表、事件前置表、步骤 -> 所属批次 id 映射。"""

    events: Dict[str, _Event] = {}
    preds: Dict[str, FrozenSet[str]] = {}
    step_batch: Dict[str, str] = {}

    for batch in plan.batches:
        dispatch_id = f"D:{batch.bid}"
        events[dispatch_id] = _Event(
            eid=dispatch_id,
            kind=_DISPATCH,
            label=f"派发批次 {batch.bid}",
            effect=None,
            batch_id=batch.bid,
        )
        preds[dispatch_id] = frozenset()
        for step in batch.steps:
            step_batch[step.sid] = batch.bid
            if step.sid == failed_step:
                eid = f"FAIL:{step.sid}"
                events[eid] = _Event(
                    eid=eid,
                    kind=_FAIL,
                    label=f"步骤失败 {_step_label(step)}（边效果不应用）",
                    effect=None,
                    batch_id=batch.bid,
                    step_id=step.sid,
                )
            else:
                eid = f"OK:{step.sid}"
                events[eid] = _Event(
                    eid=eid,
                    kind=_OK,
                    label=f"步骤完成 {_step_label(step)}",
                    effect=(step.action, step.edge),
                    batch_id=batch.bid,
                    step_id=step.sid,
                )
            # 规则 1：先派发，后完成/失败。
            preds[eid] = frozenset({dispatch_id})

    # 规则 2：前置回执先于所属批次的派发。
    for step in plan.steps.values():
        dispatch_id = f"D:{step_batch[step.sid]}"
        prereq_events = frozenset(f"OK:{prereq}" for prereq in plan.effective_requires[step.sid])
        preds[dispatch_id] = preds[dispatch_id] | prereq_events

    if failed_step is not None:
        failing = plan.steps[failed_step]
        fail_id = f"FAIL:{failed_step}"

        # 规则 3：失败步骤所属批次及其全部传递前置批次的派发，先于 FAIL。
        ancestor_batches = _ancestor_batches(plan, step_batch[failed_step], step_batch)
        preds[fail_id] = preds[fail_id] | frozenset(
            f"D:{bid}" for bid in ancestor_batches
        )

        # 回退事件：对回退范围中每个已完成步骤生成反向动作。
        for target_id in sorted(failing.rollback):
            target = plan.steps[target_id]
            inverse_action, inverse_edge = target.inverse()
            rb_id = f"RB:{target_id}:{failed_step}"
            events[rb_id] = _Event(
                eid=rb_id,
                kind=_ROLLBACK,
                label=(
                    f"回退 {_step_label(target)}（失败步骤 {failed_step} 触发，"
                    f"执行 {inverse_action} {inverse_edge[0]}->{inverse_edge[1]}）"
                ),
                effect=(inverse_action, inverse_edge),
                step_id=target_id,
            )
            # 规则 3：回退严格发生在失败之后；目标步骤完成后回退才可应用。
            preds[rb_id] = frozenset({fail_id, f"OK:{target_id}"})

    return events, preds, step_batch


def _ancestor_batches(
    plan: Plan, batch_id: str, step_batch: Mapping[str, str]
) -> FrozenSet[str]:
    """返回批次自身 + 经有效前置回执可达的全部传递前置批次。"""

    result = {batch_id}
    stack = [batch_id]
    while stack:
        current = stack.pop()
        batch = next(b for b in plan.batches if b.bid == current)
        prereq_steps = set(batch.requires)
        for step in batch.steps:
            prereq_steps.update(plan.effective_requires[step.sid])
        for prereq in prereq_steps:
            prereq_batch = step_batch[prereq]
            if prereq_batch not in result:
                result.add(prereq_batch)
                stack.append(prereq_batch)
    return frozenset(result)


def _apply_effect(edges: FrozenSet[Edge], event: _Event) -> FrozenSet[Edge]:
    if event.effect is None:
        return edges
    action, edge = event.effect
    if action == "enable":
        return edges | {edge}
    if edge in edges:
        return edges - {edge}
    return edges


# ---------------------------------------------------------------------- #
# 单场景 BFS 穷举
# ---------------------------------------------------------------------- #
@dataclass
class _BfsState:
    edges: FrozenSet[Edge]
    dispatched: FrozenSet[str]          # 已派发批次 id
    completed: FrozenSet[str]          # 已成功完成步骤 id
    occurred: FrozenSet[str]           # 已发生事件 id
    failed: Optional[str]
    path: Tuple[str, ...]

    def key(self) -> Tuple[Any, ...]:
        return (self.edges, self.dispatched, self.completed, self.failed)


def verify_scenario(
    plan: Plan, failed_step: Optional[str] = None, state_cap: int = DEFAULT_STATE_CAP
) -> ScenarioResult:
    """穷举单个场景；返回满足、最短异常或未穷举结论。"""

    scenario = "success" if failed_step is None else f"failure:{failed_step}"
    events, preds, step_batch = _build_events(plan, failed_step)

    # 初始状态本身违反约束：长度为 0 的异常序列。
    initial_violations = evaluate_constraints(plan.initial_edges, plan.constraints)
    if initial_violations:
        return ScenarioResult(
            scenario=scenario,
            status="anomaly",
            sequence=(),
            violations=tuple(initial_violations),
            states_explored=1,
            checks=1,
            representative_path=(),
        )

    initial = _BfsState(
        edges=plan.initial_edges,
        dispatched=frozenset(),
        completed=frozenset(),
        occurred=frozenset(),
        failed=None,
        path=(),
    )
    seen = {initial.key()}
    queue = deque([initial])
    checks = 1
    states = 1
    cap_reached = False
    longest_path: Tuple[str, ...] = ()

    while queue:
        state = queue.popleft()
        # 每个出队状态都参与“最长代表路径”更新，保证满足场景也能拿到完整路径。
        if len(state.path) > len(longest_path):
            longest_path = state.path
        eligible = _eligible_events(plan, events, preds, step_batch, state)

        if not eligible:
            continue

        for event in eligible:
            new_edges = _apply_effect(state.edges, event)
            checks += 1
            violations = evaluate_constraints(new_edges, plan.constraints)
            new_path = state.path + (event.eid,)
            if violations:
                # BFS + 同层字典序展开：这是最短且字典序最小的异常序列。
                return ScenarioResult(
                    scenario=scenario,
                    status="anomaly",
                    sequence=new_path,
                    violations=tuple(violations),
                    states_explored=states,
                    checks=checks,
                    representative_path=new_path,
                )

            new_dispatched = state.dispatched
            new_completed = state.completed
            new_failed = state.failed
            if event.kind == _DISPATCH:
                new_dispatched = state.dispatched | {event.batch_id}
            elif event.kind == _OK:
                new_completed = state.completed | {event.step_id}
            elif event.kind == _FAIL:
                new_failed = event.step_id

            new_state = _BfsState(
                edges=new_edges,
                dispatched=new_dispatched,
                completed=new_completed,
                occurred=state.occurred | {event.eid},
                failed=new_failed,
                path=new_path,
            )
            key = new_state.key()
            if key in seen:
                continue
            states += 1
            if states > state_cap:
                cap_reached = True
                continue
            seen.add(key)
            queue.append(new_state)

    status = "inconclusive" if cap_reached else "satisfied"
    return ScenarioResult(
        scenario=scenario,
        status=status,
        sequence=(),
        violations=(),
        states_explored=states,
        checks=checks,
        representative_path=longest_path,
        cap_reached=cap_reached,
    )


def _eligible_events(
    plan: Plan,
    events: Mapping[str, _Event],
    preds: Mapping[str, FrozenSet[str]],
    step_batch: Mapping[str, str],
    state: _BfsState,
) -> List[_Event]:
    """当前状态下满足偏序与失败中止语义的全部可发生事件（按 id 字典序）。"""

    aborted = state.failed is not None
    eligible: List[_Event] = []

    for eid in sorted(events):
        event = events[eid]
        # 偏序前置必须全部已发生。
        if not preds[eid] <= state.occurred:
            continue

        if event.kind == _DISPATCH:
            # 规则 4：失败后不再派发新批次。
            if aborted or event.batch_id in state.dispatched:
                continue
        elif event.kind == _OK:
            sid = event.step_id
            # 批次已派发且尚未完成；失败后仅在途步骤可继续完成。
            if step_batch[sid] not in state.dispatched or sid in state.completed:
                continue
        elif event.kind == _FAIL:
            if state.failed is not None or step_batch[event.step_id] not in state.dispatched:
                continue
        elif event.kind == _ROLLBACK:
            # 仅回退真正生效（成功完成）的步骤；前置已保证 FAIL 已发生。
            target_id = event.step_id
            if target_id not in state.completed:
                continue
        eligible.append(event)

    return eligible


# ---------------------------------------------------------------------- #
# 整体验收
# ---------------------------------------------------------------------- #
def verify_plan(
    plan: Plan | Mapping[str, Any], state_cap: int = DEFAULT_STATE_CAP
) -> AcceptanceResult:
    """验收整个变更单。

    枚举 1 个全成功场景与每个步骤各 1 个单步失败场景（共 ``n+1`` 个），
    覆盖所有合法并发完成顺序与失败/回退同拍交错。任一场景发现违反即返回
    :attr:`AcceptanceResult.anomaly`（取事件数最短、字典序最小者）；
    全部满足且未触顶时 ``status == "satisfied"``；触顶则为 ``inconclusive``。
    """

    if not isinstance(plan, Plan):
        from .model import parse_plan

        plan = parse_plan(plan)

    # 初始状态违例独立判定一次，所有场景共享同一初始图。
    initial_violations = tuple(
        evaluate_constraints(plan.initial_edges, plan.constraints)
    )

    scenario_names = ["success"] + [f"failure:{sid}" for sid in sorted(plan.steps)]
    results: List[ScenarioResult] = []
    for name in scenario_names:
        failed_step = None if name == "success" else name.split(":", 1)[1]
        results.append(verify_scenario(plan, failed_step=failed_step, state_cap=state_cap))

    anomalies = [r for r in results if r.is_anomaly]
    if initial_violations:
        # 初始状态违例优先级最高：零事件异常序列。
        chosen = ScenarioResult(
            scenario="initial",
            status="anomaly",
            sequence=(),
            violations=initial_violations,
            states_explored=0,
            checks=1,
            representative_path=(),
        )
        status = "anomaly"
    elif anomalies:
        # 并列最短时：成功场景优先于失败场景（更直接的验收反例），
        # 其余按场景名字典序；序列内部已由 BFS 同层字典序展开保证确定性。
        chosen = min(
            anomalies,
            key=lambda r: (
                len(r.sequence),
                0 if r.scenario == "success" else 1,
                r.scenario,
                r.sequence,
            ),
        )
        status = "anomaly"
    elif any(r.cap_reached for r in results):
        chosen = None
        status = "inconclusive"
    else:
        chosen = None
        status = "satisfied"

    return AcceptanceResult(
        status=status,
        plan_step_count=plan.step_count,
        scenarios=tuple(results),
        initial_violations=initial_violations,
        anomaly=chosen,
        total_states=sum(r.states_explored for r in results),
        total_checks=sum(r.checks for r in results),
        state_cap=state_cap,
    )


def explain_sequence(plan: Plan, sequence: Tuple[str, ...]) -> List[Dict[str, Any]]:
    """把异常/代表事件序列重放为分阶段明细（每阶段的边集合与约束违反）。

    供需要“各阶段仍满足约束”证据的调用方使用；仅做离线重放，不重新枚举。
    """

    events, _preds, _step_batch = _build_events(plan, None)
    # 失败场景的 FAIL/RB 事件不在成功事件表里：按需补建一次失败事件表。
    fail_source = next(
        (eid.split(":", 1)[1] for eid in sequence if eid.startswith("FAIL:")), None
    )
    if fail_source is not None:
        events, _preds, _step_batch = _build_events(plan, fail_source)
    edges = plan.initial_edges

    def edge_list(current: FrozenSet[Edge]) -> List[List[str]]:
        return [list(edge) for edge in sorted(current)]

    phases: List[Dict[str, Any]] = [
        {
            "event": None,
            "label": "初始状态",
            "active_edges": edge_list(edges),
            "violations": [
                _constraint_dict(c)
                for c in evaluate_constraints(edges, plan.constraints)
            ],
        }
    ]
    for eid in sequence:
        if eid not in events:
            raise KeyError(f"事件 {eid} 不属于该计划/场景")
        event = events[eid]
        edges = _apply_effect(edges, event)
        phases.append(
            {
                "event": eid,
                "label": event.label,
                "active_edges": edge_list(edges),
                "violations": [
                    _constraint_dict(c)
                    for c in evaluate_constraints(edges, plan.constraints)
                ],
            }
        )
    return phases
