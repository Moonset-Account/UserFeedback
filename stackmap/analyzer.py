"""Stack-map verification engine.

Algorithm overview
------------------
1. Lower the labeled flat instruction list into basic blocks (a label marks a
   block entry).  Build the static CFG including normal fall-through / jump
   edges and the selected exception edge for every throwable call.
2. Run a deterministic worklist fixpoint over block-entry :class:`Frame`\\ s.
   Merges implement the spec rules: stack heights must agree, reference
   types join at the nearest common ancestor, and a local slot is
   ``written`` only when every incoming path wrote it (otherwise the merged
   slot is ``unwritten``/``mixed``).  The loop iterates until no frame
   changes.
3. Run a strict instruction-level validation over the final frames
   (stack underflow, operand types, definite assignment, slot bounds,
   store constraints).
4. Collect every conflict with an entry->conflict path; the top-level
   :func:`verify` raises :class:`VerificationRejected` on the first
   deterministically chosen conflict.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Mapping

from .errors import (
    Conflict,
    KIND_BAD_SLOT,
    KIND_LOCAL_TYPE,
    KIND_STACK_HEIGHT,
    KIND_STACK_UNDERFLOW,
    KIND_TYPE_MERGE,
    KIND_TYPE_MISMATCH,
    KIND_UNINITIALIZED_LOCAL,
    PathStep,
    ProgramSpecError,
    VerificationRejected,
)
from .model import (
    CONDITIONAL_OPS,
    LOAD_STORE_OPS,
    MIXED,
    RETURN_OPS,
    THROWING_OPS,
    UNWRITTEN,
    LocalStatus,
    OP_ALOAD,
    OP_ASTORE,
    OP_CALL,
    OP_GOTO,
    OP_ICONST,
    OP_ILOAD,
    OP_ISTORE,
    OP_IRETURN,
    OP_ARETURN,
    OP_NEW,
    OP_RETURN,
    IF_CMP_OPS,
    IF_ZERO_OPS,
    Frame,
    Instruction,
    LocalState,
    Program,
    written,
)
from .types import (
    INT,
    THROWABLE_NAME,
    PrimitiveType,
    RefType,
    Type,
    TypeJoinError,
    UNKNOWN,
    join_types,
)

# Arithmetic stack effects: opcode -> (number of int operands consumed).
_ARITH_BINARY = {
    "iadd": 2,
    "isub": 2,
    "imul": 2,
    "idiv": 2,
    "irem": 2,
}
_ARITH_UNARY = {"ineg": 1}

_MAX_WORKLIST_POPS = 200_000


# ---------------------------------------------------------------------------
# Block decomposition
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BlockInfo:
    label: str
    order: int
    start: int  # global instruction index (inclusive)
    end: int    # global instruction index (exclusive)
    insns: tuple[Instruction, ...]

    def position_of(self, global_index: int) -> int:
        return global_index - self.start


def partition_blocks(program: Program) -> list[BlockInfo]:
    """Split the flat instruction list at every label."""
    insns = program.instructions
    blocks: list[BlockInfo] = []
    cur_label: str | None = None
    cur_start = 0

    for i, ins in enumerate(insns):
        if ins.label is not None:
            if cur_label is None:
                # Unlabeled prefix before the first label: the implicit entry.
                if i > 0:
                    blocks.append(
                        BlockInfo(
                            label=program.entry,
                            order=len(blocks),
                            start=0,
                            end=i,
                            insns=tuple(insns[0:i]),
                        )
                    )
            else:
                blocks.append(
                    BlockInfo(
                        label=cur_label,
                        order=len(blocks),
                        start=cur_start,
                        end=i,
                        insns=tuple(insns[cur_start:i]),
                    )
                )
            cur_label = ins.label
            cur_start = i

    if cur_label is None:
        blocks.append(
            BlockInfo(
                label=program.entry,
                order=len(blocks),
                start=0,
                end=len(insns),
                insns=tuple(insns),
            )
        )
    else:
        blocks.append(
            BlockInfo(
                label=cur_label,
                order=len(blocks),
                start=cur_start,
                end=len(insns),
                insns=tuple(insns[cur_start:]),
            )
        )
    return blocks


# ---------------------------------------------------------------------------
# Handler selection and path evidence
# ---------------------------------------------------------------------------

class HandlerSelector:
    def __init__(self, program: Program, blocks: list[BlockInfo]) -> None:
        self.program = program
        label_index = program.label_index()
        self._resolve: dict[str, int] = {}
        for label, idx in label_index.items():
            self._resolve[label] = idx
        if program.instructions and program.instructions[0].label is None:
            self._resolve.setdefault(program.entry, 0)

        self.range_spans: list[tuple[int, int, Any]] = []
        for r in program.ranges:
            if r.start not in self._resolve or r.end not in self._resolve:
                # Program.from_spec already validates; defensive fallback.
                continue
            self.range_spans.append(
                (self._resolve[r.start], self._resolve[r.end], r)
            )

    def select(self, global_index: int, thrown: Type):
        """Return the first matching range in declaration order, or None."""
        hier = self.program.hierarchy
        for start, end, r in self.range_spans:
            if not (start <= global_index < end):
                continue
            if r.catch_type is None:
                return r
            if hier.is_assignable(thrown, r.catch_type):
                return r
        return None


class PathFinder:
    """Builds entry->conflict evidence paths over the static CFG."""

    def __init__(self, program: Program, blocks: list[BlockInfo], selector: HandlerSelector):
        self.program = program
        self.blocks = blocks
        self.block_by_label = {b.label: b for b in blocks}
        self.pos_in_block: dict[int, int] = {}
        for b in blocks:
            for j, ins in enumerate(b.insns):
                self.pos_in_block[ins.index] = j

        self.adj: dict[str, list[tuple[str, str, int]]] = {b.label: [] for b in blocks}
        for b in blocks:
            last = b.insns[-1]
            for ins in b.insns:
                if ins.op in CONDITIONAL_OPS and ins.target:
                    self.adj[b.label].append((ins.target, f"branch:{ins.op}", ins.index))
                elif ins.op == OP_GOTO and ins.target:
                    self.adj[b.label].append((ins.target, "goto", ins.index))
                elif ins.op in THROWING_OPS:
                    thrown = ins.throws or RefType(THROWABLE_NAME)
                    rng = selector.select(ins.index, thrown)
                    if rng is not None:
                        self.adj[b.label].append(
                            (rng.handler, f"exception:{rng.start}..{rng.end}", ins.index)
                        )
            if last.op not in (OP_GOTO,) and last.op not in RETURN_OPS:
                if b.order + 1 < len(blocks):
                    nxt = blocks[b.order + 1]
                    self.adj[b.label].append((nxt.label, "fallthrough", last.index))

        self.parent: dict[str, tuple[str, str, int] | None] = {program.entry: None}
        queue: deque[str] = deque([program.entry])
        while queue:
            u = queue.popleft()
            for v, via, gidx in self.adj.get(u, ()):  # type: ignore[union-attr]
                if v not in self.parent:
                    self.parent[v] = (u, via, gidx)
                    queue.append(v)

    def _edges_to(self, label: str) -> list[tuple[str, str, str, int]]:
        """Ordered ``(src, dst, via, site_global_index)`` edges entry -> label."""
        reversed_edges: list[tuple[str, str, str, int]] = []
        cur = label
        seen: set[str] = set()
        while cur in self.parent and self.parent[cur] is not None:
            if cur in seen:  # pragma: no cover - CFG is finite
                break
            seen.add(cur)
            src, via, gidx = self.parent[cur]  # type: ignore[misc]
            reversed_edges.append((src, cur, via, gidx))
            cur = src
        reversed_edges.reverse()
        return reversed_edges

    def path_for_instruction(self, block_label: str, ins: Instruction) -> tuple[PathStep, ...]:
        steps: list[PathStep] = []
        for src, dst, via, gidx in self._edges_to(block_label):
            site = self.program.instructions[gidx]
            steps.append(
                PathStep(
                    block=src,
                    instruction=self.pos_in_block.get(gidx),
                    op=site.op,
                    via=via,
                )
            )
        steps.append(
            PathStep(
                block=block_label,
                instruction=self.pos_in_block.get(ins.index),
                op=ins.op,
            )
        )
        return tuple(steps)

    def path_for_merge(
        self,
        source_label: str,
        site: Instruction | None,
        target_label: str,
        via: str,
    ) -> tuple[PathStep, ...]:
        steps: list[PathStep] = []
        for src, dst, edge_via, gidx in self._edges_to(source_label):
            edge_ins = self.program.instructions[gidx]
            steps.append(
                PathStep(
                    block=src,
                    instruction=self.pos_in_block.get(gidx),
                    op=edge_ins.op,
                    via=edge_via,
                )
            )
        if site is not None:
            steps.append(
                PathStep(
                    block=source_label,
                    instruction=self.pos_in_block.get(site.index),
                    op=site.op,
                    via=f"merge-edge:{via}->{target_label}",
                )
            )
        steps.append(PathStep(block=target_label, note="merge at block entry"))
        return tuple(steps)

    def block_order(self, label: str) -> int:
        b = self.block_by_label.get(label)
        return b.order if b else 10**9


# ---------------------------------------------------------------------------
# Merge lattice
# ---------------------------------------------------------------------------

@dataclass
class MergeOutcome:
    frame: Frame
    conflicts: list[Conflict] = field(default_factory=list)


def merge_frames(
    old: Frame,
    cand: Frame,
    hierarchy,
    path_finder: PathFinder,
    *,
    target_label: str,
    source_label: str,
    site: Instruction | None,
    via: str,
    witnesses: dict[tuple[str, int], tuple[str, Instruction | None, str]] | None = None,
) -> MergeOutcome:
    conflicts: list[Conflict] = []

    # ---- stack height -----------------------------------------------------
    if len(old.stack) != len(cand.stack):
        path = path_finder.path_for_merge(source_label, site, target_label, via)
        conflicts.append(
            Conflict(
                kind=KIND_STACK_HEIGHT,
                message=(
                    f"stack height mismatch at merge into {target_label!r}: "
                    f"existing incoming path has {len(old.stack)} operand(s), "
                    f"new path from {source_label!r} has {len(cand.stack)}"
                ),
                path=path,
                block=target_label,
                details={
                    "expected_height": len(old.stack),
                    "actual_height": len(cand.stack),
                    "source_block": source_label,
                    "edge": via,
                },
            )
        )
        # Recovery: keep the previously merged stack; locals still merge.
        merged_stack = old.stack
    else:
        merged_stack: list[Type] = []
        for i, (ta, tb) in enumerate(zip(old.stack, cand.stack)):
            try:
                merged_stack.append(join_types(ta, tb, hierarchy))
            except (TypeJoinError, ProgramSpecError) as exc:
                path = path_finder.path_for_merge(source_label, site, target_label, via)
                conflicts.append(
                    Conflict(
                        kind=KIND_TYPE_MERGE,
                        message=(
                            f"incompatible stack types at {target_label!r} slot {i}: "
                            f"{ta} vs {tb} ({exc})"
                        ),
                        path=path,
                        block=target_label,
                        details={
                            "position": i,
                            "type_a": str(ta),
                            "type_b": str(tb),
                            "source_block": source_label,
                            "edge": via,
                        },
                    )
                )
                merged_stack.append(UNKNOWN)

    # ---- locals -----------------------------------------------------------
    if len(old.locals) != len(cand.locals):
        path = path_finder.path_for_merge(source_label, site, target_label, via)
        conflicts.append(
            Conflict(
                kind=KIND_TYPE_MERGE,
                message=(
                    f"local slot count mismatch at {target_label!r}: "
                    f"{len(old.locals)} vs {len(cand.locals)}"
                ),
                path=path,
                block=target_label,
                details={"source_block": source_label, "edge": via},
            )
        )
        merged_locals = old.locals
    else:
        merged_locals: list[LocalState] = []
        for i, (la, lb) in enumerate(zip(old.locals, cand.locals)):
            merged_locals.append(_merge_local(
                i, la, lb, hierarchy, path_finder,
                target_label, source_label, site, via, conflicts, witnesses,
            ))

    return MergeOutcome(Frame(locals=tuple(merged_locals), stack=tuple(merged_stack)), conflicts)


def _merge_local(
    slot: int,
    a: LocalState,
    b: LocalState,
    hierarchy,
    pf: PathFinder,
    target: str,
    source: str,
    site: Instruction | None,
    via: str,
    conflicts: list[Conflict],
    witnesses: dict[tuple[str, int], tuple[str, Instruction | None, str]] | None = None,
) -> LocalState:
    if a == b:
        return a
    if a.status == LocalStatus.UNWRITTEN and b.status == LocalStatus.UNWRITTEN:
        return UNWRITTEN
    if a.status == LocalStatus.MIXED or b.status == LocalStatus.MIXED:
        return MIXED
    if a.status == LocalStatus.WRITTEN and b.status == LocalStatus.WRITTEN:
        assert a.type is not None and b.type is not None
        try:
            return written(join_types(a.type, b.type, hierarchy))
        except (TypeJoinError, ProgramSpecError) as exc:
            path = pf.path_for_merge(source, site, target, via)
            conflicts.append(
                Conflict(
                    kind=KIND_TYPE_MERGE,
                    message=(
                        f"local slot {slot} merges incompatible types at {target!r}: "
                        f"{a.type} vs {b.type} ({exc})"
                    ),
                    path=path,
                    block=target,
                    details={
                        "slot": slot,
                        "type_a": str(a.type),
                        "type_b": str(b.type),
                        "source_block": source,
                        "edge": via,
                    },
                )
            )
            return MIXED
    # written <-> unwritten on different incoming paths => not definite.
    # Record the non-writing edge as path evidence for a later read failure.
    if witnesses is not None:
        witnesses.setdefault((target, slot), (source, site, via))
    return MIXED


# ---------------------------------------------------------------------------
# Permissive transfer used by the fixpoint phase (no diagnostics raised;
# depth/type bookkeeping only; strict checks run in phase 2).
# ---------------------------------------------------------------------------

def permissive_transfer(frame: Frame, ins: Instruction) -> Frame:
    op = ins.op
    try:
        if op == OP_ICONST:
            return frame.push(INT)
        if op in _ARITH_BINARY:
            n = _ARITH_BINARY[op]
            if len(frame.stack) >= n:
                _, f = frame.pop(n)
            else:
                f = dataclass_replace_stack(frame, ())
            return f.push(INT)
        if op in _ARITH_UNARY:
            if frame.stack:
                _, f = frame.pop(1)
            else:
                f = frame
            return f.push(INT)
        if op in IF_ZERO_OPS:
            return frame.pop(1)[1] if frame.stack else frame
        if op in IF_CMP_OPS:
            return frame.pop(2)[1] if len(frame.stack) >= 2 else dataclass_replace_stack(frame, ())
        if op == OP_NEW:
            return frame.push(ins.type or UNKNOWN)
        if op == OP_ILOAD:
            return frame.push(INT)
        if op == OP_ALOAD:
            slot_state = frame.locals[ins.slot] if ins.slot is not None and ins.slot < len(frame.locals) else None
            t = slot_state.type if slot_state is not None and slot_state.definitely_written and slot_state.type else UNKNOWN
            return frame.push(t)
        if op == OP_ISTORE:
            if frame.stack:
                popped, f = frame.pop(1)
                return _with_local(f, ins.slot, written(INT))
            return _with_local(frame, ins.slot, written(INT))
        if op == OP_ASTORE:
            if frame.stack:
                popped, f = frame.pop(1)
                return _with_local(f, ins.slot, written(popped[0] if popped else UNKNOWN))
            return _with_local(frame, ins.slot, MIXED)
        if op == OP_CALL:
            n = len(ins.args)
            f = frame
            if len(f.stack) >= n:
                _, f = f.pop(n)
            elif n:
                f = dataclass_replace_stack(f, ())
            if ins.result is not None:
                f = f.push(ins.result)
            return f
        if op == OP_RETURN:
            return frame
        if op == OP_IRETURN:
            return frame.pop(1)[1] if frame.stack else frame
        if op == OP_ARETURN:
            return frame.pop(1)[1] if frame.stack else frame
        # Unknown opcode: leave frame unchanged; strict phase reports it.
        return frame
    except IndexError:  # pragma: no cover - guarded above
        return frame


def dataclass_replace_stack(frame: Frame, stack: tuple[Type, ...]) -> Frame:
    import dataclasses

    return dataclasses.replace(frame, stack=stack)


def _with_local(frame: Frame, slot: int | None, state: LocalState) -> Frame:
    if slot is None or slot < 0 or slot >= len(frame.locals):
        return frame
    locals_list = list(frame.locals)
    locals_list[slot] = state
    return Frame(locals=tuple(locals_list), stack=frame.stack)


# ---------------------------------------------------------------------------
# Strict validation (phase 2)
# ---------------------------------------------------------------------------

@dataclass
class AnalysisResult:
    program: Program
    ok: bool
    maps: dict[str, Frame]
    reachable: list[str]
    conflicts: list[Conflict]
    stats: dict[str, Any]


class Analyzer:
    def __init__(self, program: Program) -> None:
        self.program = program
        self.blocks = partition_blocks(program)
        self.block_by_label = {b.label: b for b in self.blocks}
        self.selector = HandlerSelector(program, self.blocks)
        self.paths = PathFinder(program, self.blocks, self.selector)
        self.slot_count = max(
            (d.index for d in program.local_decls), default=-1
        ) + 1
        self.decl_by_slot = {d.index: d for d in program.local_decls}
        self.conflicts: dict[tuple[Any, ...], Conflict] = {}
        self.worklist_pops = 0
        #: (target label, slot) -> (source label, edge site insn, via) for
        #: merges where one incoming path had not written the slot.
        self.definite_witnesses: dict[
            tuple[str, int], tuple[str, Instruction | None, str]
        ] = {}

    # ------------------------------------------------------------- public
    def run(self) -> AnalysisResult:
        states = self._fixpoint()
        self._validate_all(states)

        ordered_labels = [b.label for b in self.blocks if b.label in states]
        conflicts = sorted(
            self.conflicts.values(),
            key=lambda c: (
                self.paths.block_order(c.block) if c.block else 10**9,
                c.instruction if c.instruction is not None else -1,
                c.kind,
            ),
        )
        maps = {label: states[label] for label in ordered_labels}
        stats = {
            "blocks_total": len(self.blocks),
            "blocks_reachable": len(ordered_labels),
            "worklist_pops": self.worklist_pops,
            "converged": self.worklist_pops < _MAX_WORKLIST_POPS,
            "conflicts": len(conflicts),
        }
        return AnalysisResult(
            program=self.program,
            ok=not conflicts,
            maps=maps,
            reachable=ordered_labels,
            conflicts=conflicts,
            stats=stats,
        )

    # ------------------------------------------------------------ fixpoint
    def _initial_frame(self) -> Frame:
        locals_: list[LocalState] = []
        for i in range(self.slot_count):
            decl = self.decl_by_slot.get(i)
            if decl is not None and decl.initial:
                locals_.append(written(decl.type or UNKNOWN))
            else:
                locals_.append(UNWRITTEN)
        return Frame(locals=tuple(locals_), stack=())

    def _add_conflict(self, c: Conflict, dedupe_key: tuple[Any, ...] | None = None) -> None:
        if dedupe_key is None:
            dedupe_key = (
                c.kind,
                c.block,
                c.instruction,
                c.op,
                tuple(sorted((k, str(v)) for k, v in c.details.items())),
            )
        if dedupe_key not in self.conflicts:
            self.conflicts[dedupe_key] = c

    def _fixpoint(self) -> dict[str, Frame]:
        entry = self.program.entry
        states: dict[str, Frame] = {entry: self._initial_frame()}
        queue: deque[str] = deque([entry])
        queued: set[str] = {entry}

        while queue:
            if self.worklist_pops >= _MAX_WORKLIST_POPS:
                raise RuntimeError("stack-map fixpoint did not converge")  # pragma: no cover
            label = queue.popleft()
            queued.discard(label)
            self.worklist_pops += 1
            block = self.block_by_label.get(label)
            if block is None:  # pragma: no cover - validated earlier
                continue
            frame = states[label]
            cur = frame

            for ins in block.insns:
                pre = cur

                # Exception edge from a throwable instruction: state BEFORE
                # the instruction, locals untouched, stack = [exception].
                if ins.op in THROWING_OPS:
                    thrown = ins.throws or RefType(THROWABLE_NAME)
                    rng = self.selector.select(ins.index, thrown)
                    if rng is not None:
                        exc_frame = Frame(locals=pre.locals, stack=(thrown,))
                        self._emit(states, queue, queued, rng.handler, exc_frame,
                                   source_label=label, site=ins,
                                   via=f"exception:{rng.start}->{rng.handler}")

                # Normal path: apply the instruction's stack effect.
                cur = permissive_transfer(cur, ins)

                if ins.op in CONDITIONAL_OPS and ins.target:
                    self._emit(states, queue, queued, ins.target, cur,
                               source_label=label, site=ins, via=f"branch:{ins.op}")
                elif ins.op == OP_GOTO and ins.target:
                    self._emit(states, queue, queued, ins.target, cur,
                               source_label=label, site=ins, via="goto")
                    break  # unconditional transfer: no fall-through
                elif ins.op in RETURN_OPS:
                    break  # terminal

            else:
                # Reached the end of the block without a terminator: the
                # normal fall-through goes to the next block in layout order.
                if block.order + 1 < len(self.blocks):
                    nxt = self.blocks[block.order + 1]
                    last = block.insns[-1]
                    self._emit(states, queue, queued, nxt.label, cur,
                               source_label=label, site=last, via="fallthrough")

        return states

    def _emit(
        self,
        states: dict[str, Frame],
        queue: deque[str],
        queued: set[str],
        target: str,
        candidate: Frame,
        *,
        source_label: str,
        site: Instruction | None,
        via: str,
    ) -> None:
        if target not in self.block_by_label:
            # Unknown targets are rejected at Program construction.
            return
        old = states.get(target)
        if old is None:
            states[target] = candidate
            if target not in queued:
                queue.append(target)
                queued.add(target)
            return
        outcome = merge_frames(
            old, candidate, self.program.hierarchy, self.paths,
            target_label=target, source_label=source_label, site=site, via=via,
            witnesses=self.definite_witnesses,
        )
        for c in outcome.conflicts:
            self._add_conflict(c)
        if outcome.frame != old:
            states[target] = outcome.frame
            if target not in queued:
                queue.append(target)
                queued.add(target)

    # ------------------------------------------------------------ validate
    def _validate_all(self, states: dict[str, Frame]) -> None:
        for block in self.blocks:
            frame = states.get(block.label)
            if frame is None:
                continue  # unreachable
            cur = frame
            for ins in block.insns:
                cur = self._validate_instruction(block, ins, cur)

    def _conflict_here(
        self,
        kind: str,
        message: str,
        block: BlockInfo,
        ins: Instruction,
        details: dict[str, Any] | None = None,
        path_override: tuple[PathStep, ...] | None = None,
    ) -> Conflict:
        return Conflict(
            kind=kind,
            message=message,
            path=path_override if path_override is not None
            else self.paths.path_for_instruction(block.label, ins),
            block=block.label,
            instruction=block.position_of(ins.index),
            op=ins.op,
            details=details or {},
        )

    def _definite_assignment_path(
        self, block: BlockInfo, ins: Instruction, slot: int
    ) -> tuple[PathStep, ...] | None:
        """Path evidence naming the incoming edge that left the slot unwritten."""
        witness = self.definite_witnesses.get((block.label, slot))
        if witness is None:
            return None
        source, site, via = witness
        path = list(self.paths.path_for_merge(source, site, block.label, via))
        path.append(
            PathStep(
                block=block.label,
                instruction=block.position_of(ins.index),
                op=ins.op,
            )
        )
        return tuple(path)

    def _validate_instruction(
        self, block: BlockInfo, ins: Instruction, cur: Frame
    ) -> Frame:
        op = ins.op
        hier = self.program.hierarchy

        # ---- local slot bounds -------------------------------------------
        if op in LOAD_STORE_OPS:
            if ins.slot is None or ins.slot < 0 or ins.slot >= self.slot_count:
                self._add_conflict(
                    self._conflict_here(
                        KIND_BAD_SLOT,
                        f"{op} references slot {ins.slot!r}, but the program "
                        f"declares {self.slot_count} local slot(s)",
                        block, ins,
                        {"slot": ins.slot, "slot_count": self.slot_count},
                    )
                )
                return cur  # avoid cascading slot indexing errors

        # ---- constants ----------------------------------------------------
        if op == OP_ICONST:
            return cur.push(INT)

        # ---- arithmetic ---------------------------------------------------
        if op in _ARITH_BINARY:
            n = _ARITH_BINARY[op]
            if len(cur.stack) < n:
                self._add_conflict(self._conflict_here(
                    KIND_STACK_UNDERFLOW,
                    f"{op} needs {n} int operand(s), stack has {len(cur.stack)}",
                    block, ins, {"required": n, "available": len(cur.stack)}))
                return cur
            popped_top_first, f = cur.pop(n)
            actuals = list(reversed(popped_top_first))
            for i, t in enumerate(actuals):
                if not hier.is_assignable(t, INT):
                    self._add_conflict(self._conflict_here(
                        KIND_TYPE_MISMATCH,
                        f"{op} operand {i} must be int, found {t}",
                        block, ins, {"operand": i, "expected": "int", "actual": str(t)}))
            return f.push(INT)

        if op in _ARITH_UNARY:
            if len(cur.stack) < 1:
                self._add_conflict(self._conflict_here(
                    KIND_STACK_UNDERFLOW, f"{op} needs 1 int operand", block, ins))
                return cur
            popped, f = cur.pop(1)
            if not hier.is_assignable(popped[0], INT):
                self._add_conflict(self._conflict_here(
                    KIND_TYPE_MISMATCH, f"{op} operand must be int, found {popped[0]}",
                    block, ins, {"expected": "int", "actual": str(popped[0])}))
            return f.push(INT)

        # ---- conditional jumps -------------------------------------------
        if op in IF_ZERO_OPS:
            if len(cur.stack) < 1:
                self._add_conflict(self._conflict_here(
                    KIND_STACK_UNDERFLOW, f"{op} needs one int condition", block, ins))
                return cur
            popped, f = cur.pop(1)
            if not hier.is_assignable(popped[0], INT):
                self._add_conflict(self._conflict_here(
                    KIND_TYPE_MISMATCH, f"{op} condition must be int, found {popped[0]}",
                    block, ins, {"expected": "int", "actual": str(popped[0])}))
            return f

        if op in IF_CMP_OPS:
            if len(cur.stack) < 2:
                self._add_conflict(self._conflict_here(
                    KIND_STACK_UNDERFLOW,
                    f"{op} needs two int operands, stack has {len(cur.stack)}",
                    block, ins, {"required": 2, "available": len(cur.stack)}))
                return cur
            popped_top_first, f = cur.pop(2)
            for i, t in enumerate(reversed(popped_top_first)):
                if not hier.is_assignable(t, INT):
                    self._add_conflict(self._conflict_here(
                        KIND_TYPE_MISMATCH,
                        f"{op} comparison operand {i} must be int, found {t}",
                        block, ins, {"operand": i, "expected": "int", "actual": str(t)}))
            return f

        if op == OP_GOTO:
            return cur

        # ---- allocation ---------------------------------------------------
        if op == OP_NEW:
            if not isinstance(ins.type, RefType):
                self._add_conflict(self._conflict_here(
                    KIND_TYPE_MISMATCH,
                    f"new requires a reference type, got {ins.type!r}",
                    block, ins, {"actual": str(ins.type)}))
                return cur
            return cur.push(ins.type)

        # ---- local reads --------------------------------------------------
        if op in (OP_ILOAD, OP_ALOAD):
            slot = ins.slot if ins.slot is not None else -1
            state = cur.locals[slot]
            if not state.definitely_written:
                status_text = (
                    "has never been written" if state.status == "unwritten"
                    else "is written only on some incoming paths"
                )
                evidence_path = self._definite_assignment_path(block, ins, slot)
                self._add_conflict(self._conflict_here(
                    KIND_UNINITIALIZED_LOCAL,
                    f"slot {slot} cannot be read by {op}: it {status_text} "
                    "(every incoming path must have written the slot)",
                    block, ins,
                    {"slot": slot, "local_status": state.status},
                    path_override=evidence_path,
                ))
                # Best-effort continuation.
                return cur.push(INT if op == OP_ILOAD else (state.type or UNKNOWN))
            assert state.type is not None
            if op == OP_ILOAD and not hier.is_assignable(state.type, INT):
                self._add_conflict(self._conflict_here(
                    KIND_LOCAL_TYPE,
                    f"iload slot {slot} holds {state.type}, expected int",
                    block, ins, {"slot": slot, "expected": "int", "actual": str(state.type)}))
                return cur.push(INT)
            if op == OP_ALOAD and isinstance(state.type, PrimitiveType):
                self._add_conflict(self._conflict_here(
                    KIND_LOCAL_TYPE,
                    f"aload slot {slot} holds primitive {state.type}, expected reference",
                    block, ins, {"slot": slot, "expected": "reference", "actual": str(state.type)}))
                return cur.push(UNKNOWN)
            return cur.push(state.type if op == OP_ALOAD else INT)

        # ---- local writes -------------------------------------------------
        if op in (OP_ISTORE, OP_ASTORE):
            slot = ins.slot if ins.slot is not None else -1
            if len(cur.stack) < 1:
                self._add_conflict(self._conflict_here(
                    KIND_STACK_UNDERFLOW, f"{op} needs a value on the stack", block, ins))
                return _with_local(cur, slot, written(INT if op == OP_ISTORE else UNKNOWN))
            popped, f = cur.pop(1)
            value_type = popped[0]
            decl = self.decl_by_slot.get(slot)
            if op == OP_ISTORE:
                if not hier.is_assignable(value_type, INT):
                    self._add_conflict(self._conflict_here(
                        KIND_TYPE_MISMATCH,
                        f"istore slot {slot} expects int on stack, found {value_type}",
                        block, ins, {"slot": slot, "expected": "int", "actual": str(value_type)}))
                if decl is not None and decl.type is not None and not hier.is_assignable(INT, decl.type):
                    self._add_conflict(self._conflict_here(
                        KIND_LOCAL_TYPE,
                        f"slot {slot} is declared as {decl.type} but istore stores int",
                        block, ins, {"slot": slot, "declared": str(decl.type), "stored": "int"}))
                return _with_local(f, slot, written(INT))
            # astore
            if isinstance(value_type, PrimitiveType):
                self._add_conflict(self._conflict_here(
                    KIND_TYPE_MISMATCH,
                    f"astore slot {slot} expects a reference on stack, found {value_type}",
                    block, ins, {"slot": slot, "expected": "reference", "actual": str(value_type)}))
            if decl is not None and decl.type is not None and not hier.is_assignable(value_type, decl.type):
                self._add_conflict(self._conflict_here(
                    KIND_LOCAL_TYPE,
                    f"value {value_type} is not assignable to declared slot {slot} type {decl.type}",
                    block, ins,
                    {"slot": slot, "declared": str(decl.type), "actual": str(value_type)}))
            return _with_local(f, slot, written(value_type))

        # ---- call ----------------------------------------------------------
        if op == OP_CALL:
            n = len(ins.args)
            if len(cur.stack) < n:
                self._add_conflict(self._conflict_here(
                    KIND_STACK_UNDERFLOW,
                    f"call expects {n} argument(s), stack has {len(cur.stack)}",
                    block, ins, {"required": n, "available": len(cur.stack)}))
                return cur
            popped_top_first, f = cur.pop(n)
            actuals = list(reversed(popped_top_first))
            for i, (actual, expected) in enumerate(zip(actuals, ins.args)):
                if not hier.is_assignable(actual, expected):
                    self._add_conflict(self._conflict_here(
                        KIND_TYPE_MISMATCH,
                        f"call argument {i}: expected {expected}, found {actual}",
                        block, ins,
                        {"argument": i, "expected": str(expected), "actual": str(actual)}))
            if ins.result is not None:
                f = f.push(ins.result)
            return f

        # ---- returns -------------------------------------------------------
        if op == OP_RETURN:
            return cur
        if op == OP_IRETURN:
            if len(cur.stack) < 1:
                self._add_conflict(self._conflict_here(
                    KIND_STACK_UNDERFLOW, "ireturn needs one int", block, ins))
                return cur
            popped, f = cur.pop(1)
            if not hier.is_assignable(popped[0], INT):
                self._add_conflict(self._conflict_here(
                    KIND_TYPE_MISMATCH, f"ireturn expects int, found {popped[0]}", block, ins))
            if self.program.return_type is not None and not hier.is_assignable(INT, self.program.return_type):
                self._add_conflict(self._conflict_here(
                    KIND_TYPE_MISMATCH,
                    f"program return type {self.program.return_type} is not int", block, ins))
            return f
        if op == OP_ARETURN:
            if len(cur.stack) < 1:
                self._add_conflict(self._conflict_here(
                    KIND_STACK_UNDERFLOW, "areturn needs one reference", block, ins))
                return cur
            popped, f = cur.pop(1)
            if not isinstance(popped[0], RefType):
                self._add_conflict(self._conflict_here(
                    KIND_TYPE_MISMATCH, f"areturn expects reference, found {popped[0]}", block, ins))
            if self.program.return_type is not None and not hier.is_assignable(popped[0], self.program.return_type):
                self._add_conflict(self._conflict_here(
                    KIND_TYPE_MISMATCH,
                    f"returned {popped[0]} is not assignable to return type "
                    f"{self.program.return_type}", block, ins,
                    {"expected": str(self.program.return_type), "actual": str(popped[0])}))
            return f

        # ---- unknown opcode ------------------------------------------------
        self._add_conflict(self._conflict_here(
            "unknown_op", f"unsupported opcode {op!r}", block, ins))
        return cur


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------

def analyze_program(program: Program) -> AnalysisResult:
    return Analyzer(program).run()


def verify(program_or_spec: Program | Mapping[str, Any]) -> dict[str, Frame]:
    """Verify a :class:`Program` (or a JSON-friendly spec mapping).

    Returns the entry stack map of every reachable block as
    ``{label: Frame}``.  Raises :class:`VerificationRejected` (carrying the
    primary conflict and its entry-to-conflict path) when the program has a
    stack-map conflict; raises :class:`ProgramSpecError` for malformed input.
    """
    if isinstance(program_or_spec, Program):
        program = program_or_spec
    else:
        program = Program.from_spec(program_or_spec)
    result = analyze_program(program)
    if not result.ok:
        raise VerificationRejected(result.conflicts[0], result.conflicts)
    return dict(result.maps)


def frame_to_dict(frame: Frame) -> dict[str, Any]:
    locals_spec: list[str | None] = []
    for ls in frame.locals:
        if ls.status == "written" and ls.type is not None:
            locals_spec.append(str(ls.type))
        else:
            locals_spec.append(ls.status)
    return {"stack": [str(t) for t in frame.stack], "locals": locals_spec}


def report_to_dict(result: AnalysisResult) -> dict[str, Any]:
    return {
        "ok": result.ok,
        "entry": result.program.entry,
        "reachable": result.reachable,
        "maps": {label: frame_to_dict(frame) for label, frame in result.maps.items()},
        "conflicts": [c.to_dict() for c in result.conflicts],
        "error": result.conflicts[0].to_dict() if result.conflicts else None,
        "stats": result.stats,
    }


def verify_dict(spec: Mapping[str, Any]) -> dict[str, Any]:
    """JSON-friendly verification entry.

    Unlike :func:`verify`, this never raises for verification conflicts: it
    returns a plain JSON-serializable report.  Malformed specs produce an
    ``ok: false`` report with ``error.kind == "program_spec_error"``.
    """
    from .errors import ProgramSpecError

    try:
        program = Program.from_spec(spec)
    except ProgramSpecError as exc:
        return {
            "ok": False,
            "entry": spec.get("entry") if isinstance(spec, Mapping) else None,
            "reachable": [],
            "maps": {},
            "conflicts": [],
            "error": {
                "kind": "program_spec_error",
                "message": str(exc),
                "path": [],
                "details": {},
            },
            "stats": {},
        }
    result = analyze_program(program)
    return report_to_dict(result)
