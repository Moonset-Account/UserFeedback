"""Randomized cross-check: sparse DP vs Pareto DP vs brute force."""
import sys, os, random
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from line_configurator.model import PowerTable, Carrier, Band, ConfigProblem
from line_configurator.solver import solve_sparse, solve_pareto, solve_bruteforce


def rand_table(rng, max_level, float_powers=False):
    levels = list(range(max_level + 1))
    powers = [0]
    for b in range(1, max_level + 1):
        if rng.random() < 0.25:
            p = rng.randint(1, 8)  # non-convex-ish jump
        else:
            p = powers[-1] + rng.randint(0, 4)
        powers.append(p)
    if float_powers:
        powers = [round(p * rng.uniform(0.5, 2.0), 3) if b else 0.0
                  for b, p in enumerate(powers)]
    return PowerTable(powers=powers)


def rand_problem(rng, n=None, float_powers=False, with_bands=True, with_masks=True):
    n = n or rng.randint(1, 7)
    cars = []
    for i in range(n):
        ml = rng.randint(0, 4)
        cars.append(Carrier(
            frequency=float(1000 + i * rng.randint(1, 5)),
            table=rand_table(rng, ml, float_powers),
            masked=with_masks and rng.random() < 0.18,
        ))
    bands = []
    if with_bands and n >= 2 and rng.random() < 0.8:
        nb = rng.randint(1, min(3, n))
        cuts = sorted(rng.sample(range(1, n), nb - 1)) if nb > 1 else []
        edges = [0] + cuts + [n]
        for k in range(nb):
            lo, hi = edges[k], edges[k + 1]
            # limit between tight and loose
            lim = rng.randint(2, 60)
            bands.append(Band(name=f"band{k}", power_limit=lim, start=lo, end=hi))
    B = rng.randint(0, 80)
    D = rng.choice([0, 1, 2, 3, 5])
    return ConfigProblem(cars, total_power=B, max_level_diff=D, bands=bands, name="rc")


def key_of(sol):
    return (-sol.bits, sol.power, sol.levels)


def main(trials=400, seed=1234):
    rng = random.Random(seed)
    mism = 0
    for t in range(trials):
        fp = (t % 3 == 0)
        p = rand_problem(rng, float_powers=fp)
        brute = solve_bruteforce(p, max_assignments=50000)
        if fp:
            par = solve_pareto(p)
            # sparse not applicable to floats; compare pareto vs brute
            if key_of(par) != key_of(brute):
                mism += 1
                print("MISMATCH float pareto/brute", t, p, par, brute)
        else:
            sp = solve_sparse(p)
            par = solve_pareto(p)
            if key_of(sp) != key_of(brute):
                mism += 1
                print("MISMATCH sparse/brute", t, p, sp, brute)
            if key_of(par) != key_of(brute):
                mism += 1
                print("MISMATCH pareto/brute", t, p, par, brute)
            if sp.levels != par.levels:
                # same objective key should give same vector due to tie-break
                if key_of(sp) == key_of(par):
                    print("vector differs but key equal?", t)
    print(f"trials={trials} mismatches={mism}")
    return mism


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
