"""Compact sign-exchange protocol for the B21 two-process sign-count task.

Problem (see B21.py for the published reference scenario):

* Two CPU training processes each hold the local update *signs* for the same
  ``steps x m`` parameter positions.
* For every step the joint positions are classified into four disjoint
  counters: both positive, both negative, opposite signs, exactly one side
  non-zero.  Positions where both signs are zero belong to none of the four.
* Both ranks must obtain exactly the same ``(steps, 4)`` counts.
* The total number of 64-bit words the two ranks submit to process
  communication must be at most 3200 for the headline case
  ``steps=12, m=4123``.

B21.py's reference gathers the raw ``int64`` update matrix, i.e. every rank
submits ``steps*m`` 64-bit words (49476 per rank, 98952 in total for the
headline case) -- far above the budget.  Only the ternary signs
``{-1, 0, +1}`` are ever needed for the four counters, so this module packs
each sign into a 2-bit code and ships the packed stream as ``int64`` words.

Packing layout
--------------
Each 64-bit word carries ``CODES_PER_WORD = 31`` two-bit codes in its low
62 bits (bits ``2i .. 2i+1``).  Keeping the top two bits unused means every
packed word is a non-negative ``int64`` and decoding with plain
``(word >> shift) & 3`` is unambiguous.

For the headline shape ``12 * 4123 = 49476 = 31 * 1596`` the payload is
exactly ``1596`` words per rank and ``2 * 1596 = 3192`` words in total, which
is within the 3200-word budget (8 words of head-room).  No shape/header
tensor and no count exchange is required: both ranks reconstruct both sign
matrices from the same packed exchange and evaluate the identical counting
kernel locally.

The CLI is a drop-in, communication-efficient counterpart of ``B21.py``::

    /usr/local/bin/python3 signcount.py [tier] [seed]

and prints the same JSON list of per-rank result dicts (with extra
communication accounting fields).
"""

from __future__ import annotations

import argparse
import json
from datetime import timedelta
from pathlib import Path
import tempfile

import torch
import torch.distributed as dist
import torch.multiprocessing as mp

# ---------------------------------------------------------------------------
# Problem constants / metric budget
# ---------------------------------------------------------------------------

METRIC_STEPS = 12
METRIC_M = 4123
BUDGET_64BIT_WORDS_TOTAL = 3200

# 2 bits per ternary sign; 31 codes per int64 word (62 used bits).
BITS_PER_CODE = 2
CODES_PER_WORD = 31

CODE_ZERO = 0
CODE_POS = 1
CODE_NEG = 2


def tier_dims(tier: int) -> tuple[int, int]:
    """Return ``(steps, m)`` for a B21 tier (mirrors B21.reference)."""
    return (4, 89) if not tier else (METRIC_STEPS, METRIC_M)


def generate_x(seed: int, tier: int, rank: int) -> torch.Tensor:
    """Generate a rank's raw integer updates exactly like B21.reference.

    The six generation statements below are kept line-for-line equivalent to
    the published reference so that verify.py can cross-check our counts
    against real B21.py runs.
    """
    g = torch.Generator().manual_seed(seed + rank * 41)
    steps, m = tier_dims(tier)
    x = torch.randint(-12, 13, (steps, m), generator=g)
    x[:, ::3 + rank] = 0  # rank 0: every 3rd column; rank 1: every 4th
    if tier == 2 and rank == 1:
        x[::3] *= -1  # tier-2 perturbation of rank 1's every-3rd row
    return x


# ---------------------------------------------------------------------------
# Packing / unpacking of ternary signs into int64 words
# ---------------------------------------------------------------------------

def packed_word_count(n_positions: int) -> int:
    """Number of int64 words needed for ``n_positions`` 2-bit sign codes."""
    if n_positions < 0:
        raise ValueError("n_positions must be non-negative")
    return (n_positions + CODES_PER_WORD - 1) // CODES_PER_WORD


def pack_signs(signs: torch.Tensor) -> torch.Tensor:
    """Pack ternary signs (values in ``{-1, 0, +1}``) into int64 words.

    The input may have any shape; it is flattened in row-major order.  The
    returned 1-D ``int64`` tensor has ``packed_word_count(signs.numel())``
    elements; trailing codes of the final word are zero padding.
    """
    s = signs.detach().reshape(-1).to(torch.int64)
    n = s.numel()
    codes = torch.zeros(n, dtype=torch.int64)
    codes[s > 0] = CODE_POS
    codes[s < 0] = CODE_NEG
    if bool(((s != 0) & (s != 1) & (s != -1)).any()):
        raise ValueError("pack_signs expects signs in {-1, 0, +1}")

    words = packed_word_count(n)
    padded = words * CODES_PER_WORD
    if padded > n:
        codes = torch.cat(
            [codes, torch.zeros(padded - n, dtype=torch.int64)]
        )
    groups = codes.reshape(words, CODES_PER_WORD)
    shifts = (
        torch.arange(CODES_PER_WORD, dtype=torch.int64) * BITS_PER_CODE
    )
    # Disjoint 2-bit fields -> addition is identical to bitwise OR and every
    # result stays below 2**62 (non-negative int64).
    packed = (groups << shifts).sum(dim=1, dtype=torch.int64)
    return packed.contiguous()


