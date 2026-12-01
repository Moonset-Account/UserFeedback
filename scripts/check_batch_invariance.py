import pathlib
import random
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import conv_receiver as cr

code = cr.ConvolutionalCode(
    [[(s, (u ^ (s >> 1), u ^ (s & 1))) for u in (0, 1)] for s in range(4)]
)
rng = random.Random(77)
bad = 0
trials = 0
for trial in range(300):
    info_len = rng.randint(2, 12)
    pat = tuple(rng.choice((0, 1)) for _ in range(rng.randint(1, 7)))
    if not any(pat):
        pat = (1,) + pat[1:]
    mode = rng.choice(["tail-biting", "terminated"])
    kw = {}
    if mode == "terminated":
        kw = {"start_state": rng.randrange(4), "end_state": rng.randrange(4)}
    probe = cr.FrameReceiver(code, pat, None, info_len, termination=mode, **kw)
    n = probe.expected_cost_count
    costs = [(rng.randint(0, 3), rng.randint(0, 3)) for _ in range(n)]
    try:
        ref = cr.decode_frame(
            code, pat, None, costs, info_len, termination=mode, **kw
        )
    except cr.NoValidPathError:
        continue
    recv = cr.FrameReceiver(code, pat, None, info_len, termination=mode, **kw)
    i = 0
    while i < n:
        step = rng.randint(1, 4)
        recv.feed(costs[i : i + step])
        i += step
    got = recv.finalize()
    trials += 1
    if got != ref:
        bad += 1
        print("mismatch", trial)
print("batch-invariance trials:", trials, "mismatches:", bad)
