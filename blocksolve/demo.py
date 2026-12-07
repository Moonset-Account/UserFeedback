"""Built-in synthetic scenario used by ``python -m blocksolve demo``.

The scenario is the smallest ordered block graph found by exhaustive
enumeration (all upper-triangular sparse graphs with at most 4 blocks need no
recomputation):

    edges (block i depends on block j):
        0 -> 1, 0 -> 3
        1 -> 2, 1 -> 4
        2 -> 3
        3, 4 : no off-diagonal dependencies

With ``slots = 3`` the exact optimum is 6 block solves for 5 blocks: block 3
is solved twice (it is output-relevant through block 2's use and needed again
directly by block 0 after its slot was released).  With ``slots = 4`` every
block is solved exactly once.
"""

from __future__ import annotations

from .executor import SolverExecutor
from .system import BlockSystem

# Integer block coefficients (scalar blocks, block size 1).
BLOCKS = [
    [[[2]], [[1]], None, [[1]], None],   # row 0: A00=2, A01=1, A03=1
    [None, [[3]], [[1]], None, [[1]]],   # row 1: A11=3, A12=1, A14=1
    [None, None, [[4]], [[1]], None],    # row 2: A22=4, A23=1
    [None, None, None, [[5]], None],     # row 3: A33=5
    [None, None, None, None, [[6]]],     # row 4: A44=6
]

# Two integer right-hand-side columns (one entry per scalar block).
# Column 0 was generated from x = [1, 2, 3, 4, 5], so it has integer answers.
RHS_BLOCKS = [
    [[8, 1]],    # block 0: 2*x0 + x1 + x3 = 2+2+4 = 8
    [[14, 2]],   # block 1: 3*x1 + x2 + x4 = 6+3+5 = 14
    [[16, 3]],   # block 2: 4*x2 + x3     = 12+4 = 16
    [[20, 4]],   # block 3: 5*x3          = 20
    [[30, 5]],   # block 4: 6*x4          = 30
]

REQUESTS = [0]


def build_demo_system() -> BlockSystem:
    return BlockSystem(BLOCKS, RHS_BLOCKS)


def run_demo() -> None:
    import sys

    system = build_demo_system()
    executor = SolverExecutor(system)
    print("=== blocksolve synthetic demo: block upper-triangular recomputation ===")
    print("effective dependencies:", {i: list(d) for i, d in enumerate(system.deps)})
    direct = system.solve_requested(REQUESTS)
    print("direct unlimited solve, requested block 0:")
    for comp, value in sorted(direct.components.items()):
        print(f"  {comp.key()} = {value}")
    print("  (rhs column 0 answer x0 =", direct.get(0, 0, 0), "; rhs column 1 x0 =",
          direct.get(0, 0, 1), ")")

    for slots in (3, 4):
        plan, result = executor.plan_and_run(REQUESTS, slots)
        print(f"\n--- exact plan with {slots} work slots "
              f"(minimum block solves = {plan.min_solves}) ---")
        for line in plan.trace_lines():
            print(line)
        print("executed exact outputs:", result.output_dict())
        assert result.outputs[direct.requested[0]] == direct.components[direct.requested[0]]

    print("\nKey observation: with 3 slots the optimum uses 6 solves because")
    print("block 3 is recomputed at step 5 after being released; with 4 slots")
    print("the same answer needs only 5 solves (each block once).")
    print("All values above are exact fractions (Fraction); no floating point.")
    print("Demo verification passed (slot-plan outputs == direct exact solve).")
    sys.stdout.flush()


if __name__ == "__main__":  # pragma: no cover
    run_demo()
