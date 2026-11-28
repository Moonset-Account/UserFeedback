"""诊断包导出模块测试。

覆盖题面要求：
1. 同批次关联保留 + 第三方只见随机编号
2. 换板前后板件代号独立计算
3. 批次代号按外发许可范围分配
4. 批次中允许延后登记的板件
5. 分批外发不更换已通知代号
6. 更正误绑同步更新可见关联与内部映射
7. 合并两个已外发代号须等待裁决
8. 同设备跨两家售后的可关联视图
以及交错 / 边界情形（事件乱序、空导出、越权批次、非法更正等）。
"""

import json
import unittest

from diagnostic_export import (
    CorrectionStatus,
    DiagnosticExportModule,
    parse_event,
)


def make_module(seed=7):
    return DiagnosticExportModule(seed=seed)


def base_events():
    """混合事件流：批次引用 + 两台同批次设备铭牌 + 一台其他批次设备。"""
    return [
        {"type": "batch_reference", "batch": "BATCH-1", "oem": "OEM-A",
         "description": "2026Q3 生产批次"},
        {"type": "nameplate", "device": "D1", "serial": "SN-001",
         "model": "M-X", "batch": "BATCH-1"},
        {"type": "nameplate", "device": "D2", "serial": "SN-002",
         "model": "M-X", "batch": "BATCH-1"},
        {"type": "nameplate", "device": "D3", "serial": "SN-003",
         "model": "M-Y", "batch": "BATCH-2"},
    ]


class TestBatchAssociationAndPseudonymity(unittest.TestCase):
    """同一生产批次内关联保留；第三方只见随机编号。"""

    def setUp(self):
        self.mod = make_module()
        self.mod.ingest_all(base_events())
        self.mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        self.pkg = self.mod.export("LIC-A")

    def test_same_batch_devices_share_batch_code(self):
        codes = {r["device"]: r["batch"] for r in self.pkg["records"]
                 if r["device"] is not None}
        self.assertEqual(len(codes), 2)  # D3 不在许可范围内
        self.assertEqual(len(set(codes.values())), 1)  # 同批次同代号

    def test_out_of_scope_batch_excluded(self):
        blob = json.dumps(self.pkg, ensure_ascii=False)
        self.assertNotIn("BATCH-2", blob)
        self.assertNotIn("SN-003", blob)

    def test_only_random_codes_visible(self):
        blob = json.dumps(self.pkg, ensure_ascii=False)
        for internal in ("D1", "D2", "D3", "SN-001", "SN-002",
                         "BATCH-1", "BATCH-2"):
            self.assertNotIn(internal, blob)
        for rec in self.pkg["records"]:
            self.assertTrue(rec["record"].startswith("RC-"))
            if rec["device"]:
                self.assertTrue(rec["device"].startswith("DV-"))
            if rec["batch"]:
                self.assertTrue(rec["batch"].startswith("BT-"))

    def test_payload_whitelisted(self):
        for rec in self.pkg["records"]:
            self.assertNotIn("serial", rec["payload"])
        # 非标识字段（型号、原厂描述）保留
        models = {r["payload"].get("model") for r in self.pkg["records"]
                  if r["kind"] == "nameplate"}
        self.assertEqual(models, {"M-X"})


class TestBoardReplacementIndependence(unittest.TestCase):
    """换板前后板件代号独立计算。"""

    def test_board_codes_independent_across_replacement(self):
        mod = make_module()
        mod.ingest_all(base_events())
        mod.ingest({"type": "board_replacement", "device": "D1",
                    "old_board": None, "new_board": "BRD-1"})
        mod.ingest({"type": "board_replacement", "device": "D1",
                    "old_board": "BRD-1", "new_board": "BRD-2"})
        mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        pkg = mod.export("LIC-A")

        repl = [r for r in pkg["records"] if r["kind"] == "board_replacement"]
        self.assertEqual(len(repl), 2)
        first_install = repl[0]["boards"][0]  # BRD-1 首次装板
        old_code = repl[1]["boards"][0]       # 被拆下的 BRD-1
        new_code = repl[1]["boards"][1]       # 新装的 BRD-2
        self.assertTrue(old_code.startswith("BD-"))
        self.assertTrue(new_code.startswith("BD-"))
        self.assertEqual(first_install, old_code)  # 同一板件代号稳定
        self.assertNotEqual(old_code, new_code)    # 换板前后独立
        # 板件代号与设备代号无推导关系（前缀、取值均不同）
        self.assertNotEqual(old_code, repl[0]["device"])
        self.assertNotEqual(new_code, repl[1]["device"])
        # 序列化包中不出现内部板件号
        blob = json.dumps(pkg, ensure_ascii=False)
        self.assertNotIn("BRD-1", blob)
        self.assertNotIn("BRD-2", blob)


