#!/usr/bin/env python3
"""Runnable end-to-end demo for flagcompiler with fully synthetic data.

Run from the workspace root:

    python3 examples/quickstart.py

It builds two versions of a tenant feature-flag configuration, explains one
concrete context, compares the versions with exact counts and prints the
minimal changed representative plus the reachable-cycle diff.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import flagcompiler as fc  # noqa: E402


def build_version(name: str, dashboard_cutoff: int, add_guard_cycle: bool = False) -> fc.Version:
    # Context space: plan is a finite enum (plus explicit missing); seats is
    # an integer closed interval [1, 20000] (plus explicit missing).
    attributes = [
        fc.AttributeSpec("plan", "enum",
                         values=("free", "pro", "enterprise"),
                         missing_allowed=True),
        fc.AttributeSpec("seats", "int", min_value=1, max_value=20_000,
                         missing_allowed=True),
    ]

    # Auxiliary switch: final plan variant derived from the base attributes.
    plan_flag = fc.FlagSpec(
        "plan_variant",
        [
            fc.Rule(fc.attr_eq("plan", "enterprise"), "enterprise", name="plan-ent"),
            fc.Rule(fc.attr_eq("plan", "pro"), "pro", name="plan-pro"),
            fc.Rule(fc.attr_between("seats", 1000, 20_000), "enterprise",
                    name="big-seats"),
            fc.Rule(fc.attr_between("seats", 50, 999), "pro", name="mid-seats"),
        ],
        default="free",
    )

    dashboard_rules = [
        fc.Rule(
            fc.all_of(
                fc.attr_between("seats", 1, dashboard_cutoff),
                fc.flag_in("plan_variant", ["pro", "enterprise"]),
            ),
            "new-dashboard", name="rolled-out",
        ),
        fc.Rule(fc.flag_eq("plan_variant", "enterprise"), "enterprise-dashboard",
                name="enterprise-only"),
        fc.Rule(fc.c_true(), "legacy-dashboard", name="fallback"),
    ]

    if add_guard_cycle:
        # New, risky rule: references the dashboard flag itself, but only for
        # a tiny seat region [1, 3].  The ring is reachable for those
        # contexts and stays dormant everywhere else.
        dashboard_rules.insert(
            0,
            fc.Rule(
                fc.all_of(
                    fc.attr_between("seats", 1, 3),
                    fc.flag_eq("dashboard", "new-dashboard"),
                ),
                "cycled-dashboard", name="self-reference-guard",
            ),
        )

    dashboard = fc.FlagSpec("dashboard", dashboard_rules)
    return fc.Version(name, attributes, [plan_flag, dashboard], target="dashboard")


def main() -> None:
    old = build_version("release-2026-11", dashboard_cutoff=200)
    new = build_version("release-2026-12", dashboard_cutoff=500,
                       add_guard_cycle=True)

    print("=" * 78)
    print("1) Explanation for one concrete context (new version)")
    print("=" * 78)
    context = {"plan": "pro", "seats": 120}
    compiler = fc.FlagCompiler(new)
    print(compiler.render_explanation("dashboard", context))

    print()
    print("=" * 78)
    print("2) Version comparison (exact symbolic counts)")
    print("=" * 78)
    report = fc.compare_versions(old, new, target="dashboard")
    print(report.render_text())

    print()
    print("=" * 78)
    print("3) Scale sanity")
    print("=" * 78)
    print(
        f"Declared context universe: {report.total_contexts:,} combinations "
        f"(plan domain 4 incl. missing x seats domain 20001 incl. missing)."
    )
    print(f"Symbolic cells scanned: {report.cells_scanned} "
          f"(vs. {report.total_contexts:,} concrete contexts never enumerated).")


if __name__ == "__main__":
    main()
