import unittest
from fractions import Fraction

from revocable.core import EmptyWindowError
from revocable.store import RetractableStore

from tests._reference import reference_fit, reference_predict

P = 3
LAMBDA = Fraction(3, 7)
W = "w1"


class _Rows:
    """测试辅助：手工维护每个窗口的获准明细，模拟“从获准明细重新训练”。"""

    def __init__(self):
        self.rows = {}

    def add(self, window, sample_id, features, response):
        self.rows.setdefault(window, {})[sample_id] = (
            tuple(features), Fraction(response))

    def remove(self, window, sample_id):
        self.rows.get(window, {}).pop(sample_id, None)

    def as_list(self, window):
        return list(self.rows.get(window, {}).values())


def build_store(tmp_path=None):
    path = str(tmp_path / "journal.jsonl") if tmp_path else None
    return RetractableStore(P, LAMBDA, journal_path=path)


def grant_with_rows(store, rows, sample_id, version, window,
                    features, response):
    store.ingest(sample_id, f"person-{sample_id[0]}", version,
                 features, response, [window], authorized=True)
    rows.add(window, sample_id, features, response)


class TestStoreBasics(unittest.TestCase):
    def setUp(self):
        self.store = build_store()
        self.rows = _Rows()

    def tearDown(self):
        self.store.close()

    def test_unauthorized_observations_not_counted(self):
        self.store.ingest("s1", "p1", 1, (1, 2, 3), 4, [W])
        self.assertEqual(self.store.active_observation_count(W), 0)
        with self.assertRaises(EmptyWindowError):
            self.store.fit(W)
        self.store.grant("s1", 1)
        self.assertEqual(self.store.active_observation_count(W), 1)

    def test_same_version_reingest_rejected(self):
        self.store.ingest("s1", "p1", 1, (1, 2, 3), 4, [W])
        with self.assertRaises(ValueError):
            self.store.ingest("s1", "p1", 1, (2, 3, 4), 5, [W])

    def test_feature_width_validation(self):
        with self.assertRaises(ValueError):
            self.store.ingest("s1", "p1", 1, (1, 2), 1, [W])

    def test_revoke_unknown_sample_is_noop(self):
        self.assertEqual(self.store.revoke("ghost", 1), ())
        self.assertEqual(self.store.grant("ghost", 1), ())

    def test_regrant_after_revoke(self):
        grant_with_rows(self.store, self.rows, "s1", 1, W,
                        (1, 2, 3), 4)
        self.store.revoke("s1", 1)
        self.rows.remove(W, "s1")
        self.assertEqual(self.store.active_observation_count(W), 0)
        self.store.grant("s1", 1)
        self.rows.add(W, "s1", (1, 2, 3), 4)
        self.assert_against_reference()

    def assert_against_reference(self):
        model = self.store.fit(W)
        intercept, coef, means = reference_fit(
            self.rows.as_list(W), P, LAMBDA)
        self.assertEqual(model.intercept, intercept)
        self.assertEqual(model.coef, coef)
        self.assertEqual(model.means, means)
        for probe in [(None, None, None), (1, None, 5),
                      (Fraction(1, 2), 3, None), (0, 0, 0)]:
            self.assertEqual(
                self.store.predict(W, probe),
                reference_predict(self.rows.as_list(W), P, LAMBDA, probe),
            )


