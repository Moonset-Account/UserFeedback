#!/usr/bin/env python3
"""Local verification entry point.

Runs the project's C++ implementation against:
  1. hand-built boundary cases (empty stream, all-zero stream, single-bit
     codes, long zero runs crossing 64-bit windows, ignored padding/junk);
  2. a randomized fuzz suite checked against an independent bit-at-a-time
     reference decoder;
  3. the exact packets produced by the shipped reference N29.cpp, comparing
     symbol counts and the N29 fingerprint for every variant and several
     seeds;
  4. a single-thread performance gate: the whole batch (file read included)
     must finish within 80% of the same-machine N29 reference median.

Usage:  /usr/local/bin/python3 verify.py
Exits non-zero on any failure. Uses only the local workspace and processes.
"""

import os
import re
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.abspath(__file__))
BUILD = os.path.join(ROOT, "build")
N29_SRC = os.path.join(ROOT, "N29.cpp")
DECODER_SRC = os.path.join(ROOT, "src", "decoder.cpp")
GENERATOR_SRC = os.path.join(ROOT, "src", "generator.cpp")
CXX = os.environ.get("CXX", "clang++")
CXXFLAGS = ["-O3", "-std=c++17", "-Wall", "-Wextra"]

MASK64 = (1 << 64) - 1
FP_INIT = 0x1F123BB5
FP_ADD = 0x9E3779B97F4A7C15


def log(msg):
    print(msg, flush=True)


class Failure(Exception):
    pass


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def build_all():
    os.makedirs(BUILD, exist_ok=True)
    targets = [
        (N29_SRC, "N29"),
        (DECODER_SRC, "decoder"),
        (GENERATOR_SRC, "generator"),
    ]
    for src, name in targets:
        out = os.path.join(BUILD, name)
        proc = run([CXX, *CXXFLAGS, src, "-o", out])
        if proc.returncode != 0:
            raise Failure(f"compilation failed for {src}:\n{proc.stderr}")
    return {name: os.path.join(BUILD, name) for _, name in targets}


def pack_stream(values, junk=0, valid_bits=None):
    """Encode symbols (zero run + terminating one) into an input file body."""
    bitstr = "".join("0" * v + "1" for v in values)
    bits = len(bitstr)
    bitstr += "0" * ((-bits) % 8)
    packet = bytes(
        int(bitstr[i:i + 8], 2) for i in range(0, len(bitstr), 8)
    ) + b"\xaa" * junk
    declared = bits if valid_bits is None else valid_bits
    return struct.pack("<Q", declared) + packet, bits


