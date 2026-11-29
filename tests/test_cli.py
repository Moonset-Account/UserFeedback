"""End-to-end CLI tests, including exit codes and the example graph."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from proof_trimmer.cli import EXIT_INFEASIBLE, EXIT_INVALID, EXIT_OK, main

from support import build_graph, make_package, make_version

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def run_cli(*argv: str) -> tuple[int, dict]:
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main(list(argv))
    return code, json.loads(buffer.getvalue())


def _write_graph(directory: str, graph) -> str:
    raw = {
        "schema_version": 1,
        "packages": [
            make_package(
                p.id,
                p.size,
                institution=p.institution,
                covers=p.covers,
                prereqs=p.prereqs,
                disclosure=p.disclosure,
            )
            for p in graph.packages.values()
        ],
        "versions": [
            make_version(v.id, v.required_checks, dict(v.min_witnesses))
            for v in graph.versions.values()
        ],
    }
    groups = {gid: list(insts) for gid, insts in graph.groups.items()}
    if groups:
        raw["groups"] = groups
    path = Path(directory) / "graph.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    return str(path)


class ExampleGraphTests(unittest.TestCase):
    def test_release_example_partner_ceiling(self):
        code, payload = run_cli(
            "--graph",
            str(EXAMPLES / "release.json"),
            "--version",
            "v1",
            "--ceiling",
            "partner",
            "--verify",
        )
        self.assertEqual(code, EXIT_OK)
        self.assertTrue(payload["feasible"])
        self.assertEqual(payload["selection"], ["build-audit", "build-outsider",
                                                "core-common", "security-scan"])
        self.assertEqual(payload["total_size"], 155)

    def test_release_example_public_ceiling_is_infeasible(self):
        code, payload = run_cli(
            "--graph",
            str(EXAMPLES / "release.json"),
            "--version",
            "v1",
            "--ceiling",
            "public",
        )
        self.assertEqual(code, EXIT_INFEASIBLE)
        self.assertFalse(payload["feasible"])
        (gap,) = payload["gaps"]
        self.assertEqual(gap["check"], "security")
        self.assertEqual(
            {c["blocking_package"] for c in gap["blocked_candidates"]},
            {"security-scan", "security-internal"},
        )


class CliBehaviourTests(unittest.TestCase):
    def test_feasible_exit_code_and_verify(self):
        graph = build_graph(
            [make_package("p", 4, covers=["c"])], [make_version("v", ["c"])]
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_graph(tmp, graph)
            code, payload = run_cli(
                "--graph", path, "--version", "v", "--ceiling", "public", "--verify"
            )
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(payload["selection"], ["p"])

    def test_missing_file_is_invalid_input(self):
        code, payload = run_cli(
            "--graph", "/nope.json", "--version", "v", "--ceiling", "public"
        )
        self.assertEqual(code, EXIT_INVALID)
        self.assertIn("error", payload)

    def test_unknown_version_is_invalid_input(self):
        graph = build_graph(
            [make_package("p", 4, covers=["c"])], [make_version("v", ["c"])]
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_graph(tmp, graph)
            code, payload = run_cli(
                "--graph", path, "--version", "zzz", "--ceiling", "public"
            )
        self.assertEqual(code, EXIT_INVALID)
        self.assertIn("unknown version", payload["error"])

    def test_bad_ceiling_is_rejected_by_argparse(self):
        with self.assertRaises(SystemExit) as ctx:
            main(["--graph", "x", "--version", "v", "--ceiling", "secret"])
        self.assertNotEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
