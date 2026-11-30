"""Independent brute-force reference oracle used only by the test-suite.

This deliberately shares no code with :mod:`evidence_locator.solver`.  It
enumerates every admissible offset tuple, every path assignment, and the
common emission instants directly, so it can falsify the fast region/Helly
solver on small bounded instances.
"""

from itertools import product


def _alone_ok(problem, pulse, position):
    names = [s.name for s in problem.sensors]
    ranges = []
    for s in problem.sensors:
        if s.offset_lo is None or s.offset_hi is None:
            raise ValueError("reference oracle needs finite offset bounds")
        ranges.append(range(s.offset_lo, s.offset_hi + 1))
    paths = problem.paths_for(position)
    for offsets in product(*ranges):
        off = dict(zip(names, offsets))
        choices = [paths if n in pulse.windows else (None,) for n in names]
        for combo in product(*choices):
            lo = hi = None
            feasible = True
            for name, path in zip(names, combo):
                if path is None:
                    continue
                win = pulse.windows[name]
                dur = problem.durations[position][path][name]
                low = win[0] - dur - off[name]
                high = win[1] - dur - off[name]
                lo = low if lo is None else max(lo, low)
                hi = high if hi is None else min(hi, high)
                if lo > hi:
                    feasible = False
                    break
            if feasible:
                return True
    return False


def pair_ok(problem, pos_a, pos_b):
    """True iff some offset tuple + path assignment explains both pulses."""
    if not (_alone_ok(problem, problem.pulses[0], pos_a)
            and _alone_ok(problem, problem.pulses[1], pos_b)):
        return False
    names = [s.name for s in problem.sensors]
    ranges = []
    for s in problem.sensors:
        if s.offset_lo is None or s.offset_hi is None:
            raise ValueError("reference oracle needs finite offset bounds")
        ranges.append(range(s.offset_lo, s.offset_hi + 1))
    paths_a = problem.paths_for(pos_a)
    paths_b = problem.paths_for(pos_b)
    pa, pb = problem.pulses
    for offsets in product(*ranges):
        off = dict(zip(names, offsets))
        choices_a = [paths_a if n in pa.windows else (None,) for n in names]
        choices_b = [paths_b if n in pb.windows else (None,) for n in names]
        for ca in product(*choices_a):
            lo_a = hi_a = None
            ok = True
            for name, path in zip(names, ca):
                if path is None:
                    continue
                win = pa.windows[name]
                dur = problem.durations[pos_a][path][name]
                low = win[0] - dur - off[name]
                high = win[1] - dur - off[name]
                lo_a = low if lo_a is None else max(lo_a, low)
                hi_a = high if hi_a is None else min(hi_a, high)
                if lo_a > hi_a:
                    ok = False
                    break
            if not ok:
                continue
            for cb in product(*choices_b):
                lo_b = hi_b = None
                ok_b = True
                for name, path in zip(names, cb):
                    if path is None:
                        continue
                    win = pb.windows[name]
                    dur = problem.durations[pos_b][path][name]
                    low = win[0] - dur - off[name]
                    high = win[1] - dur - off[name]
                    lo_b = low if lo_b is None else max(lo_b, low)
                    hi_b = high if hi_b is None else min(hi_b, high)
                    if lo_b > hi_b:
                        ok_b = False
                        break
                if ok_b:
                    return True
    return False
