"""Shared fixtures and helpers for the archive tests.

Manifests are built in-process so each test states its own scenario
instead of depending on opaque data files.
"""

from __future__ import annotations

import itertools
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from receipt_archive import build_archive  # noqa: E402


def page(ref, marks, available=None):
    entry = {"ref": ref, "marks": list(marks)}
    if available is not None:
        entry["available"] = available
    return entry


def book(book_id, pages, default_locale="Asia/Shanghai"):
    entry = {
        "id": book_id,
        "page_order": [p["ref"] for p in pages],
        "pages": pages,
    }
    if default_locale is not None:
        entry["default_locale"] = default_locale
    return entry


def receipt(rid, pattern, start, end, *, book_id=None, locale="Asia/Shanghai"):
    entry = {
        "id": rid,
        "pattern": list(pattern),
        "window": {"locale": locale, "start": start, "end": end},
    }
    if book_id is not None:
        entry["book"] = book_id
    return entry


def manifest(books, receipts, **extra):
    data = {"books": books, "receipts": receipts}
    data.update(extra)
    return data


def brute_force_pairings(manifest_data, pattern_mode="overlap"):
    """Independent reference: enumerate every injective receipt->page map.

    Recomputes the candidate edges from first principles using the
    library only for pattern/time primitives, so the matching code is
    checked against an exhaustive search rather than against itself.
    """

    from receipt_archive.model import build_archive
    from receipt_archive.patterns import candidate_positions
    from receipt_archive.solver import windows_overlap

    archive = build_archive(manifest_data, pattern_mode=pattern_mode)
    allowed = {}
    for rid, r in archive.receipts.items():
        confirmed = r.confirmed
        fixed = confirmed.page if confirmed else None
        options = []
        for page_obj in archive.all_pages():
            if r.book is not None and page_obj.book != r.book:
                continue
            if page_obj.voided:
                continue
            positions = candidate_positions(r.pattern, page_obj.marks, mode=pattern_mode)
            if fixed is None and not positions:
                continue
            at = confirmed.at if confirmed else None
            if at is not None:
                if not r.window.contains(at):
                    continue
                if page_obj.available and not any(
                    w.contains(at) for w in page_obj.available
                ):
                    continue
            elif page_obj.available and not any(
                windows_overlap(r.window, w) for w in page_obj.available
            ):
                continue
            if fixed is not None and page_obj.key != fixed:
                continue
            options.append(page_obj.key)
        allowed[rid] = options

    rids = sorted(archive.receipts)
    pairings = []
    for combo in itertools.product(*(allowed[r] for r in rids)):
        if len(set(combo)) == len(combo):
            pairings.append(dict(zip(rids, combo)))
    return allowed, pairings


class ArchiveTestCase(unittest.TestCase):
    def build(self, data, **kwargs):
        return build_archive(data, **kwargs)
