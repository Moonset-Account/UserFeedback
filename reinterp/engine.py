"""Interpreter engine: resource stack, hooks, captures, jumps and branches."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

from .model import (
    Branch,
    Capture,
    Continuation,
    Domain,
    DomainInstance,
    Enter,
    InterpError,
    Jump,
    Leave,
    Nop,
    Program,
)


class StepLimitExceeded(InterpError):
    """The configured maximum number of executed instructions was reached."""

    def __init__(self, message: str, frames: List[str]):
        super().__init__(message)
        self.frames = list(frames)


class ContinuationError(InterpError):
    """A jump referenced an unknown or already-spent one-shot continuation."""

    def __init__(self, message: str, frames: List[str]):
        super().__init__(message)
        self.frames = list(frames)


class RuntimeResourceError(InterpError):
    """A ``Leave`` was executed with an empty resource stack."""

    def __init__(self, message: str, frames: List[str]):
        super().__init__(message)
        self.frames = list(frames)


class _JumpRequest(Exception):
    """Internal control transfer: a jump (possibly requested from a hook).

    Propagating as an exception aborts whatever multi-instruction sequence is
    in progress.  When it is raised mid-switch, the partially updated stack is
    the state from which the new switch is computed, so every later switch is
    based on a *completed* exit or entry.
    """

    def __init__(self, continuation: Continuation):
        super().__init__(f"jump to {continuation.name!r}")
        self.continuation = continuation


@dataclass
class RunResult:
    """Outcome of one interpreter run."""

    ok: bool
    steps: int
    max_steps: Optional[int]
    events: List[dict]
    final_stack: List[DomainInstance]
    error: Optional[str] = None

    @property
    def resource_trace(self) -> List[List[dict]]:
        """Active resource snapshot recorded after every executed step."""
        return [e["resources"] for e in self.events if e["type"] == "step"]

    @property
    def hook_trace(self) -> List[dict]:
        """All hook invocation records in execution order."""
        return [e for e in self.events if e["type"] == "hook"]

    @property
    def resource_events(self) -> List[dict]:
        """Instance enter / exit lifecycle events in execution order."""
        return [e for e in self.events if e["type"] in ("enter", "exit")]


class Interpreter:
    """Execute a :class:`Program` with a bounded number of steps."""

    def __init__(self, program: Program):
        self.program = program
        self._events: List[dict] = []
        self._stack: List[DomainInstance] = []
        self._continuations: Dict[str, Continuation] = {}
        self._frames: List[str] = []
        self._next_instance_id = 1
        self._branch_counters: Dict[int, int] = {}
        self._steps = 0
        self._max_steps: Optional[int] = None

    # ------------------------------------------------------------------ run

    def run(self, max_steps: Optional[int]) -> RunResult:
        """Run the program.

        ``max_steps`` bounds the number of executed instructions (each main or
        hook instruction counts as one).  ``None`` means unbounded, which is
        safe only for programs known to terminate.
        """
        if max_steps is not None and max_steps < 0:
            raise ValueError("max_steps must be non-negative or None")
        # Reset all per-run state so one interpreter can be driven repeatedly.
        self._events = []
        self._stack = []
        self._continuations = {}
        self._branch_counters = {}
        self._steps = 0
        self._next_instance_id = 1
        self._max_steps = max_steps
        self._frames = ["main"]
        error: Optional[str] = None
        ok = True
        pc = 0
        try:
            while True:
                try:
                    self._run_frame(self.program.instructions, pc, is_hook=False)
                    break  # main frame reached the end of the program
                except _JumpRequest as request:
                    # Complete the switch.  Hooks fired during the switch may
                    # themselves jump: the nested loop restarts the switch
                    # from whatever stack state the completed part left.
                    while True:
                        try:
                            pc = self._perform_jump(request.continuation)
                            break
                        except _JumpRequest as nested:
                            request = nested
        except StepLimitExceeded as exc:
            ok = False
            error = str(exc)
            self._events.append(
                {
                    "type": "error",
                    "step": self._steps,
                    "kind": "step_limit",
                    "message": error,
                    "frame": list(exc.frames),
                    "resources": self._snapshot(),
                }
            )
        except InterpError as exc:
            ok = False
            error = str(exc)
            self._events.append(
                {
                    "type": "error",
                    "step": self._steps,
                    "kind": type(exc).__name__,
                    "message": error,
                    "frame": list(getattr(exc, "frames", self._frames)),
                    "resources": self._snapshot(),
                }
            )
        return RunResult(
            ok=ok,
            steps=self._steps,
            max_steps=max_steps,
            events=list(self._events),
            final_stack=list(self._stack),
            error=error,
        )

    # ------------------------------------------------------------- frames

    def _run_frame(self, code: List[object], pc: int, *, is_hook: bool) -> None:
        """Execute ``code`` starting at ``pc`` until it returns or jumps."""
        while pc < len(code):
            if self._max_steps is not None and self._steps >= self._max_steps:
                raise StepLimitExceeded(
                    f"step budget exhausted after {self._steps} steps",
                    self._frames,
                )
            instr = code[pc]
            self._steps += 1
            next_pc = self._dispatch(instr, pc)
            self._events.append(
                {
                    "type": "step",
                    "step": self._steps,
                    "frame": list(self._frames),
                    "pc": pc,
                    "instruction": self._describe(instr),
                    "resources": self._snapshot(),
                }
            )
            pc = next_pc

    def _dispatch(self, instr: object, pc: int) -> int:
        if isinstance(instr, Nop):
            return pc + 1
        if isinstance(instr, Enter):
            return self._do_enter(instr, pc)
        if isinstance(instr, Leave):
            return self._do_leave(pc)
        if isinstance(instr, Capture):
            return self._do_capture(instr, pc)
        if isinstance(instr, Jump):
            self._do_jump(instr)  # always raises _JumpRequest or error
        if isinstance(instr, Branch):
            return self._do_branch(instr, pc)
        raise InterpError(f"unsupported instruction {type(instr).__name__}")  # pragma: no cover

    # ------------------------------------------------------- instructions

    def _do_enter(self, instr: Enter, pc: int) -> int:
        domain = self.program.domains[instr.domain]
        # Enter rule: hook runs first; the instance is pushed only when the
        # hook returns normally.  A jump out of the hook pushes nothing.
        self._run_hook(domain, domain.enter_hook, "enter", pc, instance=None)
        instance = DomainInstance(
            id=self._next_instance_id,
            domain=domain.name,
            enter_pc=pc,
            hook_depth=len(self._frames),
        )
        self._next_instance_id += 1
        self._stack.append(instance)
        self._events.append(
            {
                "type": "enter",
                "step": self._steps,
                "instance": instance.id,
                "domain": domain.name,
                "resources": self._snapshot(),
            }
        )
        return pc + 1

    def _do_leave(self, pc: int) -> int:
        if not self._stack:
            raise RuntimeResourceError(
                f"leave with empty resource stack at pc={pc}",
                self._frames,
            )
        instance = self._stack.pop()
        domain = self.program.domains[instance.domain]
        self._events.append(
            {
                "type": "exit",
                "step": self._steps,
                "instance": instance.id,
                "domain": instance.domain,
                "resources": self._snapshot(),
            }
        )
        # Leave rule: the stack is popped before the hook runs.
        self._run_hook(domain, domain.leave_hook, "leave", pc, instance=instance)
        return pc + 1

    def _do_capture(self, instr: Capture, pc: int) -> int:
        if self._frames[-1] != "main":
            # Defensive: build validation already forbids Capture in hooks,
            # but keep the engine honest if frames are ever reused directly.
            raise InterpError("capture is only allowed in the main program")
        cont = Continuation(
            name=instr.name,
            pc=pc + 1,  # resume at the instruction following the capture
            stack=list(self._stack),
            oneshot=instr.oneshot,
        )
        self._continuations[instr.name] = cont
        self._events.append(
            {
                "type": "capture",
                "step": self._steps,
                "continuation": instr.name,
                "oneshot": instr.oneshot,
                "stack": [inst.id for inst in cont.stack],
            }
        )
        return pc + 1

    def _do_jump(self, instr: Jump) -> None:
        cont = self._continuations.get(instr.continuation)
        if cont is None:
            raise ContinuationError(
                f"jump to unknown continuation {instr.continuation!r}",
                self._frames,
            )
        if cont.oneshot and cont.used:
            # One-shot rule: the second attempt is rejected at the call site,
            # regardless of what the first accepted jump did afterwards.
            raise ContinuationError(
                f"one-shot continuation {cont.name!r} has already been used",
                self._frames,
            )
        if cont.oneshot:
            # Mark spent as soon as the jump is accepted -- before any hook
            # runs -- so a re-entrant jump from inside the switch also fails.
            cont.used = True
        self._events.append(
            {
                "type": "jump",
                "step": self._steps,
                "continuation": cont.name,
                "oneshot": cont.oneshot,
                "target_stack": [inst.id for inst in cont.stack],
                "resources": self._snapshot(),
            }
        )
        raise _JumpRequest(cont)

    def _do_branch(self, instr: Branch, pc: int) -> int:
        remaining = self._branch_counters.get(pc, instr.remaining)
        if remaining > 0:
            self._branch_counters[pc] = remaining - 1
            self._events.append(
                {
                    "type": "branch",
                    "step": self._steps,
                    "pc": pc,
                    "decision": "take",
                    "remaining_before": remaining,
                    "target": instr.target,
                }
            )
            return instr.target
        self._branch_counters[pc] = 0
        self._events.append(
            {
                "type": "branch",
                "step": self._steps,
                "pc": pc,
                "decision": "fallthrough",
                "remaining_before": 0,
                "target": instr.target,
            }
        )
        return pc + 1

    # --------------------------------------------------------------- hooks

    def _run_hook(
        self,
        domain: Domain,
        code: List[object],
        kind: str,
        caller_pc: int,
        *,
        instance: Optional[DomainInstance],
    ) -> None:
        frame = f"{kind}:{domain.name}"
        self._frames.append(frame)
        hook_event = {
            "type": "hook",
            "step": self._steps,
            "kind": kind,
            "domain": domain.name,
            "instance": instance.id if instance is not None else None,
            "frame": frame,
            "outcome": "return",
        }
        try:
            self._run_frame(code, 0, is_hook=True)
        except _JumpRequest:
            hook_event["outcome"] = "jump"
            raise
        except InterpError:
            hook_event["outcome"] = "error"
            raise
        finally:
            self._events.append(hook_event)
            self._frames.pop()

    # --------------------------------------------------------------- jumps

    def _perform_jump(self, cont: Continuation) -> int:
        """Switch stacks per the common-instance-prefix rule, return new pc.

        1. Find the longest prefix shared by the current stack and the
           captured stack where instances are the *same objects*.
        2. Exit every surplus instance, outer-most-last (pop order).
        3. Enter every missing target instance from the outside in, creating
           fresh instances even when the domain matches an exited one.
        4. Resume the main program at the captured program counter.
        """
        current = self._stack
        target = cont.stack
        common = 0
        limit = min(len(current), len(target))
        while common < limit and current[common] is target[common]:
            common += 1

        # Exits: pop first, then run the leave hook (see _do_leave).
        while len(self._stack) > common:
            instance = self._stack[-1]
            domain = self.program.domains[instance.domain]
            self._stack.pop()
            self._events.append(
                {
                    "type": "exit",
                    "step": self._steps,
                    "instance": instance.id,
                    "domain": instance.domain,
                    "reason": "jump",
                    "continuation": cont.name,
                    "resources": self._snapshot(),
                }
            )
            self._run_hook(domain, domain.leave_hook, "leave", -1, instance=instance)

        # Entries: hook first, push only on normal return (see _do_enter).
        depth = common
        while depth < len(target):
            target_instance = target[depth]
            domain = self.program.domains[target_instance.domain]
            self._run_hook(domain, domain.enter_hook, "enter", -1, instance=None)
            new_instance = DomainInstance(
                id=self._next_instance_id,
                domain=domain.name,
                enter_pc=target_instance.enter_pc,
                hook_depth=len(self._frames),
            )
            self._next_instance_id += 1
            self._stack.append(new_instance)
            self._events.append(
                {
                    "type": "enter",
                    "step": self._steps,
                    "instance": new_instance.id,
                    "domain": domain.name,
                    "reason": "jump",
                    "continuation": cont.name,
                    "resources": self._snapshot(),
                }
            )
            depth += 1

        # A completed switch always resumes the main program with a fresh
        # frame stack (all hook frames have unwound by construction).
        self._frames = ["main"]
        return cont.pc

    # ---------------------------------------------------------- inspection

    def continuation_info(self) -> dict:
        """Public snapshot of continuation states (name -> state dict).

        Useful for asserting *when* a one-shot continuation is marked spent:
        the flag flips when the first jump is accepted, before any hook runs.
        """
        return {
            name: {
                "pc": cont.pc,
                "oneshot": cont.oneshot,
                "used": cont.used,
                "stack": [inst.id for inst in cont.stack],
            }
            for name, cont in self._continuations.items()
        }

    # -------------------------------------------------------------- helpers

    def _snapshot(self) -> List[dict]:
        return [
            {"instance": inst.id, "domain": inst.domain} for inst in self._stack
        ]

    @staticmethod
    def _describe(instr: object) -> str:
        if isinstance(instr, Enter):
            return f"Enter({instr.domain!r})"
        if isinstance(instr, Leave):
            return "Leave"
        if isinstance(instr, Capture):
            kind = "oneshot" if instr.oneshot else "multi"
            return f"Capture({instr.name!r}, {kind})"
        if isinstance(instr, Jump):
            return f"Jump({instr.continuation!r})"
        if isinstance(instr, Branch):
            return f"Branch(remaining={instr.remaining}, target={instr.target})"
        return "Nop"
