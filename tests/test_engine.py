"""Behavioural tests for the acceptance engine.

Every expectation is written against an explicit integer-grid construction so
the arithmetic can be checked by hand.
"""

import unittest

from redact_accept import (
    PREVIEW,
    PRINT,
    TEXT,
    build_chain,
    evaluate,
    evaluate_page,
    load_dataset,
    visible_region,
)


def scene_from(pages, layers=None, fields=None, covers=None, name="t"):
    data = {
        "schema": "redact-acceptance/1",
        "name": name,
        "layers": layers or [{"id": "root", "parent": None}],
        "fields": fields or [],
        "covers": covers or [],
        "pages": pages,
    }
    return load_dataset(data)


def page(**overrides):
    base = {
        "id": "p",
        "clip": [0, 0, 20, 20],
        "placements": {"root": [1, 0, 0, 1, 0, 0]},
        "approved": [],
        "proposed": [],
    }
    base.update(overrides)
    return base


class ProjectionTests(unittest.TestCase):
    """The three projections are independent views of the same page geometry."""

    def make(self):
        layers = [
            {"id": "root", "parent": None},
            {"id": "turn", "parent": "root", "transform": [0, 1, -1, 0, 0, 0]},
        ]
        fields = [
            {"id": "acct", "label": "a", "value": "1234", "layer": "turn", "rect": [0, 0, 4, 2]},
        ]
        covers = [
            {"id": "c", "layer": "root", "rect": [8, 0, 2, 4], "opaque": True, "visible_on": "all"},
        ]
        p = page(
            clip=[0, 0, 20, 20],
            bleed=[-2, -2, 24, 24],
            placements={"root": [1, 0, 0, 1, 0, 0], "turn": [1, 0, 0, 1, 10, 0]},
            projections={
                "preview": [1, 0, 0, 1, 0, 0],
                "print": [1, 0, 0, 1, 5, 5],
                "text": [1, 0, 0, 1, 0, 0],
            },
            approved=["acct"],
            proposed=["c"],
        )
        return scene_from([p], layers=layers, fields=fields, covers=covers)

    def test_preview_uses_clip(self):
        scene = self.make()
        report = evaluate(scene)
        pv = report.page("p", PREVIEW)
        self.assertEqual(pv.boundary, "clip")
        self.assertEqual(pv.boundary_rect.as_list(), [0, 0, 20, 20])

    def test_print_uses_bleed(self):
        scene = self.make()
        pr = evaluate(scene).page("p", PRINT)
        self.assertEqual(pr.boundary, "bleed")
        # bleed [-2,-2,24,24] shifted by the print projection (5,5)
        self.assertEqual(pr.boundary_rect.as_list(), [3, 3, 24, 24])

    def test_print_falls_back_to_clip_without_bleed(self):
        scene = self.make()
        # Remove the bleed and rebuild
        data = scene.pages[0]
        new_page = page(
            clip=[0, 0, 20, 20],
            placements={"root": [1, 0, 0, 1, 0, 0], "turn": [1, 0, 0, 1, 10, 0]},
            projections={"print": [1, 0, 0, 1, 5, 5]},
            approved=["acct"],
            proposed=["c"],
        )
        scene2 = scene_from(
            [new_page],
            layers=[
                {"id": "root", "parent": None},
                {"id": "turn", "parent": "root", "transform": [0, 1, -1, 0, 0, 0]},
            ],
            fields=[
                {"id": "acct", "label": "a", "value": "1234", "layer": "turn", "rect": [0, 0, 4, 2]}
            ],
            covers=[
                {"id": "c", "layer": "root", "rect": [8, 0, 2, 4], "opaque": True}
            ],
        )
        pr = evaluate(scene2).page("p", PRINT)
        self.assertEqual(pr.boundary, "clip")

    def test_rotation_is_applied_before_projection(self):
        scene = self.make()
        report = evaluate(scene)
        pv = report.page("p", PREVIEW)
        field = pv.fields[0]
        # turn = translate(10,0) @ rotate90 ; (0,0,4,2) -> (8,0,2,4)
        self.assertEqual(field.rect.as_list(), [8, 0, 2, 4])
        pr = report.page("p", PRINT)
        # additionally shifted by the print projection (5,5)
        self.assertEqual(pr.fields[0].rect.as_list(), [13, 5, 2, 4])

    def test_projection_changes_chain(self):
        scene = self.make()
        report = evaluate(scene)
        pv = report.page("p", PREVIEW)
        pr = report.page("p", PRINT)
        self.assertNotEqual(pv.fields[0].chain.matrix, pr.fields[0].chain.matrix)
        stages_pv = [s.stage for s in pv.fields[0].chain.steps]
        stages_pr = [s.stage for s in pr.fields[0].chain.steps]
        self.assertEqual(stages_pv[-1], PREVIEW)
        self.assertEqual(stages_pr[-1], PRINT)

    def test_cover_hides_only_within_its_projection_visibility(self):
        # A cover that only applies to preview must not hide in print.
        layers = [{"id": "root", "parent": None}]
        fields = [
            {"id": "acct", "label": "a", "value": "1234", "layer": "root", "rect": [0, 0, 4, 2]},
        ]
        covers = [
            {"id": "c", "layer": "root", "rect": [0, 0, 4, 2], "opaque": True, "visible_on": ["preview"]},
        ]
        p = page(approved=["acct"], proposed=["c"], bleed=[0, 0, 20, 20])
        scene = scene_from([p], layers=layers, fields=fields, covers=covers)
        report = evaluate(scene)
        self.assertEqual(report.page("p", PREVIEW).fields[0].status, "covered")
        self.assertEqual(report.page("p", PRINT).fields[0].status, "visible")
        self.assertEqual(report.page("p", TEXT).fields[0].status, "visible")


