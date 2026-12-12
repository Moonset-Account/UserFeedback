"""B25 实现：两进程分布式逐类残差统计。

每台进程本地先按类别归约出三个 64 位整型量（残差和、残差平方和、有效计数），
仅将 k*3 个 64 位字提交 all_gather 通信（k=17 时单方 51 字、双方合计 102 字，
不超过 128 字上限）。双方对全局整数和做相同的一次双精度除法，
整数加法满足交换结合律且 int64 不溢出，因此两机结果逐类逐位相同。
全空类的计数为 0，两项均值按 clamp_min(1) 得 0.0，观测标志为 0（缺失）。
"""
import argparse
import json
from pathlib import Path
import tempfile
from datetime import timedelta

import torch
import torch.distributed as dist
import torch.multiprocessing as mp


def gather(x):
    out = [torch.empty_like(x) for _ in range(2)]
    dist.all_gather(out, x)
    return torch.stack(out)


def reference(seed, tier, rank):
    g = torch.Generator().manual_seed(seed + rank * 23)
    n, k = (22, 12) if not tier else (16000, 17)
    group = torch.randint(0, k, (n,), generator=g)
    actual = torch.randint(-125, 126, (n,), generator=g)
    pred = torch.randint(-120, 120, (n,), generator=g)
    use = torch.rand(n, generator=g) > (0.1 if rank == 0 else 0.88)
    if tier == 2:
        use[group == 2] = False

    def bins(g, a, b, c):
        saved = torch.zeros(k, 3, dtype=torch.long)
        for j, weight in enumerate(((a - b) * c, (a - b).square() * c, c.long())):
            saved[:, j].scatter_add_(0, g, weight)
        return saved

    # 本地归约：仅 k*3 个 int64 字参与通信，而非全部 n*4 条原始记录。
    local = bins(group, actual, pred, use)
    w = gather(local).sum(0)
    words = k * 3
    valid = w[:, 2] > 0
    return (torch.stack([valid, w[:, 0].double() / w[:, 2].clamp_min(1),
                         w[:, 1].double() / w[:, 2].clamp_min(1)], 1), words)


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