def unpack_signs(packed: torch.Tensor, n_positions: int) -> torch.Tensor:
    """Inverse of :func:`pack_signs`; returns a 1-D int64 sign tensor."""
    packed = packed.detach().reshape(-1).to(torch.int64)
    if packed.numel() < packed_word_count(n_positions):
        raise ValueError("packed buffer is too short for n_positions")
    shifts = (
        torch.arange(CODES_PER_WORD, dtype=torch.int64) * BITS_PER_CODE
    )
    # Packed words are non-negative by construction, so the right shift is a
    # logical shift.
    fields = (packed.unsqueeze(1) >> shifts) & 3
    codes = fields.reshape(-1)[:n_positions]
    signs = torch.zeros(n_positions, dtype=torch.int64)
    signs[codes == CODE_POS] = 1
    signs[codes == CODE_NEG] = -1
    return signs


# ---------------------------------------------------------------------------
# The four counters (semantically identical to B21.separate)
# ---------------------------------------------------------------------------

def four_counts(s0: torch.Tensor, s1: torch.Tensor) -> torch.Tensor:
    """Compute the per-step four-category counts for two sign matrices.

    ``s0``/``s1`` are ``(steps, m)`` integer tensors with values in
    ``{-1, 0, +1}``.  Returns an ``(steps, 4)`` int64 tensor with columns::

        0: both positive
        1: both negative
        2: opposite directions (one +, one -)
        3: exactly one side non-zero

    Both-zero positions are excluded from every column.  The four columns are
    disjoint and together cover every position except the both-zero ones.
    """
    if s0.shape != s1.shape or s0.ndim != 2:
        raise ValueError(f"expected matching 2-D sign matrices, got {s0.shape} / {s1.shape}")

    p0, n0 = s0 > 0, s0 < 0
    p1, n1 = s1 > 0, s1 < 0

    both_pos = (p0 & p1).sum(dim=1)
    both_neg = (n0 & n1).sum(dim=1)
    opposite = ((p0 & n1) | (p1 & n0)).sum(dim=1)
    one_nonzero = ((s0 != 0) ^ (s1 != 0)).sum(dim=1)
    return torch.stack([both_pos, both_neg, opposite, one_nonzero], dim=1).to(
        torch.int64
    )


# ---------------------------------------------------------------------------
# Communication accounting
# ---------------------------------------------------------------------------

class CommMeter:
    """Count 64-bit words submitted to collective communication.

    Only payload tensors handed to the process-group collectives are counted,
    matching B21.py's ``input_words_for_communication = x.numel()`` semantics
    for the tensor passed into ``all_gather``.
    """

    def __init__(self) -> None:
        self.calls = 0
        self.words = 0
        self.int64_tensors = 0

    def record(self, tensor: torch.Tensor) -> None:
        self.calls += 1
        if tensor.dtype == torch.int64:
            self.int64_tensors += 1
            self.words += int(tensor.numel())
        else:
            # The protocol only ever submits int64 words; surface anything
            # unexpected instead of silently under-counting.
            raise TypeError(
                f"communication payload must be int64, got {tensor.dtype} "
                f"with {tensor.numel()} elements"
            )


def exchange_packed(packed: torch.Tensor, meter: CommMeter | None = None):
    """All-gather the packed payload across the 2 ranks.

    Returns ``(packed_rank0, packed_rank1)`` in rank order.  Each rank
    submits exactly ``packed.numel()`` int64 words.
    """
    if meter is not None:
        meter.record(packed)
    gathered = [torch.empty_like(packed) for _ in range(2)]
    dist.all_gather(gathered, packed)
    return gathered[0], gathered[1]


def counts_from_packed_pair(
    packed0: torch.Tensor,
    packed1: torch.Tensor,
    steps: int,
    m: int,
) -> torch.Tensor:
    """Decode two packed rank payloads and evaluate the four counters."""
    n = steps * m
    s0 = unpack_signs(packed0, n).reshape(steps, m)
    s1 = unpack_signs(packed1, n).reshape(steps, m)
    return four_counts(s0, s1)