class PartialCoverTests(unittest.TestCase):
    def test_partial_cover_returns_remaining_rects(self):
        fields = [
            {"id": "acct", "label": "a", "value": "1234", "layer": "root", "rect": [0, 0, 10, 2]},
        ]
        covers = [
            {"id": "c", "layer": "root", "rect": [4, 0, 2, 2], "opaque": True},
        ]
        p = page(approved=["acct"], proposed=["c"])
        scene = scene_from([p], fields=fields, covers=covers)
        f = evaluate(scene).page("p", PREVIEW).fields[0]
        self.assertTrue(f.visible)
        self.assertFalse(f.fully_covered)
        self.assertEqual([r.as_list() for r in f.visible_parts], [[0, 0, 4, 2], [6, 0, 4, 2]])

    def test_cover_outside_clip_is_not_effective(self):
        fields = [
            {"id": "acct", "label": "a", "value": "1", "layer": "root", "rect": [0, 0, 4, 2]},
        ]
        covers = [
            {"id": "c", "layer": "root", "rect": [100, 100, 4, 2], "opaque": True},
        ]
        p = page(approved=["acct"], proposed=["c"])
        scene = scene_from([p], fields=fields, covers=covers)
        r = evaluate(scene).page("p", PREVIEW)
        self.assertEqual(r.fields[0].status, "visible")
        self.assertFalse(r.covers[0].effective)

    def test_field_outside_clip_is_not_covered(self):
        fields = [
            {"id": "acct", "label": "a", "value": "1", "layer": "root", "rect": [50, 50, 4, 2]},
        ]
        p = page(approved=["acct"])
        scene = scene_from([p], fields=fields)
        f = evaluate(scene).page("p", PREVIEW).fields[0]
        self.assertEqual(f.status, "outside")
        self.assertFalse(f.fully_covered)


