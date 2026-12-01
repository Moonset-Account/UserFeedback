"""Exact minimax solver for the adaptive investigation decision tree.

The search is a finite-horizon minimax dynamic program over *belief states*.

A state captures everything that can affect future decisions and costs:

* ``belief`` -- the scenarios still consistent with all *truthful* observations
  so far (a lost result constrains nothing);
* ``rounds_used`` -- number of rounds already executed (budget
  ``instance.max_rounds``);
* ``last_images`` -- the most recent image on each slot (drives cold/hot
  affinity cost);
* ``loss_used`` -- whether the single allowed result loss has already occurred
  on this path (after that, child observations contain no ``LOST`` symbol).

At each state the solver enumerates every legal round batch (up to
``(configs+idle)^slots``) and, for each batch, every observation tuple that
can arise from a scenario in the belief together with zero or one loss at any
occupied slot.  The batch value is the current parallel-round duration plus
the worst optimal remaining cost over its observation children.  The state
value is the minimum batch value.  Memoisation makes the exhaustive search
fast inside the stated envelope (``<=6`` configs, ``<=4`` conditions,
``<=3`` rounds, ``<=2`` slots).

The returned tree is an explicit policy tree: every :class:`DecisionNode`
fixes its whole batch before its ``children`` (keyed by the round's
:class:`Observation`) are known.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .cost import all_batches, time_round
from .matrix import EquivalenceClass, OutcomeMatrix, build_outcome_matrix, equivalence_classes, observability_report
from .model import (
    NORMAL_ID,
    BuildStatus,
    Instance,
    Observation,
)

INF = float("inf")


# ---------------------------------------------------------------------------
# Tree node types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Diagnosis:
    """The conclusion committed at a leaf."""

    label_id: str
    scenario_ids: tuple[str, ...]
    condition_ids: tuple[str, ...]
    is_normal: bool
    inseparable: bool

    def display(self) -> str:
        if self.is_normal and len(self.scenario_ids) == 1:
            return "NORMAL (all builds pass)"
        names = []
        for sid in self.scenario_ids:
            names.append("all-normal" if sid == NORMAL_ID else f"condition {sid}")
        text = " + ".join(names)
        if self.inseparable:
            return f"INDISTINGUISHABLE CLASS [{text}]"
        return f"DIAGNOSIS {text}"


@dataclass
class LeafNode:
    diagnosis: Diagnosis
    depth: int

    kind: str = "leaf"


@dataclass
class DecisionNode:
    round_index: int
    batch: tuple[str | None, ...]
    children: dict[Observation, "Node"]
    worst_time: float
    batch_cost: float

    kind: str = "decision"


Node = DecisionNode | LeafNode


@dataclass
class SolveStats:
    states_visited: int = 0
    states_memo_hit: int = 0
    batches_evaluated: int = 0
    observation_edges: int = 0
    max_depth: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "states_visited": self.states_visited,
            "states_memo_hit": self.states_memo_hit,
            "batches_evaluated": self.batches_evaluated,
            "observation_edges": self.observation_edges,
            "max_depth": self.max_depth,
        }


@dataclass
class SolveResult:
    instance: Instance
    tree: Node
    optimal_worst_time: float
    feasible: bool
    identify_mode: str
    allow_duplicate_configs: bool
    classes: tuple[EquivalenceClass, ...]
    inseparable_groups: tuple[tuple[str, ...], ...]
    observability: tuple[Any, ...]
    stats: SolveStats

    @property
    def fully_identifiable(self) -> bool:
        """True iff every scenario has a unique full outcome vector."""
        return all(cls.is_singleton for cls in self.classes)

    def render(self) -> str:
        return render_tree(self.tree, self.instance)

    def to_dict(self) -> dict[str, Any]:
        return tree_to_dict(self.tree)


# ---------------------------------------------------------------------------
# Solver
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _State:
    belief: frozenset[str]
    rounds_used: int
    last_images: tuple[str | None, ...]
    loss_used: bool


class _MinimaxSolver:
    def __init__(self, instance: Instance, identify_mode: str, allow_duplicate_configs: bool):
        self.inst = instance
        self.mode = identify_mode
        self.allow_duplicate_configs = allow_duplicate_configs
        self.matrix: OutcomeMatrix = build_outcome_matrix(instance)
        self.classes = equivalence_classes(self.matrix)
        self.scenario_class: dict[str, EquivalenceClass] = {}
        for cls in self.classes:
            for sid in cls.scenario_ids:
                self.scenario_class[sid] = cls
        self.batches = all_batches(
            instance, allow_duplicate_configs=allow_duplicate_configs
        )
        self.memo: dict[_State, tuple[Node, float]] = {}
        self.stats = SolveStats()

    # -- terminal / labels --------------------------------------------------
    def _terminal_diagnosis(self, belief: frozenset[str]) -> Diagnosis | None:
        if self.mode == "scenario":
            if len(belief) == 1:
                return self._diagnosis(tuple(sorted(belief)))
            return None
        # class mode: terminal once the belief sits inside one equivalence class
        any_sid = next(iter(belief))
        cls = self.scenario_class[any_sid]
        if all(sid in cls.scenario_ids for sid in belief):
            return self._diagnosis(cls.scenario_ids)
        return None

    def _diagnosis(self, scenario_ids: tuple[str, ...]) -> Diagnosis:
        sids = tuple(sorted(scenario_ids))
        cond_ids = tuple(s for s in sids if s != NORMAL_ID)
        return Diagnosis(
            label_id=("" if len(sids) == 1 else "class:") + "+".join(sids),
            scenario_ids=sids,
            condition_ids=cond_ids,
            is_normal=NORMAL_ID in sids,
            inseparable=len(sids) > 1,
        )

    # -- observation expansion ---------------------------------------------
    def _child_observations(
        self, state: _State, batch: tuple[str | None, ...]
    ) -> dict[Observation, frozenset[str]]:
        groups: dict[Observation, set[str]] = {}
        for sid in state.belief:
            truth_entries: list[BuildStatus | None] = []
            for cid in batch:
                if cid is None:
                    truth_entries.append(None)
                else:
                    truth_entries.append(self.matrix.observation(sid, cid))
            truth = Observation(truth_entries)
            groups.setdefault(truth, set()).add(sid)

            if not state.loss_used:
                for j, cid in enumerate(batch):
                    if cid is None:
                        continue
                    entries = list(truth_entries)
                    entries[j] = BuildStatus.LOST
                    lost_obs = Observation(entries)
                    groups.setdefault(lost_obs, set()).add(sid)
        # Deterministic edge order regardless of hash-randomised set iteration.
        return {
            obs: frozenset(sids)
            for obs, sids in sorted(groups.items(), key=lambda kv: _obs_sort_key(kv[0]))
        }

    # -- main recursion -----------------------------------------------------
    def solve_state(self, state: _State) -> tuple[Node, float]:
        cached = self.memo.get(state)
        if cached is not None:
            self.stats.states_memo_hit += 1
            return cached
        self.stats.states_visited += 1

        diag = self._terminal_diagnosis(state.belief)
        if diag is not None:
            leaf = LeafNode(diagnosis=diag, depth=state.rounds_used)
            self.memo[state] = (leaf, 0.0)
            self.stats.max_depth = max(self.stats.max_depth, state.rounds_used)
            return leaf, 0.0

        if state.rounds_used >= self.inst.max_rounds:
            # Budget exhausted with unresolved belief.
            self.memo[state] = (None, INF)  # type: ignore[assignment]
            return None, INF  # type: ignore[return-value]

        best_node: DecisionNode | None = None
        best_value = INF
        best_index = -1

        for bi, batch in enumerate(self.batches):
            self.stats.batches_evaluated += 1
            timing = time_round(
                self.inst, batch, state.last_images, round_index=state.rounds_used
            )
            obs_groups = self._child_observations(state, batch)
            self.stats.observation_edges += len(obs_groups)

            children: dict[Observation, Node] = {}
            worst_child = 0.0
            feasible = True
            for obs, child_belief in obs_groups.items():
                child_loss = state.loss_used or bool(obs.lost_positions)
                child_state = _State(
                    belief=child_belief,
                    rounds_used=state.rounds_used + 1,
                    last_images=timing.last_images,
                    loss_used=child_loss,
                )
                child_node, child_value = self.solve_state(child_state)
                if child_value == INF or child_node is None:
                    feasible = False
                    break
                children[obs] = child_node
                if child_value > worst_child:
                    worst_child = child_value

            if not feasible:
                continue

            batch_value = timing.duration + worst_child
            # Deterministic tie-break: canonical batch enumeration order.
            if batch_value < best_value or (
                batch_value == best_value and bi < best_index
            ) or best_node is None:
                best_value = batch_value
                best_index = bi
                best_node = DecisionNode(
                    round_index=state.rounds_used,
                    batch=batch,
                    children=children,
                    worst_time=batch_value,
                    batch_cost=timing.duration,
                )

        if best_node is None:
            self.memo[state] = (None, INF)  # type: ignore[assignment]
            return None, INF  # type: ignore[return-value]

        self.memo[state] = (best_node, best_value)
        return best_node, best_value

    def run(self) -> SolveResult:
        root_state = _State(
            belief=frozenset(self.inst.scenario_ids),
            rounds_used=0,
            last_images=(None,) * self.inst.slots,
            loss_used=False,
        )
        root, value = self.solve_state(root_state)
        feasible = root is not None and value != INF
        inseparable = tuple(
            cls.scenario_ids for cls in self.classes if not cls.is_singleton
        )
        obs = observability_report(self.inst, self.matrix, self.classes)
        return SolveResult(
            instance=self.inst,
            tree=root,  # type: ignore[arg-type]
            optimal_worst_time=value if feasible else INF,
            feasible=feasible,
            identify_mode=self.mode,
            allow_duplicate_configs=self.allow_duplicate_configs,
            classes=self.classes,
            inseparable_groups=inseparable,
            observability=obs,
            stats=self.stats,
        )


def solve(
    instance: Instance,
    *,
    identify: str = "class",
    allow_duplicate_configs: bool = True,
) -> SolveResult:
    """Find the minimum-worst-case-time adaptive decision tree.

    Parameters
    ----------
    instance:
        The investigation inputs (configs, conditions, image times, ...).
    identify:
        ``"class"`` (default) terminates at maximal observationally-equivalent
        scenario classes, so structurally inseparable conditions are reported
        instead of making the solve fail.  ``"scenario"`` requires a unique
        scenario id at every leaf and is infeasible when conditions share the
        same outcome vector over the allowed configs.
    allow_duplicate_configs:
        If true (default) the two slots of a round may run the same config
        (useful as in-round redundancy against the single allowed loss).  If
        false, each round uses distinct configs; repeats across rounds are
        still allowed for loss recovery.
    """
    if identify not in ("class", "scenario"):
        raise ValueError(f"identify must be 'class' or 'scenario', got {identify!r}")
    solver = _MinimaxSolver(
        instance,
        identify_mode=identify,
        allow_duplicate_configs=allow_duplicate_configs,
    )
    return solver.run()


# ---------------------------------------------------------------------------
# Serialisation / rendering
# ---------------------------------------------------------------------------

_STATUS_GLYPH = {
    BuildStatus.SUCCESS: "PASS",
    BuildStatus.FAILURE: "FAIL",
    BuildStatus.LOST: "LOST",
}


def _obs_key(obs: Observation) -> str:
    return "|".join("-" if e is None else _STATUS_GLYPH[e] for e in obs)


def _obs_sort_key(obs: Observation) -> tuple[str, ...]:
    # All entries become strings (idle -> ""), so sorting never mixes types.
    return tuple("" if e is None else e.value for e in obs)


def tree_to_dict(node: Node) -> dict[str, Any]:
    if isinstance(node, LeafNode):
        return {
            "kind": "leaf",
            "depth": node.depth,
            "diagnosis": {
                "label": node.diagnosis.label_id,
                "scenarios": list(node.diagnosis.scenario_ids),
                "conditions": list(node.diagnosis.condition_ids),
                "normal": node.diagnosis.is_normal,
                "inseparable": node.diagnosis.inseparable,
                "text": node.diagnosis.display(),
            },
            "worst_time": 0.0,
        }
    return {
        "kind": "decision",
        "round": node.round_index,
        "batch": list(node.batch),
        "batch_cost": node.batch_cost,
        "worst_time": node.worst_time,
        "children": [
            {"observation": list(obs), "edge": _obs_key(obs), "tree": tree_to_dict(child)}
            for obs, child in sorted(
                node.children.items(), key=lambda kv: _obs_key(kv[0])
            )
        ],
    }


def render_tree(node: Node, instance: Instance | None = None, *, indent: int = 0) -> str:
    """Render the policy tree as indented ASCII text (used by demos/reports)."""
    pad = "  " * indent
    lines: list[str] = []
    if isinstance(node, LeafNode):
        lines.append(f"{pad}● LEAF depth={node.depth} -> {node.diagnosis.display()}")
        return "\n".join(lines)

    batch_desc_parts = []
    for j, cid in enumerate(node.batch):
        if cid is None:
            batch_desc_parts.append(f"slot{j}=IDLE")
        elif instance is not None:
            cfg = instance.config(cid)
            prof = instance.image_times[cfg.image]
            batch_desc_parts.append(
                f"slot{j}={cid}[img={cfg.image},cold={prof.cold},hot={prof.hot}]"
            )
        else:
            batch_desc_parts.append(f"slot{j}={cid}")
    lines.append(
        f"{pad}◆ ROUND {node.round_index + 1} (round_index={node.round_index}) "
        f"batch_cost={node.batch_cost:g}s worst_remaining={node.worst_time:g}s"
    )
    lines.append(f"{pad}  BATCH: " + " ; ".join(batch_desc_parts))
    for obs, child in sorted(node.children.items(), key=lambda kv: _obs_key(kv[0])):
        lines.append(f"{pad}  └─ observe [{_obs_key(obs)}]:")
        lines.append(render_tree(child, instance, indent=indent + 3))
    return "\n".join(lines)