class TestLicenseScopedBatchCodes(unittest.TestCase):
    """批次代号按外发许可范围分配。"""

    def test_same_batch_different_codes_per_license(self):
        mod = make_module()
        mod.ingest_all(base_events())
        mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        mod.open_license("LIC-B", "售后乙", ["BATCH-1"])
        pkg_a = mod.export("LIC-A")
        pkg_b = mod.export("LIC-B")

        batch_a = {r["batch"] for r in pkg_a["records"] if r["batch"]}
        batch_b = {r["batch"] for r in pkg_b["records"] if r["batch"]}
        self.assertEqual(len(batch_a), 1)
        self.assertEqual(len(batch_b), 1)
        self.assertTrue(batch_a.isdisjoint(batch_b))  # 同一批次，代号不同

        dev_a = {r["device"] for r in pkg_a["records"] if r["device"]}
        dev_b = {r["device"] for r in pkg_b["records"] if r["device"]}
        self.assertTrue(dev_a.isdisjoint(dev_b))  # 同一设备，代号不同


class TestLateRegistration(unittest.TestCase):
    """批次中允许延后登记的板件。"""

    def test_late_board_joins_exported_batch(self):
        mod = make_module()
        mod.ingest_all(base_events())
        mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        pkg1 = mod.export("LIC-A")
        batch_code = {r["batch"] for r in pkg1["records"] if r["batch"]}.pop()

        # 批次已外发后，延后登记板件
        mod.ingest({"type": "board_registration", "board": "BRD-LATE",
                    "device": "D1", "batch": "BATCH-1"})
        pkg2 = mod.export("LIC-A")

        self.assertEqual(len(pkg2["records"]), 1)
        rec = pkg2["records"][0]
        self.assertEqual(rec["kind"], "board_registration")
        self.assertEqual(rec["batch"], batch_code)  # 沿用已通知批次代号
        self.assertEqual(len(rec["boards"]), 1)
        self.assertTrue(rec["boards"][0].startswith("BD-"))


class TestSplitShipmentStability(unittest.TestCase):
    """分批外发不能换掉已通知第三方的代号。"""

    def test_codes_stable_across_shipments(self):
        mod = make_module()
        mod.ingest_all(base_events())
        mod.ingest({"type": "board_replacement", "device": "D1",
                    "old_board": None, "new_board": "BRD-1"})
        mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        pkg1 = mod.export("LIC-A")
        dev_code_1 = {r["device"] for r in pkg1["records"]
                      if r["kind"] == "board_replacement"}.pop()
        board_code_1 = [r for r in pkg1["records"]
                        if r["kind"] == "board_replacement"][0]["boards"][0]

        # 第二批：同设备新事件
        mod.ingest({"type": "board_replacement", "device": "D1",
                    "old_board": "BRD-1", "new_board": "BRD-2"})
        pkg2 = mod.export("LIC-A")
        rec = [r for r in pkg2["records"]
               if r["kind"] == "board_replacement"][0]
        self.assertEqual(rec["device"], dev_code_1)      # 设备代号不变
        self.assertEqual(rec["boards"][0], board_code_1)  # 旧板代号不变
        self.assertNotEqual(rec["boards"][1], board_code_1)

    def test_empty_second_shipment(self):
        mod = make_module()
        mod.ingest_all(base_events())
        mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        mod.export("LIC-A")
        pkg2 = mod.export("LIC-A")
        self.assertEqual(pkg2["records"], [])
        self.assertEqual(pkg2["amendments"], [])