class TextSourceTests(unittest.TestCase):
    """Text extracted into reading order is judged against its real source."""

    def _scene(self, text_items, fields=None):
        fields = fields or [
            {"id": "acct", "label": "a", "value": "1234", "layer": "root", "rect": [0, 0, 4, 2]},
        ]
        p = page(approved=["acct"], text_items=text_items)
        return scene_from([p], fields=fields)

    def test_matching_text(self):
        scene = self._scene(
            [{"id": "t", "layer": "root", "rect": [0, 0, 4, 2], "text": "1234", "source": "acct"}]
        )
        t = evaluate(scene).page("p", TEXT).text[0]
        self.assertTrue(t.source_matches)
        self.assertTrue(t.readable)

    def test_mismatched_text_is_flagged(self):
        scene = self._scene(
            [{"id": "t", "layer": "root", "rect": [0, 0, 4, 2], "text": "9999", "source": "acct"}]
        )
        t = evaluate(scene).page("p", TEXT).text[0]
        self.assertFalse(t.source_matches)
        self.assertIn("differs", t.source_note)

    def test_text_on_wrong_layer_is_flagged(self):
        fields = [
            {"id": "acct", "label": "a", "value": "1234", "layer": "inner", "rect": [0, 0, 4, 2]},
        ]
        layers = [{"id": "root", "parent": None}, {"id": "inner", "parent": "root"}]
        p = page(approved=["acct"], text_items=[
            {"id": "t", "layer": "root", "rect": [0, 0, 4, 2], "text": "1234", "source": "acct"}
        ])
        scene = scene_from([p], layers=layers, fields=fields)
        t = evaluate(scene).page("p", TEXT).text[0]
        self.assertFalse(t.source_matches)
        self.assertIn("lives on", t.source_note)

    def test_text_without_source_is_not_asserted(self):
        scene = self._scene(
            [{"id": "t", "layer": "root", "rect": [0, 0, 4, 2], "text": "hello"}]
        )
        t = evaluate(scene).page("p", TEXT).text[0]
        self.assertIsNone(t.source_matches)
        self.assertIn("no source", t.source_note)

    def test_text_readability_independent_of_field_cover(self):
        # Field covered, but the text item sits somewhere the cover misses.
        fields = [
            {"id": "acct", "label": "a", "value": "1234", "layer": "root", "rect": [0, 0, 2, 2]},
        ]
        covers = [
            {"id": "c", "layer": "root", "rect": [0, 0, 2, 2], "opaque": True},
        ]
        p = page(
            approved=["acct"],
            proposed=["c"],
            text_items=[
                {"id": "t", "layer": "root", "rect": [0, 0, 2, 2], "text": "1234", "source": "acct"}
            ],
        )
        scene = scene_from([p], fields=fields, covers=covers)
        r = evaluate(scene).page("p", PREVIEW)
        self.assertEqual(r.fields[0].status, "covered")
        self.assertFalse(r.text[0].readable)
        self.assertTrue(r.text[0].source_matches)  # value still checked

    def test_readable_text_from_covered_field_is_reported_as_leak(self):
        # The field is fully covered, but the extracted text item's bounding box
        # is wider than the field, so part of the same text is still readable.
        fields = [
            {"id": "acct", "label": "a", "value": "1234", "layer": "root", "rect": [0, 0, 4, 2]},
        ]
        covers = [
            {"id": "c", "layer": "root", "rect": [0, 0, 4, 2], "opaque": True},
        ]
        p = page(
            approved=["acct"],
            proposed=["c"],
            text_items=[
                {"id": "t", "layer": "root", "rect": [0, 0, 6, 2], "text": "1234", "source": "acct"}
            ],
        )
        scene = scene_from([p], fields=fields, covers=covers)
        r = evaluate(scene).page("p", PREVIEW)
        self.assertEqual(r.fields[0].status, "covered")
        self.assertTrue(r.text[0].readable)
        self.assertTrue(r.text[0].source_matches)
        self.assertEqual([p.as_list() for p in r.text[0].visible_parts], [[4, 0, 2, 2]])
        self.assertEqual(len(r.leaks), 1)
        self.assertEqual(r.leaks[0]["field"], "acct")
        self.assertEqual(r.leaks[0]["text_item"], "t")

    def test_readable_mismatched_text_is_not_a_leak(self):
        fields = [
            {"id": "acct", "label": "a", "value": "1234", "layer": "root", "rect": [0, 0, 4, 2]},
        ]
        covers = [
            {"id": "c", "layer": "root", "rect": [0, 0, 4, 2], "opaque": True},
        ]
        p = page(
            approved=["acct"],
            proposed=["c"],
            text_items=[
                {"id": "t", "layer": "root", "rect": [0, 0, 6, 2], "text": "9999", "source": "acct"}
            ],
        )
        scene = scene_from([p], fields=fields, covers=covers)
        r = evaluate(scene).page("p", PREVIEW)
        self.assertTrue(r.text[0].readable)
        self.assertFalse(r.text[0].source_matches)
        self.assertEqual(r.leaks, ())


