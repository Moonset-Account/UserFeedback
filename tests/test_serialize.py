"""Dict/JSON serialization and file round-trips."""

import json
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import flagcompiler as fc  # noqa: E402


RICH_DICT = {
    "name": "rich",
    "target": "svc",
    "attributes": [
        {"name": "age", "kind": "int", "min": 0, "max": 120,
         "missing_allowed": True},
        {"name": "tier", "kind": "enum", "values": ["free", "pro", "ent"],
         "missing_allowed": False},
    ],
    "flags": [
        {
            "name": "tier_flag",
            "default": "free",
            "rules": [
                {"name": "ent", "variant": "ent",
                 "when": {"op": "eq", "attr": "tier", "value": "ent"}},
                {"name": "pro", "variant": "pro",
                 "when": {"op": "in", "attr": "tier", "values": ["pro"]}},
            ],
        },
        {
            "name": "svc",
            "rules": [
                {"name": "premium", "variant": "premium", "when": {"all": [
                    {"op": "between", "attr": "age", "lo": 18, "hi": 65},
                    {"op": "in", "flag": "tier_flag", "values": ["ent", "pro"]},
                    {"not": {"op": "is_missing", "attr": "age"}},
                ]}},
                {"name": "any-rule", "variant": "other", "when": {"any": [
                    {"op": "lt", "attr": "age", "value": 18},
                    {"op": "gt", "attr": "age", "value": 65},
                ]}},
                {"when": {"op": "true"}, "variant": "standard"},
            ],
        },
    ],
}


class TestSerialization(unittest.TestCase):
    def test_dict_parse_evaluate_and_roundtrip(self):
        version = fc.version_from_dict(RICH_DICT)
        self.assertEqual(version.name, "rich")
        self.assertEqual(version.target, "svc")
        self.assertEqual([a.name for a in version.attributes], ["age", "tier"])
        self.assertEqual([f.name for f in version.flags], ["tier_flag", "svc"])

        c = fc.FlagCompiler(version)
        self.assertEqual(c.evaluate("svc", {"age": 30, "tier": "ent"}).variant,
                         "premium")
        self.assertEqual(c.evaluate("svc", {"age": 10, "tier": "free"}).variant,
                         "other")  # age<18 -> any-rule
        self.assertEqual(c.evaluate("svc", {"age": 80, "tier": "free"}).variant,
                         "other")  # age>65 -> any-rule
        self.assertEqual(c.evaluate("svc", {"age": 40, "tier": "free"}).variant,
                         "standard")

        # Serialize back and re-parse: identical decisions on sampled contexts.
        data = fc.version_to_dict(version)
        self.assertEqual(json.dumps(data, ensure_ascii=False).count('"op"'),
                         json.dumps(RICH_DICT, ensure_ascii=False).count('"op"'))
        again = fc.version_from_dict(json.loads(json.dumps(data)))
        for ctx in (
            {"age": 30, "tier": "ent"},
            {"age": 10, "tier": "pro"},
            {"age": 70, "tier": "ent"},
            {"age": 40, "tier": "free"},
            {"age": None, "tier": "pro"},
        ):
            self.assertEqual(
                fc.evaluate(version, "svc", ctx).variant,
                fc.evaluate(again, "svc", ctx).variant,
                msg=ctx,
            )

    def test_json_file_roundtrip(self):
        version = fc.version_from_dict(RICH_DICT)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "version.json"
            fc.dump_version(version, path)
            loaded = fc.load_version(path)
            self.assertEqual(
                fc.evaluate(loaded, "svc", {"age": 25, "tier": "pro"}).variant,
                "premium",
            )
            # report_to_json writes a file and returns the text.
            old = fc.version_from_dict(RICH_DICT)
            changed = json.loads(json.dumps(RICH_DICT))
            changed["flags"][1]["rules"][0]["when"]["all"][0]["hi"] = 70
            new = fc.version_from_dict(changed)
            report = fc.compare_versions(old, new)
            out = Path(tmp) / "report.json"
            text = fc.report_to_json(report, out)
            self.assertTrue(out.exists())
            parsed = json.loads(text)
            # age: 121 integers [0,120] + missing = 122; tier: 3 enum values.
            self.assertEqual(parsed["total_contexts"], 122 * 3)

    def test_parse_errors_are_config_errors(self):
        with self.assertRaises(fc.ConfigError):
            fc.version_from_dict({"name": "bad", "attributes": [
                {"name": "a", "kind": "weird"}]})
        with self.assertRaises(fc.ConfigError):
            fc.version_from_dict({"name": "bad", "flags": [
                {"name": "f", "rules": [{"variant": "v"}]}]})  # missing when


if __name__ == "__main__":
    unittest.main(verbosity=2)
