"""Boundary and interleaving cases.

These are the cases most likely to be wrong: edges that only touch, covers that
stack, layers that are placed on one page but not another, and projections that
move geometry between pages so the same source rectangle lands in a different
place in each report.
"""

import unittest

from redact_accept import PREVIEW, PRINT, TEXT, evaluate, load_dataset


def scene_from(pages, layers=None, fields=None, covers=None):
    return load_dataset(
        {
            "schema": "redact-acceptance/1",
            "name": "edge",
            "layers": layers or [{"id": "root", "parent": None}],
            "fields": fields or [],
            "covers": covers or [],
            "pages": pages,
        }
    )


class TouchingGeometryTests(unittest.TestCase):
    def test_cover_that_only_touches_field_hides_nothing(self):
        fields = [{"id": "f", "label": "l", "value": "v", "layer": "root", "rect": [0, 0, 4, 2]}]
        covers = [{"id": "c", "layer": "root", "rect": [4, 0, 2, 2], "opaque": True}]
        p = {
            "id": "p",
            "clip": [0, 0, 20, 20],
            "placements": {"root": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
            "proposed": ["c"],
        }
        r = evaluate(scene_from([p], fields=fields, covers=covers)).page("p", PREVIEW)
        self.assertEqual(r.fields[0].status, "visible")
        self.assertEqual(r.fields[0].covered_by, ())

    def test_field_touching_clip_edge_is_visible(self):
        fields = [{"id": "f", "label": "l", "value": "v", "layer": "root", "rect": [18, 0, 4, 2]}]
        p = {
            "id": "p",
            "clip": [0, 0, 20, 20],
            "placements": {"root": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
        }
        r = evaluate(scene_from([p], fields=fields)).page("p", PREVIEW)
        # The part inside the clip survives, exactly 2 wide.
        self.assertEqual([x.as_list() for x in r.fields[0].visible_parts], [[18, 0, 2, 2]])

    def test_field_exactly_at_clip_corner(self):
        fields = [{"id": "f", "label": "l", "value": "v", "layer": "root", "rect": [20, 20, 4, 2]}]
        p = {
            "id": "p",
            "clip": [0, 0, 20, 20],
            "placements": {"root": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
        }
        r = evaluate(scene_from([p], fields=fields)).page("p", PREVIEW)
        self.assertEqual(r.fields[0].status, "outside")


class StackedCoverTests(unittest.TestCase):
    def test_two_covers_together_fully_cover_a_field(self):
        fields = [{"id": "f", "label": "l", "value": "v", "layer": "root", "rect": [0, 0, 4, 2]}]
        covers = [
            {"id": "c1", "layer": "root", "rect": [0, 0, 2, 2], "opaque": True},
            {"id": "c2", "layer": "root", "rect": [2, 0, 2, 2], "opaque": True},
        ]
        p = {
            "id": "p",
            "clip": [0, 0, 20, 20],
            "placements": {"root": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
            "proposed": ["c1", "c2"],
        }
        r = evaluate(scene_from([p], fields=fields, covers=covers)).page("p", PREVIEW)
        self.assertEqual(r.fields[0].status, "covered")
        self.assertEqual(set(r.fields[0].covered_by), {"c1", "c2"})

    def test_overlapping_covers_do_not_double_subtract(self):
        fields = [{"id": "f", "label": "l", "value": "v", "layer": "root", "rect": [0, 0, 8, 2]}]
        covers = [
            {"id": "c1", "layer": "root", "rect": [0, 0, 4, 2], "opaque": True},
            {"id": "c2", "layer": "root", "rect": [2, 0, 4, 2], "opaque": True},
        ]
        p = {
            "id": "p",
            "clip": [0, 0, 20, 20],
            "placements": {"root": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
            "proposed": ["c1", "c2"],
        }
        r = evaluate(scene_from([p], fields=fields, covers=covers)).page("p", PREVIEW)
        # The union covers [0, 6), so only the sliver [6, 8) survives; the
        # overlap [2, 4) must not be subtracted twice or fragment the result.
        self.assertEqual([x.as_list() for x in r.fields[0].visible_parts], [[6, 0, 2, 2]])


class ProjectionInterleavingTests(unittest.TestCase):
    def test_same_field_differs_between_projections_on_one_page(self):
        fields = [{"id": "f", "label": "l", "value": "v", "layer": "root", "rect": [0, 0, 4, 2]}]
        p = {
            "id": "p",
            "clip": [0, 0, 4, 2],       # preview: exact fit
            "bleed": [0, 0, 10, 10],    # print: extra room
            "placements": {"root": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
        }
        report = evaluate(scene_from([p], fields=fields))
        self.assertEqual(report.page("p", PREVIEW).fields[0].status, "visible")
        self.assertEqual(report.page("p", PRINT).fields[0].status, "visible")
        # the print boundary is larger than the preview boundary
        self.assertGreater(
            report.page("p", PRINT).boundary_rect.area,
            report.page("p", PREVIEW).boundary_rect.area,
        )

    def test_bleed_exposes_field_the_clip_had_hidden(self):
        # The field spans [0,10); the cover only [0,6).  In preview the clip
        # ends at x=5, so the reader sees nothing of the field.  In print the
        # bleed reaches x=10 and the uncovered tail [6,10) becomes readable.
        # This is the crux: a cover's effect is scoped to what the projection
        # can actually see, not to the source geometry.
        fields = [{"id": "f", "label": "l", "value": "v", "layer": "root", "rect": [0, 0, 10, 2]}]
        covers = [{"id": "c", "layer": "root", "rect": [0, 0, 6, 2], "opaque": True}]
        p = {
            "id": "p",
            "clip": [0, 0, 5, 10],
            "bleed": [0, 0, 10, 10],
            "placements": {"root": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
            "proposed": ["c"],
        }
        report = evaluate(scene_from([p], fields=fields, covers=covers))
        preview = report.page("p", PREVIEW).fields[0]
        printable = report.page("p", PRINT).fields[0]
        self.assertEqual(preview.status, "covered")
        self.assertEqual(preview.visible_parts, ())
        self.assertEqual(printable.status, "visible")
        self.assertEqual([x.as_list() for x in printable.visible_parts], [[6, 0, 4, 2]])

    def test_projection_boundary_changes_effective_cover(self):
        # A cover sits on the bleed margin.  In preview the clip cuts it off and
        # the field stays readable; in print the bleed exposes it and it hides
        # the whole field.
        fields = [{"id": "f", "label": "l", "value": "v", "layer": "root", "rect": [0, 0, 4, 2]}]
        covers = [{"id": "c", "layer": "root", "rect": [0, 0, 4, 2], "opaque": True}]
        p = {
            "id": "p",
            "clip": [0, 4, 10, 10],      # clip misses the field/cover at y=0..2
            "bleed": [-2, -2, 20, 20],   # bleed includes them
            "placements": {"root": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
            "proposed": ["c"],
        }
        report = evaluate(scene_from([p], fields=fields, covers=covers))
        # Preview: both field and cover lie outside the clip, nothing visible.
        self.assertEqual(report.page("p", PREVIEW).fields[0].status, "outside")
        # Print: the bleed includes both; the cover now hides the field there.
        self.assertEqual(report.page("p", PRINT).fields[0].status, "covered")

    def test_rotation_on_nested_layer_composes_correctly(self):
        # base turn-90, child offset by (2,3): the child's own rotation is
        # applied before the parent's.
        layers = [
            {"id": "base", "parent": None},
            {"id": "turn", "parent": "base", "transform": [0, 1, -1, 0, 0, 0]},
            {"id": "child", "parent": "turn", "transform": [1, 0, 0, 1, 2, 3]},
        ]
        fields = [{"id": "f", "label": "l", "value": "v", "layer": "child", "rect": [0, 0, 1, 1]}]
        p = {
            "id": "p",
            "clip": [0, 0, 50, 50],
            "placements": {"base": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
        }
        r = evaluate(scene_from([p], layers=layers, fields=fields)).page("p", PREVIEW)
        # child at (0,0,1,1): +translate(2,3) -> x in [2,3], y in [3,4];
        # rotate 90 maps (x,y) -> (-y,x), so x in [-4,-3], y in [2,3].
        self.assertEqual(r.fields[0].rect.as_list(), [-4, 2, 1, 1])


class UnplacedLayerTests(unittest.TestCase):
    def _scene(self):
        layers = [{"id": "root", "parent": None}, {"id": "extra", "parent": "root"}]
        fields = [
            {"id": "f", "label": "l", "value": "v", "layer": "extra", "rect": [0, 0, 2, 2]},
        ]
        p = {
            "id": "p",
            "clip": [0, 0, 20, 20],
            "layers": ["root"],
            "placements": {"root": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
            "text_items": [
                {"id": "t", "layer": "extra", "rect": [0, 0, 2, 2], "text": "v", "source": "f"}
            ],
        }
        return scene_from([p], layers=layers, fields=fields)

    def test_unplaced_field_is_not_visible(self):
        r = evaluate(self._scene()).page("p", PREVIEW)
        self.assertEqual(r.fields[0].status, "unplaced")
        self.assertFalse(r.fields[0].visible)

    def test_unplaced_text_item_is_not_readable(self):
        r = evaluate(self._scene()).page("p", TEXT)
        self.assertFalse(r.text[0].placed)
        self.assertFalse(r.text[0].readable)


class PageViewTests(unittest.TestCase):
    def test_view_matrix_shifts_everything(self):
        fields = [{"id": "f", "label": "l", "value": "v", "layer": "root", "rect": [0, 0, 2, 2]}]
        p = {
            "id": "p",
            "clip": [0, 0, 20, 20],
            "view": [1, 0, 0, 1, 6, 4],
            "placements": {"root": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
        }
        r = evaluate(scene_from([p], fields=fields)).page("p", PREVIEW)
        self.assertEqual(r.fields[0].rect.as_list(), [6, 4, 2, 2])
        self.assertEqual(r.boundary_rect.as_list(), [6, 4, 20, 20])


class EmptyGeometryTests(unittest.TestCase):
    def test_zero_area_field_is_never_visible(self):
        fields = [{"id": "f", "label": "l", "value": "v", "layer": "root", "rect": [0, 0, 0, 2]}]
        p = {
            "id": "p",
            "clip": [0, 0, 20, 20],
            "placements": {"root": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
        }
        r = evaluate(scene_from([p], fields=fields)).page("p", PREVIEW)
        self.assertFalse(r.fields[0].visible)

    def test_empty_cover_hides_nothing(self):
        fields = [{"id": "f", "label": "l", "value": "v", "layer": "root", "rect": [0, 0, 4, 2]}]
        covers = [{"id": "c", "layer": "root", "rect": [0, 0, 0, 2], "opaque": True}]
        p = {
            "id": "p",
            "clip": [0, 0, 20, 20],
            "placements": {"root": [1, 0, 0, 1, 0, 0]},
            "approved": ["f"],
            "proposed": ["c"],
        }
        r = evaluate(scene_from([p], fields=fields, covers=covers)).page("p", PREVIEW)
        self.assertEqual(r.fields[0].status, "visible")


if __name__ == "__main__":
    unittest.main()
