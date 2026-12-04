"""测试共用工具：用精确有理数构造合成原稿、机器与页面。"""

from __future__ import annotations

from fractions import Fraction

from copysource import (
    Booklet,
    CandidateOriginal,
    CandidatePath,
    Machine,
    MachineSequence,
    Page,
    Tick,
)
from copysource.transform import apply_path


def frac(value) -> Fraction:
    return Fraction(value)


def machine(name: str, sx, sy) -> Machine:
    return Machine(name, frac(sx), frac(sy))


def sequence(*steps) -> MachineSequence:
    """steps 每项是若干 Machine 或单个 Machine。"""

    normalised = []
    for step in steps:
        if isinstance(step, Machine):
            normalised.append((step,))
        else:
            normalised.append(tuple(step))
    return MachineSequence(tuple(normalised))


def path(path_id: str, *machines: Machine, offsets=()) -> CandidatePath:
    return CandidatePath(path_id, tuple(machines), tuple(offsets))


def original(original_id: str, ticks) -> CandidateOriginal:
    return CandidateOriginal(original_id, tuple(ticks))


def page(page_id, booklet_id, paths, obs) -> Page:
    return Page(page_id, booklet_id, tuple(paths), tuple(obs))


def render(orig: CandidateOriginal, p: CandidatePath, dx: int, dy: int, offsets=()):
    """按路径渲染原稿刻度，加裁边平移，得到页面观测刻度。"""

    ticks = []
    for tick in orig.ticks:
        x, y = apply_path(p, tick.x, tick.y)
        ticks.append(Tick(x + dx, y + dy, tick.label))
    return tuple(ticks)


def booklet(booklet_id: str, seq: MachineSequence) -> Booklet:
    return Booklet(booklet_id, seq)
