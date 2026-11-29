"""Shared builders and helpers for the isolation-checker tests."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import isolation_check as ic  # noqa: E402

PAGE = 4096


def win(
    name,
    device,
    start,
    end,
    *,
    read=True,
    write=False,
    translate=0,
):
    return ic.DeviceWindow(
        name=name,
        device=device,
        start=start,
        end=end,
        read=read,
        write=write,
        translate=translate,
    )


def owner(start, pages, name, page_size=PAGE):
    return ic.PageOwner(start=start, end=start + pages * page_size, owner=name)


def config(*windows, owners=(), shares=(), page_size=PAGE):
    return ic.PlatformConfig(
        page_size=page_size,
        windows=tuple(windows),
        page_owners=tuple(owners),
        shared_declarations=tuple(shares),
    )


def share(device, frame_start, frame_end, purpose="display", read_only=True):
    return ic.SharedDeclaration(
        device=device,
        frame_start=frame_start,
        frame_end=frame_end,
        purpose=purpose,
        read_only=read_only,
    )


def page_codes(report, index):
    return sorted({f.code for f in report.findings if index in f.pages})
