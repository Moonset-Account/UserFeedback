"""Command line interface for the invitation replay module.

Examples
--------
python3 -m replay_invites day --date 2026-10-19 \
    --at 2026-10-19T12:00:00Z --display-tz TZ/East --explain
python3 -m replay_invites seals
python3 -m replay_invites why --mail MAIL-1004 --at 2026-10-19T12:00:00Z
python3 -m replay_invites day --date 2026-10-26 --json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Optional, Sequence

from .engine import ReplayEngine
from .io import load_dataset
from .model import Dataset
from .report import (
    render_day_view,
    render_mail_explanation,
    render_seal_timeline,
)
from .timezones import coerce_instant

DEFAULT_DATA = Path(__file__).resolve().parents[1] / "data" / "synthetic_case.json"


def _parse_date(text: str) -> date:
    return date.fromisoformat(text)


def _parse_at(text: Optional[str], dataset: Dataset) -> Optional[object]:
    if not text:
        return None
    return coerce_instant(text, dataset.registry, dataset.viewer_tz)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m replay_invites",
        description="按封存/接收时点回放会议邀请与撤回，重建指定日期的日历场次视图。",
    )
    parser.add_argument("--data", default=str(DEFAULT_DATA),
                        help="合成数据 JSON 路径（默认 data/synthetic_case.json）")
    sub = parser.add_subparsers(dest="command", required=True)

    day = sub.add_parser("day", help="查询指定日期的逐场显示")
    day.add_argument("--date", required=True, type=_parse_date, help="查询日期 YYYY-MM-DD")
    day.add_argument("--at", default=None,
                     help="打开邮件的回放时点（ISO-8601 带偏移/Z）；默认该日显示时区 23:59:59")
    day.add_argument("--display-tz", default=None, help="显示时区键（默认数据集 viewer_tz）")
    day.add_argument("--json", action="store_true", help="输出 JSON 而非中文报告")
    day.add_argument("--no-why", action="store_true",
                     help="不输出“旧撤回为何未改变视图”专节")

    seals = sub.add_parser("seals", help="按所有封存时点回放并打印版本演变")
    seals.add_argument("--json", action="store_true")

    why = sub.add_parser("why", help="解释某封邮件在其目标场次上的裁决")
    why.add_argument("--mail", required=True, help="原邮件编号，如 MAIL-1004")
    why.add_argument("--at", default=None, help="回放时点（默认取该邮件收到时间）")
    why.add_argument("--json", action="store_true")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        dataset = load_dataset(args.data)
        engine = ReplayEngine.from_dataset(dataset)

        if args.command == "day":
            as_of = _parse_at(args.at, dataset)
            view = engine.day_view(
                dataset,
                query_date=args.date,
                as_of=as_of,
                display_tz=args.display_tz,
            )
            if args.json:
                print(json.dumps(view.to_dict(), ensure_ascii=False, indent=2))
            else:
                print(render_day_view(view, show_why_block=not args.no_why), end="")
            return 0

        if args.command == "seals":
            snapshots = engine.seal_timeline(dataset)
            if args.json:
                print(json.dumps(
                    [s.to_dict() for s in snapshots],
                    ensure_ascii=False, indent=2,
                ))
            else:
                print(render_seal_timeline(snapshots), end="")
            return 0

        if args.command == "why":
            as_of = _parse_at(args.at, dataset)
            traces = engine.traces_for_mail(dataset, args.mail, as_of)
            if args.json:
                print(json.dumps([t.to_dict() for t in traces],
                                 ensure_ascii=False, indent=2))
            else:
                print(render_mail_explanation(traces, args.mail), end="")
            return 0

        parser.error(f"unknown command {args.command!r}")  # pragma: no cover
        return 2
    except (FileNotFoundError, KeyError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