class TestCorrectionRebind(unittest.TestCase):
    """更正误绑：同步更新先前可见的板件关联与内部映射。"""

    def setUp(self):
        self.mod = make_module()
        self.mod.ingest_all(base_events())
        self.mod.ingest({"type": "board_registration", "board": "BRD-9",
                         "device": "D1", "batch": "BATCH-1"})
        self.mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        self.pkg1 = self.mod.export("LIC-A")
        reg = [r for r in self.pkg1["records"]
               if r["kind"] == "board_registration"][0]
        self.board_code = reg["boards"][0]
        self.d1_code = reg["device"]

    def test_rebind_updates_visible_and_internal(self):
        result = self.mod.correct_binding("FIX-1", "BRD-9", new_device="D2")
        self.assertEqual(result.status, CorrectionStatus.APPLIED)
        # 内部映射已更新
        self.assertEqual(self.mod.internal_board_device("BRD-9"), "D2")

        pkg2 = self.mod.export("LIC-A")
        self.assertEqual(len(pkg2["amendments"]), 1)
        amd = pkg2["amendments"][0]
        self.assertEqual(amd["type"], "rebind")
        self.assertEqual(amd["board"], self.board_code)   # 板件代号不更换
        self.assertEqual(amd["from_device"], self.d1_code)
        self.assertNotEqual(amd["to_device"], self.d1_code)

        # 先前可见关联已修正：第三方视图按新设备关联
        view = self.mod.third_party_view("LIC-A")
        self.assertIn(self.board_code, view["boards"])
        self.assertIn(amd["to_device"], view["devices"])
        self.assertIn(amd["records"][0],
                      view["devices"][amd["to_device"]])
        self.assertNotIn(amd["records"][0],
                         view["devices"].get(self.d1_code, []))

    def test_rebind_before_export_needs_no_amendment(self):
        mod = make_module()
        mod.ingest_all(base_events())
        mod.ingest({"type": "board_registration", "board": "BRD-9",
                    "device": "D1", "batch": "BATCH-1"})
        mod.correct_binding("FIX-0", "BRD-9", new_device="D2")
        mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        pkg = mod.export("LIC-A")
        self.assertEqual(pkg["amendments"], [])
        reg = [r for r in pkg["records"]
               if r["kind"] == "board_registration"][0]
        view = mod.third_party_view("LIC-A")
        self.assertIn(reg["record"], view["devices"][reg["device"]])

    def test_rebind_unknown_targets_rejected(self):
        with self.assertRaises(KeyError):
            self.mod.correct_binding("FIX-X", "BRD-NOPE", new_device="D2")
        with self.assertRaises(KeyError):
            self.mod.correct_binding("FIX-Y", "BRD-9", new_device="D-NOPE")
        with self.assertRaises(ValueError):
            self.mod.correct_binding("FIX-Z", "BRD-9")  # 缺少更正目标


