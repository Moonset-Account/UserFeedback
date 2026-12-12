"""本地核验入口：/usr/local/bin/python3 verify.py

对 tier 0/1/2 分别真实运行参考材料 B25.py 与项目实现 solution.py（各起两个
gloo 进程），核验：
  1. 实现两进程逐类结果完全相同（含逐位一致的浮点值）；
  2. 实现结果与参考材料的全量归约结果完全一致；
  3. 每批双方提交通信的 64 位字合计 <= 128；
  4. 全空类（tier 2 第 2 类）两项数值为零且观测标志为缺失；
  5. 有效观测等权参与：用纯 Python 按同一种子重放数据，独立核对均值。
全部通过返回 0，否则非零。
"""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable
TIERS = (0, 1, 2)
SEED = 17
WORD_BUDGET = 128

failures = []


def check(name, ok, detail=""):
    status = "PASS" if ok else "FAIL"
    print(f"  [{status}] {name}" + (f" — {detail}" if detail else ""))
    if not ok:
        failures.append(name)


def run(script, tier, seed):
    proc = subprocess.run(
        [PY, str(HERE / script), str(tier), str(seed)],
        capture_output=True, text=True, timeout=300, cwd=HERE,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"{script} tier={tier} 运行失败:\n{proc.stderr[-2000:]}")
    return json.loads(proc.stdout)


def replay_expected(tier, seed):
    """纯 Python 重放数据生成，独立计算全局逐类统计（等权）。"""
    import torch
    n, k = (22, 12) if not tier else (16000, 17)
    cnt = [0] * k
    s1 = [0] * k
    s2 = [0] * k
    for rank in (0, 1):
        g = torch.Generator().manual_seed(seed + rank * 23)
        group = torch.randint(0, k, (n,), generator=g).tolist()
        actual = torch.randint(-125, 126, (n,), generator=g).tolist()
        pred = torch.randint(-120, 120, (n,), generator=g).tolist()
        use = (torch.rand(n, generator=g) > (0.1 if rank == 0 else 0.88)).tolist()
        if tier == 2:
            use = [u and gr != 2 for u, gr in zip(use, group)]
        for gr, a, p, u in zip(group, actual, pred, use):
            if u:
                r = a - p
                cnt[gr] += 1
                s1[gr] += r
                s2[gr] += r * r
    out = []
    for j in range(k):
        if cnt[j] > 0:
            out.append([1.0, s1[j] / cnt[j], s2[j] / cnt[j]])
        else:
            out.append([0.0, 0.0, 0.0])
    return out


print("B25 分布式逐类残差统计 — 本地核验")
for tier in TIERS:
    print(f"\n== tier {tier} (seed={SEED}) ==")
    impl = run("solution.py", tier, SEED)
    ref = run("B25.py", tier, SEED)

    words = [r["input_words_for_communication"] for r in impl]
    total = sum(words)
    print(f"  观测: 每方提交 {words[0]} 个 64 位字, 双方合计 {total} 字 (上限 {WORD_BUDGET})")
    check("通信字预算", total <= WORD_BUDGET, f"合计 {total} <= {WORD_BUDGET}")

    same_ranks = impl[0]["values"] == impl[1]["values"]
    check("两进程结果逐类相同", same_ranks)

    k = impl[0]["shape"][0]
    check("输出形状", impl[0]["shape"] == [k, 3] and impl[1]["shape"] == [k, 3],
          f"shape={impl[0]['shape']}")

    match_ref = impl[0]["values"] == ref[0]["values"] and impl[1]["values"] == ref[1]["values"]
    check("与参考材料结果一致", match_ref)

    expected = replay_expected(tier, SEED)
    got = impl[0]["values"]
    ok_replay = all(
        row_g[0] == row_e[0] and abs(row_g[1] - row_e[1]) < 1e-12
        and abs(row_g[2] - row_e[2]) < 1e-12
        for row_g, row_e in zip(got, expected)
    )
    check("独立重放核对（等权均值）", ok_replay)

    empty_ok = True
    empty_classes = []
    for j, row in enumerate(got):
        if row[0] == 0.0:
            empty_classes.append(j)
            if row[1] != 0.0 or row[2] != 0.0:
                empty_ok = False
    check("全空类数值为零且标缺失", empty_ok,
          f"缺失类: {empty_classes if empty_classes else '无'}")

    if tier == 2:
        check("tier 2 第 2 类为全空类", got[2] == [0.0, 0.0, 0.0],
              f"class2={got[2]}")

    n_valid = sum(1 for row in expected if row[0] == 1.0)
    print(f"  观测: 共 {k} 类, 有观测 {n_valid} 类, 缺失 {k - n_valid} 类")
    print(f"  观测: 第 0 类 = {got[0]}")

print()
if failures:
    print(f"核验失败: {len(failures)} 项未通过: {failures}")
    sys.exit(1)
print("核验通过: 全部检查满足题面指标。")