class NoticeTests(unittest.TestCase):
    def _scene(self, notice_rect, field_rect=(0, 0, 4, 2), cover_rect=None, header=(0, 0, 20, 2)):
        fields = [
            {"id": "acct", "label": "a", "value": "1234", "layer": "root", "rect": list(field_rect)},
        ]
        covers = []
        proposed = []
        if cover_rect is not None:
            covers = [{"id": "c", "layer": "root", "rect": list(cover_rect), "opaque": True}]
            proposed = ["c"]
        p = page(
            approved=["acct"],
            proposed=proposed,
            header=list(header),
            notices=[
                {"id": "n", "layer": "root", "rect": list(notice_rect), "text": "acct hidden", "field": "acct"}
            ],
        )
        return scene_from([p], fields=fields, covers=covers)

    def test_header_notice_about_genuinely_hidden_field_is_accurate(self):
        scene = self._scene((0, 0, 20, 2), cover_rect=(0, 0, 4, 2))
        n = evaluate(scene).page("p", PREVIEW).notices[0]
        self.assertTrue(n.in_header)
        self.assertTrue(n.accurate)
        self.assertFalse(n.false_alarm)
        self.assertEqual(n.verdict, "accurate")

    def test_header_notice_about_visible_field_is_false_alarm(self):
        scene = self._scene((0, 0, 20, 2), cover_rect=(10, 10, 2, 2))
        n = evaluate(scene).page("p", PREVIEW).notices[0]
        self.assertTrue(n.in_header)
        self.assertFalse(n.accurate)
        self.assertTrue(n.false_alarm)
        self.assertEqual(n.verdict, "false-alarm")

    def test_notice_outside_header_is_not_a_header_notice(self):
        scene = self._scene((0, 10, 20, 2), cover_rect=(0, 0, 4, 2))
        n = evaluate(scene).page("p", PREVIEW).notices[0]
        self.assertFalse(n.in_header)
        self.assertEqual(n.verdict, "not-in-header")

    def test_false_alarm_detected_via_side_position(self):
        # Field is covered in preview but visible in print due to a print-only clip.
        fields = [
            {"id": "acct", "label": "a", "value": "1", "layer": "root", "rect": [0, 0, 4, 2]},
        ]
        covers = [{"id": "c", "layer": "root", "rect": [0, 0, 4, 2], "opaque": True}]
        p = page(
            id="p",
            clip=[0, 0, 4, 20],
            bleed=[10, 0, 10, 20],
            header=[0, 0, 4, 2],
            approved=["acct"],
            proposed=["c"],
            notices=[
                {"id": "n", "layer": "root", "rect": [0, 0, 4, 2], "text": "hidden", "field": "acct"}
            ],
        )
        scene = scene_from([p], fields=fields, covers=covers)
        report = evaluate(scene)
        self.assertTrue(report.page("p", PREVIEW).notices[0].accurate)
        # In print the field falls outside the bleed, so the header claim is
        # evaluated against a field that is not visible at all there.
        self.assertEqual(report.page("p", PRINT).notices[0].field_status, "outside")