class TestMergeAdjudication(unittest.TestCase):
    """更正若合并两个已外发代号则等待明确裁决。"""

    def setUp(self):
        self.mod = make_module()
        self.mod.ingest_all(base_events())
        # 同一物理板件被重复登记为 BRD-A / BRD-B，且均已外发
        self.mod.ingest({"type": "board_registration", "board": "BRD-A",
                         "device": "D1", "batch": "BATCH-1"})
        self.mod.ingest({"type": "board_registration", "board": "BRD-B",
                         "device": "D2", "batch": "BATCH-1"})
        self.mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        pkg = self.mod.export("LIC-A")
        # 按接入顺序：BRD-A 的登记记录在前，BRD-B 在后
        regs = [r["boards"][0] for r in pkg["records"]
                if r["kind"] == "board_registration"]
        self.code_a, self.code_b = regs[0], regs[1]

    def test_merge_of_two_exported_codes_is_pending(self):
        result = self.mod.correct_binding("FIX-M", "BRD-A", merge_with="BRD-B")
        self.assertEqual(result.status, CorrectionStatus.PENDING_ADJUDICATION)
        # 挂起期间：内部映射不变、无修订发出
        self.assertEqual(self.mod.internal_board_device("BRD-B"), "D2")
        pkg = self.mod.export("LIC-A")
        self.assertEqual(pkg["amendments"], [])
        # 同一更正单号不可重复提交
        with self.assertRaises(ValueError):
            self.mod.correct_binding("FIX-M", "BRD-A", merge_with="BRD-B")
        # 裁决后不可重复裁决
        self.mod.adjudicate("FIX-M", approve=True)
        with self.assertRaises(ValueError):
            self.mod.adjudicate("FIX-M", approve=False)

    def test_approved_merge_retires_one_code(self):
        self.mod.correct_binding("FIX-M", "BRD-A", merge_with="BRD-B")
        result = self.mod.adjudicate("FIX-M", approve=True)
        self.assertEqual(result.status, CorrectionStatus.APPLIED)
        self.assertEqual(self.mod.correction_status("FIX-M"),
                         CorrectionStatus.APPLIED)

        pkg = self.mod.export("LIC-A")
        self.assertEqual(len(pkg["amendments"]), 1)
        amd = pkg["amendments"][0]
        self.assertEqual(amd["type"], "merge")
        self.assertEqual(amd["surviving"], self.code_a)  # 保留主板件代号
        self.assertEqual(amd["retired"], self.code_b)
        # 视图中被合并记录改挂存续代号
        view = self.mod.third_party_view("LIC-A")
        self.assertIn(self.code_a, view["boards"])
        self.assertNotIn(self.code_b, view["boards"])
        self.assertEqual(len(view["boards"][self.code_a]), 2)

    def test_rejected_merge_keeps_everything(self):
        self.mod.correct_binding("FIX-M", "BRD-A", merge_with="BRD-B")
        result = self.mod.adjudicate("FIX-M", approve=False)
        self.assertEqual(result.status, CorrectionStatus.REJECTED)
        self.assertEqual(self.mod.internal_board_device("BRD-B"), "D2")
        pkg = self.mod.export("LIC-A")
        self.assertEqual(pkg["amendments"], [])
        view = self.mod.third_party_view("LIC-A")
        self.assertIn(self.code_a, view["boards"])
        self.assertIn(self.code_b, view["boards"])

    def test_merge_before_export_applies_immediately(self):
        mod = make_module()
        mod.ingest_all(base_events())
        mod.ingest({"type": "board_registration", "board": "BRD-A",
                    "device": "D1", "batch": "BATCH-1"})
        mod.ingest({"type": "board_registration", "board": "BRD-B",
                    "device": "D1", "batch": "BATCH-1"})
        # 尚未外发任何代号 -> 不涉及已外发代号合并，立即生效
        result = mod.correct_binding("FIX-E", "BRD-A", merge_with="BRD-B")
        self.assertEqual(result.status, CorrectionStatus.APPLIED)
        mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        pkg = mod.export("LIC-A")
        board_codes = [c for r in pkg["records"] for c in r["boards"]]
        self.assertEqual(len(set(board_codes)), 1)  # 只外发一个板件代号

    def test_merge_with_only_one_notified_keeps_notified_code(self):
        mod = make_module()
        mod.ingest_all(base_events())
        mod.ingest({"type": "board_registration", "board": "BRD-A",
                    "device": "D1", "batch": "BATCH-1"})
        mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        pkg1 = mod.export("LIC-A")
        notified = [r for r in pkg1["records"]
                    if r["kind"] == "board_registration"][0]["boards"][0]
        # BRD-B 从未外发 -> 合并立即生效，且保留已通知代号
        mod.ingest({"type": "board_registration", "board": "BRD-B",
                    "device": "D1", "batch": "BATCH-1"})
        result = mod.correct_binding("FIX-H", "BRD-A", merge_with="BRD-B")
        self.assertEqual(result.status, CorrectionStatus.APPLIED)
        pkg2 = mod.export("LIC-A")
        codes = [c for r in pkg2["records"] for c in r["boards"]]
        self.assertIn(notified, codes)  # 已通知代号未被换掉