class TestRetractionPropagation(unittest.TestCase):
    """题面点名场景：删走一个人的观测后，其他人的缺失填补值也跟着变。"""

    def setUp(self):
        self.store = build_store()
        self.rows = _Rows()

    def tearDown(self):
        self.store.close()

    def populate(self):
        # 列1 只有 p-a 的两份样本有值；p-b 的样本列1缺失，
        # 因此列1均值完全依赖 p-a——撤回 p-a 后该列变为全缺列（填 0），
        # p-b 的填补值必然变化。
        data = [
            ("s1", "p-a", (1, 2, 1), 3),
            ("s2", "p-a", (3, 6, 2), 5),
            ("s3", "p-b", (5, None, 3), 7),
            ("s4", "p-b", (7, None, 4), 9),
        ]
        for sid, pid, feats, y in data:
            self.store.ingest(sid, pid, 1, feats, y, [W], authorized=True)
            self.rows.add(W, sid, feats, y)

    def test_full_lifecycle_matches_reference(self):
        self.populate()
        self.assert_coef_matches()

        # 初始列1均值 = (2+6)/2 = 4，s3/s4 按 4 填补。
        self.assertEqual(self.store.column_means(W)[1], Fraction(4))

        # 撤回 p-a 的全部样本：列1再无非缺失值 → 全缺列填 0，
        # s3/s4 的列1填补从 4 变为 0，整体系数随之改变。
        self.store.revoke("s1", 1)
        self.store.revoke("s2", 1)
        self.rows.remove(W, "s1")
        self.rows.remove(W, "s2")
        self.assertEqual(self.store.column_means(W)[1], Fraction(0))
        self.assertEqual(self.store.active_observation_count(W), 2)
        self.assert_coef_matches()

        # 恢复一份授权，均值与系数再次联动变化。
        self.store.grant("s1", 1)
        self.rows.add(W, "s1", (1, 2, 1), 3)
        self.assertEqual(self.store.column_means(W)[1], Fraction(2))
        self.assert_coef_matches()

    def assert_coef_matches(self):
        model = self.store.fit(W)
        intercept, coef, means = reference_fit(
            self.rows.as_list(W), P, LAMBDA)
        self.assertEqual(model.means, means)
        self.assertEqual(model.coef, coef)
        self.assertEqual(model.intercept, intercept)
        self.assertEqual(
            model.n_observations, len(self.rows.as_list(W)))
        for probe in [(None, None, None), (2, None, Fraction(1, 3))]:
            self.assertEqual(
                self.store.predict(W, probe),
                reference_predict(self.rows.as_list(W), P, LAMBDA, probe))

    def test_group_stats_are_person_by_mask(self):
        self.populate()
        stats = self.store.group_stats(W)
        keys = {(g.mask, g.n) for g in stats}
        # 两个人 × 两种缺失模式，每组各 2 条。
        self.assertEqual(keys, {((0, 1, 2), 2), ((0, 2), 2)})

        self.store.revoke("s1", 1)
        stats = self.store.group_stats(W)
        keys = {(g.mask, g.n) for g in stats}
        self.assertEqual(keys, {((0, 1, 2), 1), ((0, 2), 2)})

        self.store.revoke("s2", 1)
        stats = self.store.group_stats(W)
        self.assertEqual({(g.mask, g.n) for g in stats}, {((0, 2), 2)})


class TestVersioning(unittest.TestCase):
    def setUp(self):
        self.store = build_store()
        self.rows = _Rows()

    def tearDown(self):
        self.store.close()

    def test_version_replace_moves_contribution(self):
        self.store.ingest("s1", "p-a", 1, (1, None, 2), 3,
                          [W], authorized=True)
        self.rows.add(W, "s1", (1, None, 2), 3)
        self.assertEqual(self.store.active_version("s1"), 1)

        # 换版本：新特征缺失模式不同（列0变缺失、列1出现），
        # 先减旧贡献再按新缺失模式归组。
        affected = self.store.ingest("s1", "p-a", 2, (None, 5, 2), 8,
                                     [W], authorized=True)
        self.assertEqual(affected, (W,))
        self.rows.remove(W, "s1")
        self.rows.add(W, "s1", (None, 5, 2), 8)
        self.assertEqual(self.store.active_version("s1"), 2)

        stats = self.store.group_stats(W)
        self.assertEqual(len(stats), 1)
        self.assertEqual(stats[0].mask, (1, 2))
        self.assertEqual(stats[0].n, 1)
        self._assert_matches()

    def test_late_revoke_of_old_version_does_not_touch_new(self):
        self.store.ingest("s1", "p-a", 1, (1, 2, 3), 4,
                          [W], authorized=True)
        self.store.ingest("s1", "p-a", 2, (2, 4, 6), 8,
                          [W], authorized=True)
        self.assertEqual(self.store.active_observation_count(W), 1)

        # 老版本 v1 的撤回晚到：不得误删当前 v2 样本。
        affected = self.store.revoke("s1", 1)
        self.assertEqual(affected, (W,))
        self.assertTrue(self.store.is_authorized("s1"))
        self.assertEqual(self.store.active_observation_count(W), 1)
        model = self.store.fit(W)
        self.assertEqual(model.means, (Fraction(2), Fraction(4), Fraction(6)))

        # 当前版本 v2 的撤回正常生效。
        self.store.revoke("s1", 2)
        self.assertFalse(self.store.is_authorized("s1"))
        self.assertEqual(self.store.active_observation_count(W), 0)

        # 再来一条更老的迟到撤回，仍然无副作用、可重复。
        self.store.revoke("s1", 1)
        self.store.revoke("s1", 1)
        self.assertEqual(self.store.active_observation_count(W), 0)

    def test_revoke_is_idempotent(self):
        self.store.ingest("s1", "p-a", 1, (1, 2, 3), 4,
                          [W], authorized=True)
        self.store.revoke("s1", 1)
        self.store.revoke("s1", 1)
        self.store.revoke("s1", 1)
        self.assertEqual(self.store.active_observation_count(W), 0)

    def test_version_replace_keeps_unauthorized_state(self):
        # 未授权样本换版本后仍是未授权，不会偷偷进入窗口。
        self.store.ingest("s1", "p-a", 1, (1, 2, 3), 4, [W])
        self.store.ingest("s1", "p-a", 2, (2, 3, 4), 5, [W])
        self.assertEqual(self.store.active_observation_count(W), 0)
        self.assertFalse(self.store.is_authorized("s1"))

    def _assert_matches(self):
        model = self.store.fit(W)
        intercept, coef, means = reference_fit(
            self.rows.as_list(W), P, LAMBDA)
        self.assertEqual((model.intercept, model.coef, model.means),
                         (intercept, coef, means))


