"""Schema validation tests: every malformed input must fail loudly."""

import unittest

from redact_accept import SchemaError, load_dataset


def base_dataset():
    return {
        "schema": "redact-acceptance/1",
        "name": "t",
        "layers": [{"id": "root", "parent": None}],
        "fields": [{"id": "f", "label": "l", "value": "v", "layer": "root", "rect": [0, 0, 2, 2]}],
        "covers": [],
        "pages": [
            {
                "id": "p",
                "clip": [0, 0, 10, 10],
                "placements": {},
                "approved": ["f"],
                "proposed": [],
            }
        ],
    }


class SchemaTests(unittest.TestCase):
    def assert_invalid(self, data, needle):
        with self.assertRaises(SchemaError) as ctx:
            load_dataset(data)
        self.assertIn(needle, str(ctx.exception))

    def test_minimal_dataset_loads(self):
        scene = load_dataset(base_dataset())
        self.assertEqual(scene.name, "t")
        self.assertEqual(list(scene.layers), ["root"])
        self.assertEqual(scene.pages[0].id, "p")

    def test_bad_schema(self):
        data = base_dataset()
        data["schema"] = "nope"
        self.assert_invalid(data, "unsupported schema")

    def test_missing_layers(self):
        data = base_dataset()
        del data["layers"]
        self.assert_invalid(data, "missing required key 'layers'")

    def test_unknown_parent_layer(self):
        data = base_dataset()
        data["layers"].append({"id": "kid", "parent": "ghost"})
        self.assert_invalid(data, "unknown layer 'ghost'")

    def test_duplicate_layer_id(self):
        data = base_dataset()
        data["layers"].append({"id": "root", "parent": None})
        self.assert_invalid(data, "duplicate layer id 'root'")

    def test_layer_cycle(self):
        data = base_dataset()
        data["layers"] = [
            {"id": "a", "parent": "b"},
            {"id": "b", "parent": "a"},
        ]
        data["fields"][0]["layer"] = "a"
        scene = load_dataset(data)
        with self.assertRaises(SchemaError):
            scene.layer_chain("a")

    def test_field_on_unknown_layer(self):
        data = base_dataset()
        data["fields"][0]["layer"] = "ghost"
        self.assert_invalid(data, "unknown layer 'ghost'")

    def test_non_integer_geometry_rejected(self):
        data = base_dataset()
        data["fields"][0]["rect"] = [0.5, 0, 2, 2]
        self.assert_invalid(data, "integer grid")

    def test_non_integer_matrix_rejected(self):
        data = base_dataset()
        data["layers"][0]["transform"] = [2, 0, 0, 2, 0, 0]  # scale 2: entries integral
        # scale 2 is a similarity, allowed; now use a fractional one
        data["layers"][0]["transform"] = [1, 0, 0, 1, 0.5, 0]
        self.assert_invalid(data, "integer grid")

    def test_shear_rejected(self):
        data = base_dataset()
        data["layers"][0]["transform"] = [1, 0, 1, 1, 0, 0]
        self.assert_invalid(data, "rotation/reflection/translation")

    def test_non_unit_scale_rejected(self):
        data = base_dataset()
        data["layers"][0]["transform"] = [2, 0, 0, 2, 0, 0]
        self.assert_invalid(data, "rotation/reflection/translation")

    def test_singular_matrix_rejected(self):
        data = base_dataset()
        data["layers"][0]["transform"] = [0, 0, 0, 1, 0, 0]
        self.assert_invalid(data, "singular")

    def test_unknown_approved_field(self):
        data = base_dataset()
        data["pages"][0]["approved"] = ["nope"]
        self.assert_invalid(data, "unknown field 'nope'")

    def test_duplicate_approved(self):
        data = base_dataset()
        data["pages"][0]["approved"] = ["f", "f"]
        self.assert_invalid(data, "duplicate field 'f'")

    def test_unknown_proposed_cover(self):
        data = base_dataset()
        data["pages"][0]["proposed"] = ["c"]
        self.assert_invalid(data, "unknown cover 'c'")

    def test_unknown_projection(self):
        data = base_dataset()
        data["pages"][0]["projections"] = {"hologram": [1, 0, 0, 1, 0, 0]}
        self.assert_invalid(data, "unknown projection 'hologram'")

    def test_text_source_must_exist(self):
        data = base_dataset()
        data["pages"][0]["text_items"] = [
            {"id": "t", "layer": "root", "rect": [0, 0, 1, 1], "text": "v", "source": "ghost"}
        ]
        self.assert_invalid(data, "unknown field 'ghost'")

    def test_text_order_must_be_unique(self):
        data = base_dataset()
        data["pages"][0]["text_items"] = [
            {"id": "t1", "layer": "root", "rect": [0, 0, 1, 1], "text": "v", "source": "f", "order": 0},
            {"id": "t2", "layer": "root", "rect": [1, 0, 1, 1], "text": "v", "source": "f", "order": 0},
        ]
        self.assert_invalid(data, "order values must be unique")

    def test_notice_field_must_exist(self):
        data = base_dataset()
        data["pages"][0]["notices"] = [
            {"id": "n", "layer": "root", "rect": [0, 0, 1, 1], "text": "x", "field": "ghost"}
        ]
        self.assert_invalid(data, "unknown field 'ghost'")

    def test_page_requires_at_least_one(self):
        data = base_dataset()
        data["pages"] = []
        self.assert_invalid(data, "at least one page")

    def test_missing_page_id(self):
        data = base_dataset()
        del data["pages"][0]["id"]
        self.assert_invalid(data, "missing required key 'id'")

    def test_non_bool_opaque(self):
        data = base_dataset()
        data["covers"] = [{"id": "c", "layer": "root", "rect": [0, 0, 1, 1], "opaque": "yes"}]
        data["pages"][0]["proposed"] = ["c"]
        self.assert_invalid(data, "expected true/false")

    def test_visible_on_empty_list(self):
        data = base_dataset()
        data["covers"] = [{"id": "c", "layer": "root", "rect": [0, 0, 1, 1], "visible_on": []}]
        self.assert_invalid(data, "at least one projection")


if __name__ == "__main__":
    unittest.main()