class TestCrossLicenseeViews(unittest.TestCase):
    """同设备跨两家售后：各自能关联哪些记录。"""

    def test_each_licensee_correlates_within_own_scope_only(self):
        mod = make_module()
        mod.ingest_all(base_events())
        mod.ingest({"type": "board_replacement", "device": "D1",
                    "old_board": None, "new_board": "BRD-1"})
        mod.ingest({"type": "board_replacement", "device": "D1",
                    "old_board": "BRD-1", "new_board": "BRD-2"})
        mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        mod.open_license("LIC-B", "售后乙", ["BATCH-1"])
        mod.export("LIC-A")
        mod.export("LIC-B")

        view_a = mod.third_party_view("LIC-A")
        view_b = mod.third_party_view("LIC-B")

        # 售后甲：可关联 D1 的全部记录（铭牌 + 两次换板），
        # 并通过批次代号关联到同批次的 D2
        self.assertEqual(view_a["licensee"], "售后甲")
        dev_groups_a = view_a["devices"]
        biggest = max(dev_groups_a.values(), key=len)
        self.assertEqual(len(biggest), 3)  # D1 的三条记录
        self.assertEqual(len(view_a["batches"]), 1)
        self.assertEqual(
            len(next(iter(view_a["batches"].values()))), 2)  # D1、D2 同批

        # 售后乙：同样的关联结构，但代号体系完全独立
        self.assertEqual(view_b["licensee"], "售后乙")
        biggest_b = max(view_b["devices"].values(), key=len)
        self.assertEqual(len(biggest_b), 3)

        # 两家视图之间没有任何共同代号，无法交叉关联
        codes_a = (set(view_a["devices"]) | set(view_a["boards"])
                   | set(view_a["batches"]))
        codes_b = (set(view_b["devices"]) | set(view_b["boards"])
                   | set(view_b["batches"]))
        self.assertTrue(codes_a.isdisjoint(codes_b))

    def test_licensee_sees_only_licensed_batches(self):
        mod = make_module()
        mod.ingest_all(base_events())
        mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        mod.open_license("LIC-C", "售后丙", ["BATCH-2"])
        mod.export("LIC-A")
        mod.export("LIC-C")
        view_a = mod.third_party_view("LIC-A")
        view_c = mod.third_party_view("LIC-C")
        # 甲只见 BATCH-1 的两台设备；丙只见 BATCH-2 的一台
        self.assertEqual(len(next(iter(view_a["batches"].values()))), 2)
        self.assertEqual(len(next(iter(view_c["batches"].values()))), 1)


class TestInterleavingAndBoundaries(unittest.TestCase):
    """交错与边界情形。"""

    def test_replacement_before_nameplate(self):
        """更换记录先于铭牌到达：铭牌补齐后批次关联正确解析。"""
        mod = make_module()
        mod.ingest({"type": "board_replacement", "device": "D1",
                    "old_board": None, "new_board": "BRD-1"})
        mod.ingest({"type": "nameplate", "device": "D1", "serial": "SN-1",
                    "model": "M-X", "batch": "BATCH-1"})
        mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        pkg = mod.export("LIC-A")
        kinds = [r["kind"] for r in pkg["records"]]
        self.assertIn("board_replacement", kinds)
        repl = [r for r in pkg["records"]
                if r["kind"] == "board_replacement"][0]
        self.assertIsNotNone(repl["batch"])  # 批次被动态解析

    def test_license_opened_midstream_exports_backlog(self):
        """许可范围在事件流中途开设：补齐范围内全部历史记录。"""
        mod = make_module()
        mod.ingest_all(base_events())
        mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
        pkg1 = mod.export("LIC-A")
        mod.open_license("LIC-B", "售后乙", ["BATCH-1"])
        pkg_b = mod.export("LIC-B")
        self.assertEqual(len(pkg_b["records"]), len(pkg1["records"]))

    def test_unknown_license_and_event_errors(self):
        mod = make_module()
        with self.assertRaises(KeyError):
            mod.export("NOPE")
        with self.assertRaises(ValueError):
            mod.ingest({"type": "mystery"})
        with self.assertRaises(ValueError):
            mod.ingest({"device": "D1"})  # 缺 type
        with self.assertRaises(ValueError):
            mod.ingest({"type": "nameplate", "device": "D1"})  # 缺字段
        with self.assertRaises(ValueError):
            mod.open_license("L", "x", ["B"])
            mod.open_license("L", "y", ["B"])  # 重复许可范围

    def test_deterministic_with_seed(self):
        def run():
            mod = make_module(seed=42)
            mod.ingest_all(base_events())
            mod.open_license("LIC-A", "售后甲", ["BATCH-1"])
            return mod.export("LIC-A")

        self.assertEqual(run(), run())

    def test_parse_event_roundtrip(self):
        ev = parse_event({"type": "board_replacement", "device": "D1",
                          "old_board": "B1", "new_board": "B2"})
        self.assertEqual(ev.type, "board_replacement")
        self.assertEqual(ev.new_board, "B2")


if __name__ == "__main__":
    unittest.main()