class TestMultiWindowAndRational(unittest.TestCase):
    def setUp(self):
        self.store = build_store()
        self.rows = _Rows()

    def tearDown(self):
        self.store.close()

    def test_sample_in_multiple_windows_affected_reporting(self):
        affected = self.store.ingest("s1", "p-a", 1, (1, 2, 3), 4,
                                     ["wA", "wB"], authorized=True)
        self.assertEqual(affected, ("wA", "wB"))
        self.assertEqual(self.store.windows(), ("wA", "wB"))
        self.assertEqual(self.store.active_observation_count("wA"), 1)
        self.assertEqual(self.store.active_observation_count("wB"), 1)

        # 换版本只归入 wC：受影响窗口为旧并集 ∪ 新窗口。
        affected = self.store.ingest("s1", "p-a", 2, (1, 2, 3), 4,
                                     ["wC"], authorized=True)
        self.assertEqual(affected, ("wA", "wB", "wC"))
        self.assertEqual(self.store.active_observation_count("wA"), 0)
        self.assertEqual(self.store.active_observation_count("wB"), 0)
        self.assertEqual(self.store.active_observation_count("wC"), 1)

    def test_rational_features_match_reference(self):
        data = [
            ("s1", "p-a", (Fraction(1, 3), Fraction(2, 5), None),
             Fraction(7, 2)),
            ("s2", "p-a", (Fraction(3, 2), None, Fraction(4, 9)),
             Fraction(5, 6)),
            ("s3", "p-b", (Fraction(5, 4), Fraction(1, 6),
                           Fraction(2, 3)), Fraction(8, 3)),
        ]
        for sid, pid, feats, y in data:
            self.store.ingest(sid, pid, 1, feats, y, [W],
                              authorized=True)
            self.rows.add(W, sid, feats, y)
        model = self.store.fit(W)
        intercept, coef, means = reference_fit(
            self.rows.as_list(W), P, LAMBDA)
        self.assertEqual(model.intercept, intercept)
        self.assertEqual(model.coef, coef)
        self.assertEqual(model.means, means)

        # 撤回一条后仍逐项一致（均值变化 → 填补变化 → 系数变化）。
        self.store.revoke("s2", 1)
        self.rows.remove(W, "s2")
        model = self.store.fit(W)
        intercept, coef, means = reference_fit(
            self.rows.as_list(W), P, LAMBDA)
        self.assertEqual((model.intercept, model.coef, model.means),
                         (intercept, coef, means))

    def test_one_person_many_samples_grouped_together(self):
        for i, feats in enumerate([(1, 2, 3), (2, 3, 4), (3, 4, 5)], 1):
            self.store.ingest(f"s{i}", "p-a", 1, feats, i,
                              [W], authorized=True)
        stats = self.store.group_stats(W)
        self.assertEqual(len(stats), 1)  # 同一人、同一缺失模式 → 一个组
        self.assertEqual(stats[0].n, 3)


if __name__ == "__main__":
    unittest.main()
