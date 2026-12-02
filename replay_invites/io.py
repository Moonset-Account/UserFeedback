"""Load replay datasets from JSON files or plain dictionaries."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .model import Dataset, MailMessage, SealPoint, SeriesSpec
from .timezones import TimezoneRegistry, coerce_instant, parse_naive_local


def dataset_from_dict(raw: dict[str, Any]) -> Dataset:
    """Build a :class:`Dataset` from the documented JSON-compatible mapping."""
    registry = TimezoneRegistry.from_dict(raw.get("timezones", {}))
    default_tz = raw.get("viewer_tz")

    seals = [
        SealPoint(
            seal_id=str(item["seal_id"]),
            sealed_at=coerce_instant(item["sealed_at"], registry, default_tz),
            note=str(item.get("note", "")),
        )
        for item in raw.get("seals", [])
    ]

    series: list[SeriesSpec] = []
    for item in raw.get("series", []):
        series.append(SeriesSpec(
            series_id=str(item["series_id"]),
            mail_id=str(item["mail_id"]),
            start_local=parse_naive_local(str(item["start_local"])),
            tz=str(item["tz"]),
            received_at=coerce_instant(item["received_at"], registry, default_tz),
            interval_days=int(item.get("interval_days", 1)),
            count=int(item.get("count", 1)),
            duration_minutes=int(item.get("duration_minutes", 60)),
            seq=int(item.get("seq", 0)),
            mailbox=str(item.get("mailbox", raw.get("mailbox", "investigator@example.test"))),
            title=str(item.get("title", "")),
            overlap_policy=item.get("overlap_policy"),
        ))

    messages: list[MailMessage] = []
    for item in raw.get("messages", []):
        messages.append(MailMessage(
            mail_id=str(item["mail_id"]),
            received_at=coerce_instant(item["received_at"], registry, default_tz),
            seq=int(item["seq"]),
            kind=str(item["kind"]),
            series_id=str(item["series_id"]),
            target_original_local=parse_naive_local(str(item["target_original_local"])),
            tz=item.get("tz"),
            new_local=(parse_naive_local(str(item["new_local"]))
                       if item.get("new_local") else None),
            new_tz=item.get("new_tz"),
            duration_minutes=int(item["duration_minutes"]) if item.get("duration_minutes") else None,
            body_text=item.get("body_text"),
            archived_at=(coerce_instant(item["archived_at"], registry, default_tz)
                         if item.get("archived_at") else None),
            note=str(item.get("note", "")),
        ))

    return Dataset(
        case_id=str(raw.get("case_id", "untitled")),
        registry=registry,
        series=series,
        messages=messages,
        seals=seals,
        viewer_tz=raw.get("viewer_tz"),
        description=str(raw.get("description", "")),
        mailbox=str(raw.get("mailbox", "investigator@example.test")),
        raw=raw,
    )


def load_dataset(path: str | Path) -> Dataset:
    """Load a dataset from a UTF-8 JSON file."""
    file_path = Path(path)
    with file_path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    return dataset_from_dict(raw)


def dump_jsonable(obj: Any) -> str:
    """Serialize view objects (dataclasses/enums/datetimes) to JSON text."""
    from .serialize import to_jsonable

    return json.dumps(to_jsonable(obj), ensure_ascii=False, indent=2, sort_keys=False)