def naive_decode(blob):
    """Independent bit-at-a-time reference, mirroring N29's semantics."""
    bits = struct.unpack("<Q", blob[:8])[0]
    packet = blob[8:]
    out = []
    zeros = 0
    for i in range(bits):
        if (packet[i // 8] >> (7 - (i % 8))) & 1:
            out.append(zeros)
            zeros = 0
        else:
            zeros += 1
    return out


def fingerprint(values):
    h = FP_INIT
    for v in values:
        h ^= (v + FP_ADD + ((h << 6) & MASK64) + (h >> 2)) & MASK64
    return h


def decode_file(bins, path, tmp):
    out_path = os.path.join(tmp, "out.u64")
    proc = run([bins["decoder"], "decode", path, out_path])
    if proc.returncode != 0:
        raise Failure(f"decoder failed: {proc.stderr}")
    raw = open(out_path, "rb").read()
    return list(struct.unpack("<%dQ" % (len(raw) // 8), raw))


def check_boundary(bins, tmp):
    log("[1/4] boundary and edge cases")
    cases = [
        [],
        [0],
        [0, 0],
        [1],
        [2],
        [10],
        [0] * 8,
        [63], [64], [65],
        [127], [128], [129], [200],
        [0, 1, 0, 2, 0, 3, 0, 0, 0],
        list(range(20)),
        [0] * 70,
        [63, 0, 64, 0, 65],
        [7] * 9,
        [10, 0, 0, 5, 63, 64, 1, 2, 3],
    ]
    path = os.path.join(tmp, "edge.bin")
    for idx, values in enumerate(cases):
        blob, _ = pack_stream(values)
        with open(path, "wb") as f:
            f.write(blob)
        got = decode_file(bins, path, tmp)
        expected = naive_decode(blob)
        if got != expected:
            raise Failure(f"edge case {idx} {values[:8]}... mismatch:\n"
                          f"  got={got[:12]}\n  exp={expected[:12]}")

    # all-zero stream of 40 valid bits produces no symbol
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", 40) + b"\x00" * 5)
    if decode_file(bins, path, tmp) != []:
        raise Failure("all-zero stream produced symbols")

    # empty (zero-bit) stream
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", 0))
    if decode_file(bins, path, tmp) != []:
        raise Failure("empty stream produced symbols")

    # trailing junk bytes beyond the packet must be ignored
    blob, _ = pack_stream([0, 1, 2], junk=4)
    with open(path, "wb") as f:
        f.write(blob)
    if decode_file(bins, path, tmp) != [0, 1, 2]:
        raise Failure("trailing junk bytes were not ignored")

    # padding bits inside the last byte must not form symbols
    values = [3, 0, 2]
    blob, _ = pack_stream(values)  # 9 valid bits, 7 padding zeros
    with open(path, "wb") as f:
        f.write(blob)
    if decode_file(bins, path, tmp) != values:
        raise Failure("padding bits were decoded as symbols")
    log("      OK: %d crafted cases + zero/empty/junk/padding" % len(cases))


def check_fuzz(bins, tmp):
    import random
    log("[2/4] randomized fuzz against bit-at-a-time reference")
    rng = random.Random(20261212)
    path = os.path.join(tmp, "fuzz.bin")
    total = 0

    for _ in range(300):
        n = rng.randint(1, 400)
        values = [rng.randint(0, 80) for _ in range(n)]
        blob, _ = pack_stream(values)
        with open(path, "wb") as f:
            f.write(blob)
        got = decode_file(bins, path, tmp)
        expected = naive_decode(blob)
        total += 1
        if got != expected:
            raise Failure(f"fuzz length {n} mismatch")

    # long runs spanning several 64-bit windows
    for v in [62, 63, 64, 65, 126, 127, 128, 129, 190, 191, 192, 193,
              255, 256, 257, 500, 1000]:
        blob, _ = pack_stream([v])
        with open(path, "wb") as f:
            f.write(blob)
        total += 1
        if decode_file(bins, path, tmp) != [v]:
            raise Failure(f"long run {v} mismatch")

    # streams ending in zeros without a terminating 1-bit
    for _ in range(60):
        head = [rng.randint(0, 20) for _ in range(rng.randint(0, 30))]
        extra = rng.randint(1, 150)
        bitstr = "".join("0" * v + "1" for v in head) + "0" * extra
        bits = len(bitstr)
        padded = bitstr + "0" * ((-bits) % 8)
        packet = bytes(int(padded[i:i + 8], 2)
                       for i in range(0, len(padded), 8))
        blob = struct.pack("<Q", bits) + packet
        with open(path, "wb") as f:
            f.write(blob)
        total += 1
        if decode_file(bins, path, tmp) != naive_decode(blob):
            raise Failure("trailing-zero fuzz mismatch")

    # determinism: identical input decoded repeatedly
    blob, _ = pack_stream([rng.randint(0, 50) for _ in range(500)])
    with open(path, "wb") as f:
        f.write(blob)
    first = decode_file(bins, path, tmp)
    for _ in range(4):
        if decode_file(bins, path, tmp) != first:
            raise Failure("non-deterministic decode results")
    log(f"      OK: {total} fuzz cases + determinism")


def check_reference(bins, tmp):
    log("[3/4] exact match with shipped N29 reference (count + fingerprint)")
    for kind in (0, 1, 2):
        for seed in (17, 1, 99, 20261212):
            packet_path = os.path.join(tmp, f"k{kind}_s{seed}.bin")
            proc = run([bins["generator"], str(kind), str(seed), packet_path])
            if proc.returncode != 0:
                raise Failure(f"generator failed: {proc.stderr}")
            got = decode_file(bins, packet_path, tmp)

            ref = run([bins["N29"], str(kind), str(seed), "1"])
            if ref.returncode != 0:
                raise Failure(f"N29 failed: {ref.stderr}")
            ref_count, ref_fp = (int(x) for x in ref.stdout.split()[:2])

            if len(got) != ref_count:
                raise Failure(
                    f"kind={kind} seed={seed}: count {len(got)} != {ref_count}")
            if fingerprint(got) != ref_fp:
                raise Failure(
                    f"kind={kind} seed={seed}: fingerprint mismatch")
    log("      OK: 3 variants x 4 seeds, all counts and fingerprints match")


def check_performance(bins, tmp):
    log("[4/4] single-thread performance gate (<= 80% of N29 median)")
    packet_path = os.path.join(tmp, "perf.bin")
    proc = run([bins["generator"], "1", "17", packet_path])
    if proc.returncode != 0:
        raise Failure(f"generator failed: {proc.stderr}")

    repeats = "9"
    base_medians = []
    for _ in range(3):
        ref = run([bins["N29"], "1", "17", repeats])
        if ref.returncode != 0:
            raise Failure(f"N29 bench failed: {ref.stderr}")
        base_medians.append(float(ref.stdout.split()[2]))

    ours_best = []
    for _ in range(3):
        dec = run([bins["decoder"], "bench", packet_path, repeats])
        if dec.returncode != 0:
            raise Failure(f"decoder bench failed: {dec.stderr}")
        match = re.search(r"best_ms=([0-9.]+)", dec.stdout)
        if not match:
            raise Failure(f"cannot parse bench output: {dec.stdout!r}")
        ours_best.append(float(match.group(1)))

    baseline = statistics.median(base_medians)
    ours = min(ours_best)
    threshold = 0.8 * baseline
    ratio = ours / baseline
    log(f"      N29 medians (ms): {[round(x, 3) for x in base_medians]}")
    log(f"      decoder best (ms): {[round(x, 3) for x in ours_best]}")
    log(f"      ours={ours:.3f} ms  baseline={baseline:.3f} ms  "
        f"ratio={ratio:.3f}  80% threshold={threshold:.3f} ms")
    if ours > threshold:
        raise Failure(
            f"performance gate failed: {ours:.3f} ms > {threshold:.3f} ms")
    log("      OK: within 80% of the reference time")


def main():
    if not os.path.exists(N29_SRC):
        log(f"ERROR: reference source missing: {N29_SRC}")
        return 2
    if shutil.which(CXX) is None:
        log(f"ERROR: compiler not found: {CXX}")
        return 2
    try:
        bins = build_all()
        with tempfile.TemporaryDirectory(prefix="n29_verify_", dir=ROOT) as tmp:
            check_boundary(bins, tmp)
            check_fuzz(bins, tmp)
            check_reference(bins, tmp)
            check_performance(bins, tmp)
    except Failure as exc:
        log(f"VERIFY FAILED: {exc}")
        return 1
    log("ALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
