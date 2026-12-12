"""Two-process implementation of the B23 calibration-candidate task.

Each of the two ranks owns a private 13,000-record table and runs the 24-round
selection loop independently.  The only thing that crosses the wire is one
packed 64-bit word per rank per round (that rank's local winner, or an empty
marker), so a session spends 48 words in total instead of the 3,120,000 that
the published reference spends shipping every row of both tables.

Round semantics (matching the shipped full reference exactly):

  * cutoff .......... ``cut = (seed + step*17) % 64``; only ``t <= cut`` is eligible
  * family ban ...... the previous winner's source family is not selectable next round
  * permanent kill .. from round 1 on, every round with ``step % 3 != 0`` retires the
                      previous winner's id for good
  * winner .......... highest ``t``, ties broken by the smallest id
  * empty ........... if neither side has an eligible record the round resolves to
                      ``[-1, -1, -1, 0, 0]``, which also resets the ban and the kill
                      target for the following round

Packing (all fields non-negative, so a valid word is never zero):

  bit  0      valid flag
  bits 1..6   t        (0..63)
  bits 7..21  id       (0..25999)
  bits 22..24 family   (0..4)
  bits 25..33 payload  (v + 200, so -200..199 becomes 0..399)
"""
import json
import sys
import tempfile
from pathlib import Path

import torch
import torch.distributed as dist
import torch.multiprocessing as mp

N = 13000
N_ROUNDS = 24
WORLD_SIZE = 2
KEY_SCALE = 4 * N          # keeps the (t, id) ordering stable in the argmax key

VALID = 1
T_SHIFT, T_MASK = 1, 0x3F
ID_SHIFT, ID_MASK = 7, 0x7FFF
FAM_SHIFT, FAM_MASK = 22, 0x7
PAY_SHIFT, PAY_MASK = 25, 0x1FF


def pack(t, ident, family, payload):
    """Pack one candidate into a single int64; id < 0 means 'no candidate'."""
    if ident < 0:
        return 0
    return (VALID | (t << T_SHIFT) | (ident << ID_SHIFT)
            | (family << FAM_SHIFT) | ((payload + 200) << PAY_SHIFT))


def unpack(word):
    if not (word & VALID):
        return [-1, -1, -1, 0, 0]
    return [(word >> T_SHIFT) & T_MASK,
            (word >> ID_SHIFT) & ID_MASK,
            (word >> FAM_SHIFT) & FAM_MASK,
            ((word >> PAY_SHIFT) & PAY_MASK) - 200,
            1]


def records(seed, rank):
    """A rank's private table, drawn with the reference's exact RNG ordering."""
    g = torch.Generator().manual_seed(seed + rank * 43)
    t = torch.randint(0, 64, (N,), generator=g)
    ids = 2 * torch.arange(N) + rank
    family = torch.randint(0, 5, (N,), generator=g)
    payload = torch.randint(-200, 200, (N,), generator=g)
    live = torch.rand(N, generator=g) > .76
    if seed == 103 and rank:
        live[:] = False          # boundary: one side starts with nothing eligible
    return t, ids, family, payload, live


def local_winner(t, ids, family, payload, live, cut, last_family):
    """This rank's best eligible record before any cross-side comparison."""
    mask = live & (t <= cut) & (family != last_family)
    idx = torch.nonzero(mask).flatten()
    if not len(idx):
        return None
    key = t[idx] * KEY_SCALE - ids[idx]
    j = int(idx[int(key.argmax())])
    return int(t[j]), int(ids[j]), int(family[j]), int(payload[j])


def evaluate(seed, rank, tables=None):
    """Run the 24-round session for one rank; requires an initialised process group.

    Returns ``(rounds, sent_words, recv_words)`` where the word counts cover the
    local contributions and the gathered buffers respectively.
    """
    t, ids, family, payload, live = tables if tables is not None else records(seed, rank)
    results = []
    last = -1
    last_family = -1
    sent_words = 0
    recv_words = 0
    for step in range(N_ROUNDS):
        cut = (seed + step * 17) % 64
        if step and step % 3:
            live[ids == last] = False
        pick = local_winner(t, ids, family, payload, live, cut, last_family)
        word = pack(*pick) if pick is not None else 0
        local = torch.tensor([word], dtype=torch.int64)
        peers = [torch.empty_like(local) for _ in range(WORLD_SIZE)]
        dist.all_gather(peers, local)
        sent_words += int(local.numel())
        recv_words += sum(int(p.numel()) for p in peers)
        candidates = [unpack(int(p.item())) for p in peers]
        candidates = [c for c in candidates if c[4]]
        best = max(candidates, key=lambda c: (c[0], -c[1])) if candidates else [-1, -1, -1, 0, 0]
        last, last_family = best[1], best[2]
        results.append(best)
    return results, sent_words, recv_words


def materialise(job, rank):
    """Build a rank's table: synthetic when supplied, otherwise the seeded draw."""
    tables = job.get('tables')
    if tables is None:
        return records(job['seed'], rank)
    if isinstance(tables, dict):
        tables = tables[rank]
    t, ids, family, payload, live = (torch.tensor(col, dtype=torch.int64) for col in tables)
    return t, ids, family, payload, live


def worker(rank, addr, jobs, out_dir):
    torch.set_num_threads(1)
    dist.init_process_group('gloo', init_method='file://' + addr,
                            world_size=WORLD_SIZE, rank=rank)
    try:
        for job in jobs:
            rounds, sent, recv = evaluate(job['seed'], rank, materialise(job, rank))
            payload = dict(name=job['name'], seed=job['seed'], rank=rank,
                           rounds=rounds, sent_words=sent, recv_words=recv)
            path = Path(out_dir) / ('%s_rank%d.json' % (job['name'], rank))
            path.write_text(json.dumps(payload))
    finally:
        dist.destroy_process_group()


def run_distributed(jobs, out_dir):
    """Spawn both ranks on this host; return {job name: {rank: payload}}."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as rendezvous:
        mp.spawn(worker, args=(str(Path(rendezvous) / 'rdv'), list(jobs), str(out_dir)),
                 nprocs=WORLD_SIZE)
    return {job['name']: {rank: json.loads(
                (out_dir / ('%s_rank%d.json' % (job['name'], rank))).read_text())
            for rank in range(WORLD_SIZE)} for job in jobs}


if __name__ == '__main__':
    seeds = [int(a) for a in sys.argv[1:]] or [17]
    jobs = [dict(name='seed_%d' % s, seed=s) for s in seeds]
    with tempfile.TemporaryDirectory() as out:
        got = run_distributed(jobs, out)
    for seed in seeds:
        total = sum(got['seed_%d' % seed][r]['sent_words'] for r in range(WORLD_SIZE))
        for rank in range(WORLD_SIZE):
            p = got['seed_%d' % seed][rank]
            print(json.dumps(dict(seed=seed, rank=rank, rounds=p['rounds'],
                                  comm_words=total)))
