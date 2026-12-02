#!/usr/bin/env python3
"""Runnable quickstart for replay_invites using the local synthetic dataset.

Run from the repository root:

    python3 examples/quickstart.py

It only uses the Python standard library and the bundled
``data/synthetic_case.json``; no network access is involved.
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from replay_invites import ReplayEngine, load_dataset  # noqa: E402
from replay_invites.report import render_day_view  # noqa: E402


def at(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def main() -> int:
    dataset = load_dataset(ROOT / "data" / "synthetic_case.json")
    engine = ReplayEngine.from_dataset(dataset)

    print("案例:", dataset.case_id, "-", dataset.description[:60], "...\n")

    # 1) 调查员关注的当天：2026-10-19（A3 的原定槽位日），打开邮件时点 12:00Z。
    view_1019 = engine.day_view(
        dataset, date(2026, 10, 19),
        as_of=at("2026-10-19T12:00:00Z"), display_tz="TZ/East",
    )
    print(render_day_view(view_1019))

    # 2) 改期后的显示日 2026-10-20：A3 以新时间 14:00 出现，原邮件 MAIL-1003。
    view_1020 = engine.day_view(
        dataset, date(2026, 10, 20),
        as_of=at("2026-10-20T12:00:00Z"), display_tz="TZ/East",
    )
    print("2026-10-20 场次摘要:")
    for s in view_1020.sessions:
        print(f"  - [{s.status.label_cn}] {s.display.wall:%Y-%m-%d %H:%M} "
              f"{s.display.zone} {s.series_id} #{s.occurrence_index + 1} "
              f"mail={s.mail_id} identity_original={s.original_wall:%Y-%m-%d %H:%M}")
    print()

    # 3) 封存时间线中 A3 的裁决演变。
    print("A3（SER-A 原定 2026-10-19T10:00）在各封存点的裁决:")
    for snap in engine.seal_timeline(dataset):
        row = next(r for r in snap.summary_rows()
                   if r["identity"] == "SER-A|TZ/East|2026-10-19T10:00:00")
        print(f"  {snap.seal_id} @ {snap.sealed_at:%Y-%m-%dT%H:%MZ}: "
              f"resolution={row['resolution']} effective={row['effective_mail_id']} "
              f"MAIL-1004={row['decisions'].get('MAIL-1004')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
