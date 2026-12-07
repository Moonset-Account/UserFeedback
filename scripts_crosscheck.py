"""独立交叉验证（临时脚本，不进入测试套件）。

用朴素递归路径枚举（与 acceptor 包完全独立的第二套实现）对拍 DP 版
visible_distribution；随机生成仅含合成数据的 DAG 型 FSM，覆盖合流、
多时长、静默/发包混合、截断与两种发射模式。
"""

from fractions import Fraction
import random
import sys

sys.path.insert(0, ".")
from acceptor import FSM, Packet, SILENCE, Transition, compare_machines  # noqa: E402
from acceptor.observation import visible_distribution  # noqa: E402


def brute_force_distribution(fsm, window, emission):
    """独立实现：递归展开每条完整路径并直接累加可见词概率。"""
    dist = {}

    def walk(state, t, word, mass):
        if t >= window:
            assert len(word) == window
            dist[word] = dist.get(word, Fraction(0)) + mass
            return
        edges = fsm.outgoing.get(state)
        if not edges:
            walk(state, window, word + (SILENCE,) * (window - t), mass)
            return
        for tr in edges:
            span = min(tr.duration, window - t)
            seg = [SILENCE] * span
            if tr.packet_length is not None and tr.duration > 0:
                idx = tr.duration - 1 if emission == "end" else 0
                if idx < span:
                    seg[idx] = Packet(tr.packet_length)
            new_word = word + tuple(seg)
            walk(tr.target, t + tr.duration, new_word, mass * tr.probability)

    walk(fsm.initial_state, 0, (), Fraction(1))
    return dist


def random_dag_fsm(rng):
    n = rng.randint(1, 5)
    states = [f"s{i}" for i in range(n)]
    edges = []
    for i, src in enumerate(states):
        if i == n - 1:
            continue  # 末状态作为终止状态
        choices = rng.randint(1, 3)
        targets = rng.sample(states[i + 1:], min(choices, n - i - 1)) if i < n - 1 else []
        if not targets:
            continue
        weights = [rng.randint(1, 5) for _ in targets]
        total = sum(weights)
        for j, dst in enumerate(targets):
            duration = rng.randint(0, 3)
            packet = None if rng.random() < 0.5 else rng.randint(1, 9)
            edges.append(
                Transition(
                    src, dst, Fraction(weights[j], total), duration, packet
                )
            )
    if not edges:  # 单状态机：加一条自环转移使分布非平凡（非 0 时长，避免环问题）
        edges = [Transition(states[0], states[0], 1, rng.randint(1, 2),
                            rng.choice([None, 5]))]
    return FSM(states[0], tuple(edges))


def main():
    rng = random.Random(20261208)
    trials = 400
    for trial in range(trials):
        fsm_a = random_dag_fsm(rng)
        fsm_b = random_dag_fsm(rng)
        window = rng.randint(0, 6)
        emission = rng.choice(["end", "start"])

        for fsm in (fsm_a, fsm_b):
            dp = visible_distribution(fsm, window, emission)
            brute = brute_force_distribution(fsm, window, emission)
            assert dp == brute, (trial, "DP 与朴素枚举分布不一致", fsm, window, emission)
            assert sum(dp.values(), Fraction(0)) == 1, "分布质量不为 1"
            assert all(len(w) == window for w in dp), "可见词长度不等于窗长"

        result = compare_machines(fsm_a, fsm_b, window, emission)
        # 独立核验 agreement：逐词 min 求和
        expected_agreement = sum(
            (min(p, result.distribution_right.get(w, Fraction(0)))
             for w, p in result.distribution_left.items()),
            Fraction(0),
        )
        assert result.agreement_probability == expected_agreement
        if result.equivalent:
            assert result.distribution_left == result.distribution_right
            assert result.agreement_probability == 1
            assert result.shortest_distinguishing_prefixes == ()
        else:
            assert result.distribution_left != result.distribution_right
            assert result.agreement_probability < 1
            prefixes = result.shortest_distinguishing_prefixes
            assert prefixes, "不等价却没有区分前缀"
            lengths = {len(p.prefix) for p in prefixes}
            assert len(lengths) == 1
            min_len = lengths.pop()
            # 更短的所有前缀边缘必须完全一致
            for shorter in range(1, min_len):
                ma = {}
                mb = {}
                for w, p in result.distribution_left.items():
                    ma[w[:shorter]] = ma.get(w[:shorter], Fraction(0)) + p
                for w, p in result.distribution_right.items():
                    mb[w[:shorter]] = mb.get(w[:shorter], Fraction(0)) + p
                assert ma == mb, f"长度 {shorter} 的前缀本应不可区分"
            # 报告的每个前缀确实分歧，且概率为对应边缘质量
            for d in prefixes:
                k = len(d.prefix)
                pa = sum(
                    (p for w, p in result.distribution_left.items()
                     if w[:k] == d.prefix),
                    Fraction(0),
                )
                pb = sum(
                    (p for w, p in result.distribution_right.items()
                     if w[:k] == d.prefix),
                    Fraction(0),
                )
                assert pa == d.probability_left and pb == d.probability_right
                assert pa != pb

    # 截断专项不变量：end 模式下，任何 d > W 的发包转移在窗内等同于静默
    for window in range(1, 5):
        sender = FSM("s0", (Transition("s0", "t", 1, window + rng.randint(1, 3), 77),))
        silent = FSM("s0", (Transition("s0", "t", 1, window),))
        assert compare_machines(sender, silent, window, "end").equivalent
        # start 模式下第一个时隙必然可见该包
        dist = visible_distribution(sender, window, "start")
        (only_word, only_mass), = dist.items()
        assert only_word[0] == Packet(77) and only_mass == 1

    print(f"OK: {trials} 组随机合成 FSM 对拍 + 全部不变量核验通过")


if __name__ == "__main__":
    main()
