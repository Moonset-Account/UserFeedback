"""End-to-end demonstration exercising every feature together.

Run with:  python3 -m examples.demo
The program is fully synthetic; no external resources are used.
"""

from reinterp import (
    Branch,
    Capture,
    Domain,
    Enter,
    Interpreter,
    Jump,
    Label,
    Leave,
    Nop,
    Program,
    render_trace,
)


def build_program() -> Program:
    # B's leave hook bails out to the one-shot checkpoint, exercising a jump
    # requested from inside a hook (including the second, rejected attempt).
    b_domain = Domain(
        "B",
        enter_hook=[Nop()],
        leave_hook=[Jump("checkpoint")],
    )
    a_domain = Domain(
        "A",
        enter_hook=[Nop()],
        leave_hook=[Nop()],
    )
    return Program(
        instructions=[
            Capture("outer"),                        # multi, empty target stack
            Enter("A"),
            Capture("checkpoint", oneshot=True),     # one-shot, target [A#1]
            Label("work"),
            Enter("B"),
            Branch(1, target="work"),                # bounded: one retry only
            Leave(),  # pops B, then B's leave hook jumps to checkpoint
            # outer resumes here on any later outer jump (past the captures).
            Label("after"),
            Nop(),
        ],
        domains=[a_domain, b_domain],
    )


def main() -> None:
    program = build_program()
    result = Interpreter(program).run(max_steps=80)
    print(render_trace(result))
    print()
    print(f"terminated ok: {result.ok}")
    print(f"steps executed: {result.steps}")
    print(f"error: {result.error}")
    print(f"final stack: {[(i.domain, i.id) for i in result.final_stack]}")


if __name__ == "__main__":
    main()
