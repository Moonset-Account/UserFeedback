"""Local verification entry point for the B23 calibration-candidate task.

Run with:  /usr/local/bin/python3 verify.py

It cross-checks the project implementation three ways and prints the observed
values for each check:

  1. equivalence .... both ranks of ``b23_solution`` must reproduce the shipped
                      full reference (``B23.py``) round for round, on real seeds
                      (including seed 103, where one side starts empty)
  2. oracle ......... an independent pure-Python re-derivation of the round
                      semantics must agree with the distributed run
  3. boundaries ..... synthetic tables that force cross-side ties, an empty
                      round (with the ban/kill reset that follows), and a
                      one-sided-empty round
  4. budget ......... a 24-round, two-side session must stay inside the 256
                      word allowance and each side must send exactly one
                      64-bit word per round

Exit status is non-zero if any check fails.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import b23_solution as sol  # noqa: E402

N = sol.N
ROUNDS = sol.N_ROUNDS
WORD_BUDGET = 256
REAL_SEEDS = [17, 103, 5, 71]
failures = []


def fail(check, detail):
    failures.append((check, detail))
    print('FAIL %-26s %s' % (check, detail))


def ok(check, detail):
    print('ok   %-26s %s' % (check, detail))


def reference_rounds(seed):
    """Round values printed by the shipped reference for one seed."""
    proc = subprocess.run([sys.executable, str(HERE / 'B23.py'), str(seed)],
                          cwd=str(HERE), capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError('reference failed for seed %d: %s' % (seed, proc.stderr[-400:]))
    line = [l for l in proc.stdout.splitlines() if l.strip().startswith('{')][-1]
    return json.loads(line)


def oracle_rounds(tables_by_rank, seed):
    """Independent re-derivation of the reference semantics, in plain Python.

    Mirrors the published loop: both tables are concatenated and the winner is
    the maximum of ``t * 4n - id`` over the eligible rows, which orders by
    descending t and then ascending id.
    """
    states = []
    for rank, (t, ids, family, payload, live) in enumerate(tables_by_rank):
        states.append([list(map(int, t)), list(map(int, ids)), list(map(int, family)),
                       list(map(int, payload)), [bool(x) for x in live]])
    last = -1
    last_family = -1
    out = []
    for step in range(ROUNDS):
        cut = (seed + step * 17) % 64
        if step and step % 3:
            for st in states:
                for i, ident in enumerate(st[1]):
                    if ident == last:
                        st[4][i] = False
        best = None
        best_key = None
        for st in states:                       # rank order breaks any residual tie
            t, ids, family, payload, live = st
            for i in range(len(t)):
                if not live[i] or t[i] > cut or family[i] == last_family:
                    continue
                key = t[i] * (4 * N) - ids[i]
                if best_key is None or key > best_key:
                    best_key = key
                    best = [t[i], ids[i], family[i], payload[i], 1]
        if best is None:
            best = [-1, -1, -1, 0, 0]
        last, last_family = best[1], best[2]
        out.append(best)
    return out


def real_tables(seed):
    return {rank: [c.tolist() for c in sol.records(seed, rank)] for rank in (0, 1)}


def run_jobs(jobs):
    with tempfile.TemporaryDirectory() as out:
        return sol.run_distributed(jobs, out)


def check_reference_equivalence():
    jobs = [dict(name='real_%d' % s, seed=s) for s in REAL_SEEDS]
    got = run_jobs(jobs)
    for seed in REAL_SEEDS:
        ref = reference_rounds(seed)['rounds']
        for rank in (0, 1):
            mine = got['real_%d' % seed][rank]['rounds']
            if mine != ref:
                first = next((i for i, (a, b) in enumerate(zip(mine, ref)) if a != b), None)
                fail('reference/seed %d/rank %d' % (seed, rank),
                     'round %s: got %s want %s' % (first, mine[first], ref[first]))
            else:
                ok('reference/seed %d/rank %d' % (seed, rank), '24/24 rounds identical')
        ref_words = reference_rounds(seed)['reference_words']
        ok('reference words/seed %d' % seed,
           'reference %d words vs project %d words'
           % (ref_words, sum(got['real_%d' % seed][r]['sent_words'] for r in (0, 1))))
    return got


def check_oracle(got):
    for seed in REAL_SEEDS:
        tables = real_tables(seed)
        want = oracle_rounds([tables[0], tables[1]], seed)
        for rank in (0, 1):
            mine = got['real_%d' % seed][rank]['rounds']
            if mine != want:
                first = next((i for i, (a, b) in enumerate(zip(mine, want)) if a != b), None)
                fail('oracle/seed %d/rank %d' % (seed, rank),
                     'round %s: got %s want %s' % (first, mine[first], want[first]))
            else:
                ok('oracle/seed %d/rank %d' % (seed, rank), '24/24 rounds identical')


def row(t, ident, family, payload, live):
    return [t, ident, family, payload, live]


def named_tables(rows_by_rank):
    """Turn explicit rows into the column layout the engine expects."""
    out = {}
    for rank, rows in rows_by_rank.items():
        out[rank] = [[r[i] for r in rows] for i in range(5)]
    return out


def check_boundaries():
    # 1. cross-side tie on t: the smaller id must win, and its payload travels.
    tie = named_tables({
        0: [row(10, 900, 2, 41, 1), row(3, 902, 1, 0, 1)],
        1: [row(10, 901, 2, -77, 1), row(3, 903, 1, 0, 1)],
    })
    # 2. empty round with reset: round 0 picks t=0 family 3; round 1 kills that id
    #    and has nothing else live -> empty; round 2 must accept family 3 again.
    empty = named_tables({
        0: [row(0, 500, 3, 5, 1), row(20, 501, 3, 6, 1)],
        1: [row(0, 502, 3, 7, 1), row(20, 503, 0, 8, 0)],
    })
    # Note on cutoffs: round 0 uses cut = seed % 64, so seed 63 admits every t
    # and seed 0 admits only t = 0.
    got = run_jobs([dict(name='tie', seed=63, tables=tie),
                    dict(name='empty', seed=0, tables=empty)])
    for rank in (0, 1):
        first = got['tie'][rank]['rounds'][0]
        if first != [10, 900, 2, 41, 1]:
            fail('tie/rank %d' % rank, 'got %s want [10, 900, 2, 41, 1]' % first)
        else:
            ok('tie/rank %d' % rank, 'tied t=10 resolved to smaller id 900, payload 41')

    for rank in (0, 1):
        rounds = got['empty'][rank]['rounds']
        if rounds[0] != [0, 500, 3, 5, 1]:
            fail('empty/rank %d round0' % rank, 'got %s' % rounds[0])
        elif rounds[1] != [-1, -1, -1, 0, 0]:
            fail('empty/rank %d round1' % rank, 'expected empty round, got %s' % rounds[1])
        elif rounds[2] != [20, 501, 3, 6, 1]:
            fail('empty/rank %d round2' % rank,
                 'family ban should reset after an empty round, got %s' % rounds[2])
        else:
            ok('empty/rank %d' % rank,
               'empty round returned [-1,-1,-1,0,0]; family ban reset and t=20 resumed')

    # 3. one side entirely empty (the shipped seed-103 boundary, forced explicitly).
    one_side = named_tables({
        0: [row(4, 700, 1, 12, 1)],
        1: [row(4, 701, 1, 13, 0)],
    })
    got = run_jobs([dict(name='one_side', seed=63, tables=one_side)])
    for rank in (0, 1):
        first = got['one_side'][rank]['rounds'][0]
        if first != [4, 700, 1, 12, 1]:
            fail('one-side/rank %d' % rank, 'got %s want [4, 700, 1, 12, 1]' % first)
        else:
            ok('one-side/rank %d' % rank, 'silent side contributes nothing, other side wins')

    # 4. packing round-trip at the field extremes.
    cases = [(0, 0, 0, -200, 1), (63, 25999, 4, 199, 1), (31, 13000, 2, 0, 1)]
    for t, ident, family, payload, _ in cases:
        word = sol.pack(t, ident, family, payload)
        back = sol.unpack(word)
        if back != [t, ident, family, payload, 1]:
            fail('pack round-trip', '%s -> %d -> %s' % ((t, ident, payload), word, back))
        elif not 0 < word < 2 ** 63:
            fail('pack width', 'word %d does not fit in 64 bits' % word)
        else:
            ok('pack round-trip', '(%d,%d,%d,%d) -> %d, decoded identically'
               % (t, ident, family, payload, word))
    if sol.unpack(0) != [-1, -1, -1, 0, 0] or sol.pack(-1, -1, -1, 0) != 0:
        fail('empty marker', 'empty candidate must encode to a single zero word')
    else:
        ok('empty marker', 'empty candidate encodes to word 0')


def check_budget(got):
    for seed in REAL_SEEDS:
        sent = [got['real_%d' % seed][rank]['sent_words'] for rank in (0, 1)]
        total = sum(sent)            # both sides' contributions, as the reference counts them
        if total > WORD_BUDGET:
            fail('budget/seed %d' % seed, '%d words exceeds %d' % (total, WORD_BUDGET))
        elif any(s != ROUNDS for s in sent):
            fail('budget/seed %d' % seed, 'each side must send one word per round, got %s' % sent)
        else:
            ok('budget/seed %d' % seed,
               '%d words total (%d rounds x 2 sides x 1 x 64-bit), limit %d'
               % (total, ROUNDS, WORD_BUDGET))


def main():
    print('=== reference equivalence ===')
    got = check_reference_equivalence()
    print('=== independent oracle ===')
    check_oracle(got)
    print('=== boundary cases ===')
    check_boundaries()
    print('=== communication budget ===')
    check_budget(got)
    print()
    if failures:
        print('FAILED: %d check(s)' % len(failures))
        for check, detail in failures:
            print('  - %s: %s' % (check, detail))
        return 1
    print('PASSED: all checks green')
    return 0


if __name__ == '__main__':
    sys.exit(main())
