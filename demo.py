"""Manual demonstration / smoke script (not part of the test suite)."""

import json

from identity_review import ManualCorrection, Record, Source, load_rules, review


def main() -> None:
    rules = load_rules(
        {
            "name_transliterations": {"wei zhang": ["wei chang"]},
            "day_month_swap_marker": "DOB_DM_SWAP",
        }
    )
    records = [
        Record("scan-1", Source.SCAN, {"name": "Wei Chang", "birthday": "1985-03-09"}),
        Record(
            "iss-1",
            Source.ISSUER,
            {
                "name": "Wei Zhang",
                "certificate_id": "AB-1234",
                "birthday": "05/03/1990",
            },
            frozenset({"DOB_DM_SWAP"}),
        ),
        Record(
            "manual-1",
            Source.MANUAL,
            {"name": "Wei Chang", "certificate_id": "AB1234"},
        ),
    ]
    result = review(records, rules)
    print("CONFIRMED:", len(result.confirmed), "PENDING:", len(result.pending))
    for s in result.all_subjects():
        print()
        print("--", s.identity_key, s.status.value)
        print("  resolved:", s.resolved_fields)
        print("  missing :", s.missing_evidence)
        print("  blocked :", s.blocked_fields)
        print(
            "  prov    :",
            {k: (v.record_id, v.source.value) for k, v in s.provenance.items()},
        )
        print("  reasons :")
        for r in s.review_reasons:
            print("     *", r)
    print()
    print("NOTES:")
    for n in result.notes:
        print(" -", n)
    print()
    print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False)[:600])


if __name__ == "__main__":
    main()