class SharedLayerTests(unittest.TestCase):
    def test_same_placement_different_crop_is_reported(self):
        fields = [
            {"id": "acct", "label": "a", "value": "1", "layer": "root", "rect": [0, 0, 4, 2]},
        ]
        p1 = page(id="p1", clip=[0, 0, 20, 20], approved=["acct"])
        p2 = page(id="p2", clip=[5, 0, 20, 20], approved=["acct"])
        scene = scene_from([p1, p2], fields=fields)
        report = evaluate(scene)
        self.assertEqual(len(report.setups), 1)
        finding = report.setups[0]
        self.assertEqual(finding.layer, "root")
        self.assertEqual(finding.differences, ("crop",))
        self.assertEqual({v.page_id for v in finding.variants}, {"p1", "p2"})

    def test_different_placement_is_reported_as_placement(self):
        fields = [
            {"id": "acct", "label": "a", "value": "1", "layer": "root", "rect": [0, 0, 4, 2]},
        ]
        p1 = page(id="p1", placements={"root": [1, 0, 0, 1, 0, 0]}, approved=["acct"])
        p2 = page(id="p2", placements={"root": [1, 0, 0, 1, 3, 0]}, approved=["acct"])
        scene = scene_from([p1, p2], fields=fields)
        report = evaluate(scene)
        self.assertEqual(report.setups[0].differences, ("placement",))

    def test_placement_and_crop_both_reported(self):
        fields = [
            {"id": "acct", "label": "a", "value": "1", "layer": "root", "rect": [0, 0, 4, 2]},
        ]
        p1 = page(id="p1", clip=[0, 0, 20, 20], placements={"root": [1, 0, 0, 1, 0, 0]}, approved=["acct"])
        p2 = page(id="p2", clip=[0, 0, 10, 10], placements={"root": [1, 0, 0, 1, 0, 5]}, approved=["acct"])
        scene = scene_from([p1, p2], fields=fields)
        report = evaluate(scene)
        self.assertEqual(set(report.setups[0].differences), {"placement", "crop"})

    def test_identical_pages_produce_no_setup(self):
        fields = [
            {"id": "acct", "label": "a", "value": "1", "layer": "root", "rect": [0, 0, 4, 2]},
        ]
        p1 = page(id="p1", approved=["acct"])
        p2 = page(id="p2", approved=["acct"])
        scene = scene_from([p1, p2], fields=fields)
        self.assertEqual(evaluate(scene).setups, ())

    def test_shared_layers_listed_on_each_page_report(self):
        fields = [
            {"id": "acct", "label": "a", "value": "1", "layer": "root", "rect": [0, 0, 4, 2]},
        ]
        p1 = page(id="p1", clip=[0, 0, 20, 20], approved=["acct"])
        p2 = page(id="p2", clip=[5, 0, 20, 20], approved=["acct"])
        scene = scene_from([p1, p2], fields=fields)
        report = evaluate(scene)
        for p in report.pages:
            self.assertIn("root", p.shared_layers)


class ReportShapeTests(unittest.TestCase):
    def test_every_page_has_exactly_three_projection_reports(self):
        p1 = page(id="p1")
        p2 = page(id="p2")
        report = evaluate(scene_from([p1, p2]))
        self.assertEqual(len(report.pages), 6)
        keys = {(r.page_id, r.projection) for r in report.pages}
        self.assertEqual(len(keys), 6)

    def test_report_is_json_serialisable(self):
        import json

        fields = [
            {"id": "acct", "label": "a", "value": "1", "layer": "root", "rect": [0, 0, 4, 2]},
        ]
        covers = [{"id": "c", "layer": "root", "rect": [0, 0, 2, 2], "opaque": True}]
        p = page(
            approved=["acct"],
            proposed=["c"],
            text_items=[{"id": "t", "layer": "root", "rect": [0, 0, 4, 2], "text": "1", "source": "acct"}],
            notices=[{"id": "n", "layer": "root", "rect": [0, 0, 20, 2], "text": "x", "field": "acct"}],
        )
        scene = scene_from([p], fields=fields, covers=covers)
        json.dumps(evaluate(scene).to_dict())  # must not raise

    def test_unknown_projection_raises(self):
        scene = scene_from([page()])
        with self.assertRaises(ValueError):
            evaluate_page(scene, scene.pages[0], "hologram")

    def test_chain_ends_with_projection_step(self):
        scene = scene_from([page()])
        chain = build_chain(scene, scene.pages[0], "root", PRINT, where="test")
        self.assertEqual(chain.steps[-1].stage, PRINT)
        self.assertEqual(chain.steps[-1].kind, "projection")


class VisibleRegionTests(unittest.TestCase):
    def test_preview_region_is_view_transformed_clip(self):
        p = page(clip=[0, 0, 20, 20], view=[1, 0, 0, 1, 4, 4])
        scene = scene_from([p])
        region = visible_region(scene, scene.pages[0], PREVIEW)
        self.assertEqual(region.rect.as_list(), [4, 4, 20, 20])


if __name__ == "__main__":
    unittest.main()