# ---------------------------------------------------------------------------
# Two-process worker / CLI (same orchestration shape as B21.py)
# ---------------------------------------------------------------------------

def worker(rank: int, rendezvous: str, seed: int, tier: int, directory: str) -> None:
    torch.set_num_threads(1)
    dist.init_process_group(
        "gloo",
        init_method="file://" + rendezvous,
        rank=rank,
        world_size=2,
        timeout=timedelta(seconds=120),
    )
    meter = CommMeter()
    try:
        x = generate_x(seed, tier, rank)
        steps, m = x.shape
        packed = pack_signs(x.sign())
        packed0, packed1 = exchange_packed(packed, meter)
        counts = counts_from_packed_pair(packed0, packed1, steps, m)

        words_per_rank = int(packed.numel())
        result = {
            "rank": rank,
            "tier": tier,
            "seed": seed,
            "steps": int(steps),
            "m": int(m),
            # Same key as B21.py: 64-bit words this rank submitted.
            "input_words_for_communication": words_per_rank,
            "communication_words_per_rank": words_per_rank,
            "communication_words_total": words_per_rank * 2,
            "budget_64bit_words_total": BUDGET_64BIT_WORDS_TOTAL,
            "codes_per_word": CODES_PER_WORD,
            "packed_dtype": str(packed.dtype).replace("torch.", ""),
            "baseline_words_per_rank": int(steps * m),
            "shape": list(counts.shape),
            "values": counts.tolist(),
        }
    finally:
        dist.destroy_process_group()

    Path(directory, f"{rank}.json").write_text(
        json.dumps(result, ensure_ascii=False)
    )


def metered_worker(
    rank: int, rendezvous: str, seed: int, tier: int, directory: str
) -> None:
    """Test hook: run the protocol while wrapping the real collective.

    Every input tensor handed to ``dist.all_gather`` is recorded with its
    dtype and element count, giving an externally observable communication
    measurement (independent of the internal :class:`CommMeter`).
    """
    torch.set_num_threads(1)
    dist.init_process_group(
        "gloo",
        init_method="file://" + rendezvous,
        rank=rank,
        world_size=2,
        timeout=timedelta(seconds=120),
    )
    observed: list[dict] = []
    original_all_gather = dist.all_gather

    def counting_all_gather(tensor_list, tensor, *args, **kwargs):
        observed.append(
            {
                "dtype": str(tensor.dtype).replace("torch.", ""),
                "numel": int(tensor.numel()),
                "elementsize": int(tensor.element_size()),
                "bytes": int(tensor.numel()) * int(tensor.element_size()),
            }
        )
        return original_all_gather(tensor_list, tensor, *args, **kwargs)

    dist.all_gather = counting_all_gather  # type: ignore[assignment]
    try:
        x = generate_x(seed, tier, rank)
        steps, m = x.shape
        packed = pack_signs(x.sign())
        gathered = [torch.empty_like(packed) for _ in range(2)]
        dist.all_gather(gathered, packed)
        counts = counts_from_packed_pair(gathered[0], gathered[1], steps, m)
        record = {
            "rank": rank,
            "tier": tier,
            "seed": seed,
            "packed_numel": int(packed.numel()),
            "collective_inputs": observed,
            "measured_64bit_words": sum(
                item["numel"]
                for item in observed
                if item["dtype"] == "int64" and item["elementsize"] == 8
            ),
            "shape": list(counts.shape),
            "values": counts.tolist(),
        }
    finally:
        dist.destroy_process_group()

    Path(directory, f"meter_{rank}.json").write_text(
        json.dumps(record, ensure_ascii=False)
    )


def run_case(tier: int, seed: int, timeout_join: bool = True) -> list[dict]:
    """Spawn the two workers for one scenario and return both rank dicts."""
    with tempfile.TemporaryDirectory() as directory:
        rendezvous = str(Path(directory) / "gloo")
        mp.spawn(
            worker,
            args=(rendezvous, seed, tier, directory),
            nprocs=2,
            join=True,
        )
        return [
            json.loads(Path(directory, f"{rank}.json").read_text())
            for rank in range(2)
        ]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Communication-efficient two-process sign-count implementation (B21)."
    )
    parser.add_argument("tier", type=int, choices=(0, 1, 2), nargs="?", default=0)
    parser.add_argument("seed", type=int, nargs="?", default=17)
    args = parser.parse_args(argv)
    results = run_case(args.tier, args.seed)
    print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
