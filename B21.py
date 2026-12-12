import argparse
import json
from pathlib import Path
import tempfile
from datetime import timedelta

import torch
import torch.distributed as dist
import torch.multiprocessing as mp

def gather(x):
    out=[torch.empty_like(x) for _ in range(2)]
    dist.all_gather(out,x)
    return torch.stack(out)

def reference(seed, tier, rank):
    import numpy as np
    g = torch.Generator().manual_seed(seed + rank * 41)
    steps, m = (4, 89) if not tier else (12, 4123)
    x = torch.randint(-12, 13, (steps, m), generator=g)
    x[:, ::3 + rank] = 0
    if tier == 2 and rank == 1:
        x[::3] *= -1

    def separate(P, Q):
        return torch.stack([(P[0] & P[1]).sum(1), (Q[0] & Q[1]).sum(1), (P[0] & Q[1] | P[1] & Q[0]).sum(1), ((P | Q).sum(0) == 1).sum(1)], 1)
    full = gather(x)
    return (separate(full > 0, full < 0), x.numel())

def worker(rank, rendezvous, seed, tier, directory):
    torch.set_num_threads(1)
    dist.init_process_group("gloo", init_method="file://" + rendezvous, rank=rank, world_size=2,
                            timeout=timedelta(seconds=60))
    output, volume = reference(seed, tier, rank)
    dist.destroy_process_group()
    Path(directory, str(rank) + ".json").write_text(json.dumps({
        "rank": rank, "input_words_for_communication": volume,
        "shape": list(output.shape), "values": output.tolist()}))

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=0)
    p.add_argument("seed", type=int, nargs="?", default=17)
    args = p.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        path = str(Path(directory, "gloo"))
        mp.spawn(worker, args=(path, args.seed, args.tier, directory), nprocs=2, join=True)
        result = [json.loads(Path(directory, str(rank) + ".json").read_text()) for rank in range(2)]
        print(json.dumps(result, ensure_ascii=False))
