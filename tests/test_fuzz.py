"""随机化交错操作模糊测试：每一步都与独立参考实现逐项对照。

只用标准库 random，固定种子保证可复现；覆盖入库、换版本（缺失模式变化）、
授权、撤回、迟到撤回、幂等重放的随机交错。
"""

import random
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from revocable.core import EmptyWindowError
from revocable.store import RetractableStore

from tests._reference import reference_fit

P = 4
PENALTY = Fraction(5, 11)
W = "main"


def _rand_value(rng):
    if rng.random() < 0.35:
        return None
    kind = rng.randrange(3)
    if kind == 0:
        return rng.randrange(-4, 5)
    if kind == 1:
        return Fraction(rng.randrange(-3, 4), rng.randrange(1, 5))
    return rng.randrange(0, 3)  # 含 0，偶尔出现 bool 语义无关紧要


class FuzzReference:
    """独立维护每个样本的当前版本特征、授权状态与获准明细。"""

    def __init__(self):
        # sample_id -> {"version": v, "features": tuple, "response": F,
        #               "authorized": bool}
        self.meta = {}
        self.rows = {}

    def active_rows(self):
        return [(m["features"], m["response"])
                for m in self.meta.values() if m["authorized"]]

    def ingest(self, sid, version, features, response):
        prior = self.meta.get(sid)
        if prior is not None and prior["version"] == version:
            return False
        # 换版本：新版本默认未授权，旧贡献（若有）自然消失。
        self.meta[sid] = {
            "version": version,
            "features": tuple(features),
            "response": Fraction(response),
            "authorized": False,
        }
        self.rows.pop(sid, None)
        return True

    def grant(self, sid, version):
        m = self.meta.get(sid)
        if m is None or m["version"] != version:
            return
        if not m["authorized"]:
            m["authorized"] = True
            self.rows[sid] = (m["features"], m["response"])

    def revoke(self, sid, version):
        m = self.meta.get(sid)
        if m is None or m["version"] != version:
            return  # 迟到/未知：无操作
        if m["authorized"]:
            m["authorized"] = False
            self.rows.pop(sid, None)


class TestFuzzAgainstReference(unittest.TestCase):
    def _run_seed(self, seed, use_journal):
        rng = random.Random(seed)
        ref = FuzzReference()
        tmp = tempfile.TemporaryDirectory()
        path = str(Path(tmp.name) / "j.jsonl") if use_journal else None
        store = RetractableStore(P, PENALTY, journal_path=path)
        people = [f"p{i}" for i in range(4)]
        versions = {}
        try:
            for _ in range(400):
                sid = f"s{rng.randrange(0, 9)}"
                person = rng.choice(people)
                action = rng.randrange(6)
                if action < 2 or sid not in ref.meta:
                    # 入库（首份或换版本）
                    new_ver = versions.get(sid, 0) + 1
                    if rng.random() < 0.2 and sid in ref.meta:
                        new_ver = versions[sid]  # 故意重复版本 → 应被拒绝
                    features = tuple(_rand_value(rng) for _ in range(P))
                    response = rng.randrange(-3, 7)
                    if new_ver == versions.get(sid):
                        with self.assertRaises(ValueError):
                            store.ingest(sid, person, new_ver, features,
                                         response, [W])
                    else:
                        versions[sid] = new_ver
                        authorized = rng.random() < 0.6
                        store.ingest(sid, person, new_ver, features,
                                     response, [W], authorized=authorized)
                        ref.ingest(sid, new_ver, features, response)
                        if authorized:
                            ref.grant(sid, new_ver)
                elif action in (2, 3):
                    ver = versions[sid]
                    if rng.random() < 0.25:
                        ver = max(1, ver - 1)  # 老版本事件迟到
                    if action == 2:
                        store.grant(sid, ver)
                        ref.grant(sid, ver)
                    else:
                        store.revoke(sid, ver)
                        ref.revoke(sid, ver)
                else:
                    # 重复撤回当前/老版本，验证幂等
                    ver = versions[sid]
                    store.revoke(sid, ver)
                    store.revoke(sid, ver)
                    ref.revoke(sid, ver)
                    ref.revoke(sid, ver)

                self._assert_match(store, ref)

            # 收尾：重开日志再比对一次（启用日志时）。
            if use_journal:
                store.close()
                store = RetractableStore(P, PENALTY, journal_path=path)
                self._assert_match(store, ref)
        finally:
            store.close()
            tmp.cleanup()

    def _assert_match(self, store, ref):
        expected_rows = ref.active_rows()
        self.assertEqual(store.active_observation_count(W),
                         len(expected_rows))
        if not expected_rows:
            with self.assertRaises(EmptyWindowError):
                store.fit(W)
            return
        model = store.fit(W)
        intercept, coef, means = reference_fit(expected_rows, P, PENALTY)
        self.assertEqual(model.means, means)
        self.assertEqual(model.coef, coef)
        self.assertEqual(model.intercept, intercept)
        self.assertEqual(model.n_observations, len(expected_rows))
        # 运行态分组观测数之和必须等于获准明细行数
        self.assertEqual(
            sum(g.n for g in store.group_stats(W)), len(expected_rows))

    def test_seeds_in_memory(self):
        for seed in range(8):
            with self.subTest(seed=seed, journal=False):
                self._run_seed(seed, use_journal=False)

    def test_seeds_with_journal_replay(self):
        for seed in range(4):
            with self.subTest(seed=seed, journal=True):
                self._run_seed(seed, use_journal=True)


if __name__ == "__main__":
    unittest.main()
