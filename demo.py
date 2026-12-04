#!/usr/bin/env python3
"""Local synthetic end-to-end demo for the revlayer reversible runtime.

Runs entirely on deterministic in-process synthetic integers (no network,
no dependencies beyond the standard library).  It exercises:

* the three-layer affine + floor-division + swap transform;
* per-sample pause and an interleaved forward schedule;
* batch reordering;
* per-layer original activations and actual cache byte counts;
* tight remainder packing and a truncated-cache prefix reconstruction;
* reverse layer-by-layer restoration back to every original activation.

Run:  python3 demo.py
"""
from __future__ import annotations

import contextlib
import io

import revlayer as rl
from revlayer.synthetic import build_demo_layers, make_batch


def build_demo_runtime():
    """Construct the interleaved demo scenario and return ``(runtime, batch)``."""
    layers = build_demo_layers(seed=20261205, dim=4)
    rt = rl.BatchRuntime(layers)
    batch = make_batch(seed=20261205, n_samples=4, dim=4, large_indices=(3,))
    rt.add_batch([(sid, left, right) for sid, (left, right) in batch])

    # s0 is paused before the first global step.
    rt.pause("s0")
    rt.step()  # advances s1, s2, s3 by layer 0

    # Pause s1; the next global step advances only s2 and s3.
    rt.pause("s1")
    rt.step()  # s2, s3 reach depth 2

    # Bring s0 all the way through and finish s3; s1 stays at depth 1,
    # s2 stays at depth 2 -> genuinely interleaved checkpoints.
    rt.resume("s0")
    rt.advance("s0")
    rt.advance("s3")

    # Re-batch in a new order before building the contiguous caches.
    rt.reorder(["s3", "s2", "s0", "s1"])
    return rt, batch


def run_truncation_demo(rt: rl.BatchRuntime) -> list[str]:
    """Demonstrate provable-prefix decoding of a cut layer-0 batch cache."""
    lines: list[str] = []
    buf = rt.layer_cache_buffer(0)
    lines.append(f"[truncation] layer0 batch cache: {len(buf.data)} bytes, "
                  f"{len(buf.entries)} records in order {[e.sample_id for e in buf.entries]}")
    cut = max(1, len(buf.data) // 2)
    truncated = buf.data[:cut]
    lines.append(f"[truncation] cut buffer to {cut} bytes; bounded per-record decode:")
    for entry in buf.entries:
        result = buf.decode(entry, data=truncated)
        lines.append(
            f"  - {entry.sample_id}: recovered {result.recovered}/{result.expected} "
            f"digits {result.digits} (truncated={result.truncated})"
        )
        if result.truncated:
            try:
                buf.decode(entry, data=truncated, strict=True)
            except rl.TruncatedCacheError as exc:
                lines.append(f"    strict decode raises TruncatedCacheError: {exc}")
    return lines


def main() -> int:
    rt, batch = build_demo_runtime()
    originals = dict(batch)

    print("=== revlayer synthetic demo ===")
    print(f"layers: {[layer.name for layer in rt.layers]}")
    print(f"batch order after reorder: {rt.current_order()}")
    print(f"depths: {rt.runtime_report().depths}")
    print(f"paused flags (s1 intentionally left at checkpoint): "
          f"{rt.runtime_report().paused}")

    print("\n--- per-layer original activations and cache bytes ---")
    for summary in rt.layer_summary():
        print(f"layer {summary['layer_index']} {summary['layer_name']} "
              f"divided={summary['divided_indices']} divisors={summary['divisors']} "
              f"total_cache_bytes={summary['cache_bytes_total']}")
        for entry in summary["samples"]:
            left, right = entry["original_activation"]
            print(f"  sample={entry['sample_id']} cache_bytes={entry['cache_bytes']} "
                  f"remainders={entry['remainders']}")
            print(f"    original left ={left}")
            print(f"    original right={right}")

    bundle = rt.cache_bundle()
    print(f"\nbatch cache bundle total bytes: {bundle.total_bytes()}")
    for li, buf in bundle.items():
        print(f"  layer {li}: {len(buf.data)} payload bytes, "
              f"entries={[(e.sample_id, e.offset, e.length) for e in buf.entries]}")

    print("\n--- truncation / adjacent-sample isolation ---")
    for line in run_truncation_demo(rt):
        print(line)

    print("\n--- reverse layer-by-layer restoration ---")
    all_ok = True
    for sid in rt.current_order():
        trail = rt.restore(sid, to_depth=0)
        state = rt.samples[sid]
        ok = (tuple(state.left), tuple(state.right)) == originals[sid]
        all_ok = all_ok and ok
        print(f"  {sid}: undid {len(trail)} layers; original recovered: {ok}")
    print("\nRESULT:", "ALL ROUND-TRIPS OK" if all_ok else "FAILURE")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
