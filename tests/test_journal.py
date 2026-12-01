import json
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from revocable.store import RetractableStore
from revocable.events import (
    AuthorizationEvent,
    IngestEvent,
)

from tests._reference import reference_fit, reference_predict

P = 3
LAMBDA = Fraction(2, 3)
W = "w1"


class Scenario:
    """一套带授权生命周期的操作，同时手工维护获准明细用于对照。"""

    def __init__(self):
        self.rows: dict[str, tuple] = {}

    def run_ingests(self, store):
        dataset = [
            ("s1", "p-a", 1, (1, 2, None), 3),
            ("s2", "p-a", 1, (3, 6, None), 5),
            ("s3", "p-b", 1, (5, None, 1), 7),
            ("s4", "p-b", 1, (7, None, 3), 9),
            ("s5", "p-c", 1,
             (Fraction(1, 2), Fraction(3, 4), Fraction(5, 6)),
             Fraction(11, 2)),
        ]
        for sid, pid, ver, feats, y in dataset:
            store.ingest(sid, pid, ver, feats, y, [W], authorized=True)
            self.rows[sid] = (feats, y)

    def run_changes(self, store):
        # 撤回 p-a 全部样本（列1变为全缺列，其他人填补联动变化）。
        store.revoke("s1", 1)
        store.revoke("s2", 1)
        self.rows.pop("s1")
        self.rows.pop("s2")
        # s3 换版本：缺失模式改变（列1补采到了）。
        store.ingest("s3", "p-b", 2, (5, 8, 1), 7, [W], authorized=True)
        self.rows["s3"] = ((5, 8, 1), 7)
        # 老版本 v1 的撤回晚到。
        store.revoke("s3", 1)
        # 重复撤回同一条。
        store.revoke("s4", 1)
        store.revoke("s4", 1)
        self.rows.pop("s4")
        # 重新授权 s1。
        store.grant("s1", 1)
        self.rows["s1"] = ((1, 2, None), 3)

    def expected(self):
        rows = list(self.rows.values())
        return reference_fit(rows, P, LAMBDA), rows


class TestJournalReplay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "journal.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def _open(self):
        return RetractableStore(P, LAMBDA, journal_path=self.path)

    def test_replay_reproduces_identical_coefficients(self):
        scenario = Scenario()
        store = self._open()
        scenario.run_ingests(store)
        scenario.run_changes(store)
        (intercept, coef, means), rows = scenario.expected()
        model_before = store.fit(W)
        store.close()

        # 模拟进程崩溃后重开：运行态只剩磁盘日志，重放重建一切。
        rebuilt = self._open()
        model_after = rebuilt.fit(W)
        self.assertEqual(model_after.intercept, model_before.intercept)
        self.assertEqual(model_after.coef, model_before.coef)
        self.assertEqual(model_after.means, model_before.means)
        self.assertEqual(model_after.n_observations,
                         model_before.n_observations)

        # 与获准明细重训逐项对上。
        self.assertEqual(model_after.intercept, intercept)
        self.assertEqual(model_after.coef, coef)
        self.assertEqual(model_after.means, means)
        for probe in [(None, None, None), (1, 2, None),
                      (Fraction(1, 7), None, 3)]:
            self.assertEqual(
                rebuilt.predict(W, probe),
                reference_predict(rows, P, LAMBDA, probe))
        rebuilt.close()

    def test_replay_then_continue_works(self):
        scenario = Scenario()
        store = self._open()
        scenario.run_ingests(store)
        store.close()

        rebuilt = self._open()
        scenario.run_changes(rebuilt)
        (intercept, coef, means), _ = scenario.expected()
        model = rebuilt.fit(W)
        self.assertEqual((model.intercept, model.coef, model.means),
                         (intercept, coef, means))
        rebuilt.close()

    def test_duplicate_replay_is_idempotent_in_memory(self):
        store = self._open()
        scenario = Scenario()
        scenario.run_ingests(store)
        scenario.run_changes(store)
        snapshot = store.fit(W)

        # 把日志中的每条事件再“重放”一遍：状态与系数必须保持不变。
        for event in list(store.journal.replay()):
            store._replay(event)
        again = store.fit(W)
        self.assertEqual((again.intercept, again.coef, again.means),
                         (snapshot.intercept, snapshot.coef, snapshot.means))

        # 直接重复应用授权事件也必须幂等（版本守卫 + 授权位守卫）。
        store._apply_auth("s3", 1, "revoke")  # 老版本，迟到
        store._apply_auth("s1", 1, "revoke")
        self.assertFalse(store.is_authorized("s1"))
        store._apply_auth("s1", 1, "revoke")  # 已撤回再来一次
        self.assertEqual(store.active_observation_count(W),
                         snapshot.n_observations - 1)
        store._apply_auth("s1", 1, "grant")
        store._apply_auth("s1", 1, "grant")  # 重复授权
        self.assertEqual(store.fit(W).coef, snapshot.coef)
        store.close()

    def test_truncated_tail_simulating_crash(self):
        # 先写完整前半段，关闭后手工截断最后一条事件，模拟崩溃在写入中。
        scenario = Scenario()
        store = self._open()
        scenario.run_ingests(store)
        store.close()

        lines = Path(self.path).read_text(encoding="utf-8").splitlines()
        # s5 入库带授权会产生 ingest + grant 两条事件，截掉其全部事件，
        # 模拟崩溃在该样本写入完成之前。
        head = [line for line in lines
                if json.loads(line)["sample_id"] != "s5"]
        Path(self.path).write_text(
            "\n".join(head) + "\n", encoding="utf-8")

        rebuilt = self._open()
        # 截断掉的是 s5 的入库；其余四条照常恢复，且可继续追加新事件。
        self.assertIsNone(rebuilt.active_version("s5"))
        self.assertEqual(rebuilt.active_observation_count(W), 4)
        rebuilt.ingest("s6", "p-d", 1, (2, 4, 6), 1, [W],
                       authorized=True)
        self.assertEqual(rebuilt.active_observation_count(W), 5)
        rebuilt.close()

    def test_journal_is_append_only_json_lines(self):
        store = self._open()
        scenario = Scenario()
        scenario.run_ingests(store)
        store.close()
        lines = Path(self.path).read_text(encoding="utf-8").splitlines()
        seqs = [json.loads(line)["seq"] for line in lines]
        self.assertEqual(seqs, list(range(1, len(seqs) + 1)))
        for line in lines:
            obj = json.loads(line)
            self.assertIn(obj["kind"], {"ingest", "auth"})

    def test_ingest_event_roundtrip_preserves_fractions(self):
        event = IngestEvent(
            sample_id="s", person_id="p", version=1,
            features=(Fraction(1, 3), None, 2),
            response=Fraction(5, 2), windows=("w",), seq=1,
        )
        restored = IngestEvent.from_dict(event.to_dict())
        self.assertEqual(restored.features, event.features)
        self.assertEqual(restored.response, event.response)

        auth = AuthorizationEvent(sample_id="s", version=1,
                                  action="revoke", seq=2)
        self.assertEqual(
            AuthorizationEvent.from_dict(auth.to_dict()), auth)


if __name__ == "__main__":
    unittest.main()
