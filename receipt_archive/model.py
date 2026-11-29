"""Data model and manifest parsing for the offline receipt archive.

Why ``(book, page`` identity
----------------------------
Several hand-over books were used one after another, and each book was
printed with the **same serial numbers starting again from one**.  A bare
page number therefore names several physical pages.  Every page is keyed
by ``(book_id, ref)``; the pair is written ``"BOOK:REF"`` when a flat,
human-readable key is needed.

Manifest shape (JSON)::

    {
      "books": [
        {
          "id": "A",
          "page_order": ["01", "02", "03"],     # page numbers, in reading order
          "pages": [
            {"ref": "01", "marks": ["x", "y"]},
            {"ref": "02", "marks": ["x"],
             "available": [{"locale": "Asia/Shanghai",
                            "start": "2026-11-30 07:00",
                            "end": "2026-11-30 19:00"}]}
          ],
          "default_locale": "Asia/Shanghai"      # optional window fallback
        }
      ],
      "receipts": [
        {
          "id": "R1",
          "book": "A",                          # optional: pins a book
          "pattern": ["x"],                     # tear pattern, "*" = one mark
          "window": {"locale": "Asia/Shanghai",
                     "start": "2026-11-30 22:00",
                     "end": "2026-12-01 02:00"}
        }
      ],
      "confirmed_receipts": {
        "R1": "2026-11-30T23:10:00+08:00",
        "R2": {"page": "02", "book": "B", "at": "2026-11-30T23:10:00+08:00"}
      },
      "voided_pages": [{"book": "A", "ref": "03"}],
      "transitions": [
        {"book": "A", "at_index": 2,
         "voided_at_transition": ["02", "03"], "note": "swapped out"}
      ]
    }

Every record is validated strictly: unknown keys are reported rather
than ignored, references must resolve, and duplicates are rejected.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Iterable, Iterator

from .errors import ParseError
from .patterns import normalize_marks
from .timewindow import Window, build_window, parse_moment

_BOOK_KEYS = {"id", "page_order", "pages", "default_locale"}
_PAGE_KEYS = {"ref", "marks", "available"}
_RECEIPT_KEYS = {"id", "book", "pattern", "window", "locale"}
_TRANSITION_KEYS = {
    "book",
    "at_index",
    "voided_at_transition",
    "voided_pages",
    "at",
    "note",
}
_CONFIRMED_KEYS = {"page", "book", "at"}
_PAGE_REF_KEYS = {"book", "ref"}
_MANIFEST_KEYS = {
    "books",
    "receipts",
    "confirmed_receipts",
    "voided_pages",
    "transitions",
}

PageKey = tuple[str, str]


def page_key(book: str, ref: str) -> PageKey:
    return (book, ref)


def format_key(key: PageKey) -> str:
    """Flat, unambiguous rendering of a page key: ``BOOK:REF``."""

    return f"{key[0]}:{key[1]}"


def parse_page_key(value: Any, *, path: str | None = None, default_book: str | None = None) -> PageKey:
    """Read a page key from ``{"book": ..., "ref": ...}`` or ``"BOOK:REF"``.

    A bare ``"REF"`` is accepted only when ``default_book`` is known.
    """

    if isinstance(value, dict):
        extra = set(value) - _PAGE_REF_KEYS
        if extra:
            raise ParseError(f"unknown page key field(s) {sorted(extra)}", path=path)
        if "ref" not in value:
            raise ParseError("page key is missing 'ref'", path=path)
        book = value.get("book", default_book)
        if book is None:
            raise ParseError("page key is missing 'book'", path=path)
        return (str(book).strip(), str(value["ref"]).strip())
    if not isinstance(value, str) or not value.strip():
        raise ParseError("page key must be a non-empty string or object", path=path)
    raw = value.strip()
    if ":" in raw:
        book, ref = raw.split(":", 1)
        book, ref = book.strip(), ref.strip()
        if not book or not ref:
            raise ParseError(f"malformed page key {value!r}", path=path)
        return (book, ref)
    if default_book is None:
        raise ParseError(
            f"page reference {value!r} is ambiguous without a book; "
            "write it as 'BOOK:REF'",
            path=path,
        )
    return (default_book, raw)


def _require(obj: dict, key: str, path: str) -> Any:
    if key not in obj:
        raise ParseError(f"missing required key {key!r}", path=path)
    return obj[key]


def _reject_unknown(obj: dict, allowed: set[str], path: str) -> None:
    extra = set(obj) - allowed
    if extra:
        raise ParseError(f"unknown key(s) {sorted(extra)}", path=path)


def _as_str(value: Any, *, what: str, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ParseError(f"{what} must be a non-empty string", path=path)
    return value.strip()


@dataclass(frozen=True)
class Page:
    key: PageKey
    # Position inside its own book, zero based.
    index: int
    marks: tuple[str, ...]
    # Allowed usage windows.  Empty means the page carries no time limit
    # of its own; the receipt window still applies.
    available: tuple[Window, ...] = ()
    voided: bool = False

    @property
    def book(self) -> str:
        return self.key[0]

    @property
    def ref(self) -> str:
        return self.key[1]

    @property
    def label(self) -> str:
        return format_key(self.key)

    def as_dict(self) -> dict:
        return {
            "book": self.book,
            "ref": self.ref,
            "index": self.index,
            "marks": list(self.marks),
            "voided": self.voided,
            "available": [w.as_dict() for w in self.available],
        }


@dataclass(frozen=True)
class Book:
    id: str
    pages: tuple[Page, ...]
    default_locale: str | None = None

    @property
    def refs(self) -> list[str]:
        return [p.ref for p in self.pages]

    def page(self, ref: str) -> Page:
        for page in self.pages:
            if page.ref == ref:
                return page
        raise KeyError(f"{self.id}:{ref}")

    def has(self, ref: str) -> bool:
        return any(p.ref == ref for p in self.pages)


@dataclass(frozen=True)
class Transition:
    """A hand-over between books, where pages must be cancelled.

    ``at_index`` is the position in the book's page order after which the
    hand-over happens.  ``voided_refs`` are the concrete page numbers that
    need cancellation at this point; they are also treated as voided
    throughout the archive ("换本时需销号的页").

    ``at`` is the optional real instant of the swap.  When it is known,
    the books become a timed sequence: the outgoing book's pages can only
    serve before the swap, and the incoming book's pages only after it.
    """

    book: str
    at_index: int
    voided_refs: tuple[str, ...]
    at: datetime | None = None
    note: str | None = None


@dataclass(frozen=True)
class Confirmed:
    """A receipt already confirmed on paper.

    ``at`` is a real instant (used to filter pages by their usage
    windows); ``page`` pins the physical page; either or both may be set.
    """

    receipt: str
    at: datetime | None = None
    page: PageKey | None = None


@dataclass(frozen=True)
class Receipt:
    id: str
    book: str | None
    pattern: tuple[str, ...]
    window: Window
    locale: str
    confirmed: "Confirmed | None" = None


@dataclass
class Archive:
    books: dict[str, Book]
    receipts: dict[str, Receipt]
    transitions: list[Transition] = field(default_factory=list)
    pattern_mode: str = "overlap"

    def receipt(self, rid: str) -> Receipt:
        try:
            return self.receipts[rid]
        except KeyError as exc:
            raise KeyError(f"unknown receipt {rid!r}") from exc

    def all_pages(self) -> Iterator[Page]:
        for book_id in sorted(self.books):
            yield from self.books[book_id].pages

    def page(self, key: PageKey) -> Page:
        book, ref = key
        if book not in self.books:
            raise KeyError(f"unknown book {book!r}")
        return self.books[book].page(ref)

    def next_book(self, book_id: str) -> str | None:
        """Book used after ``book_id`` at hand-over, from transition order."""

        ordered = [t.book for t in self.transitions]
        if book_id not in ordered:
            return None
        idx = ordered.index(book_id)
        return ordered[idx + 1] if idx + 1 < len(ordered) else None


# ----------------------------------------------------------------------
# Parsing
# ----------------------------------------------------------------------
def _build_pages(raw: Any, book_id: str, locale: str | None, path: str) -> list[Page]:
    order = _require(raw, "page_order", path)
    if not isinstance(order, list) or not order:
        raise ParseError("page_order must be a non-empty list", path=path)
    refs: list[str] = []
    seen: set[str] = set()
    for i, ref in enumerate(order):
        if not isinstance(ref, str) or not ref.strip():
            raise ParseError(f"page_order[{i}] must be a non-empty string", path=path)
        ref = ref.strip()
        if ref in seen:
            raise ParseError(f"duplicate page reference {ref!r} in page_order", path=path)
        seen.add(ref)
        refs.append(ref)
    if "pages" not in raw:
        raise ParseError("book needs a 'pages' list", path=path)
    raw_pages = raw["pages"]
    if not isinstance(raw_pages, list):
        raise ParseError("pages must be a list", path=path)

    marks_by_ref: dict[str, tuple[str, ...]] = {}
    avail_by_ref: dict[str, tuple[Window, ...]] = {}
    for i, page in enumerate(raw_pages):
        ppath = f"{path}.pages[{i}]"
        if not isinstance(page, dict):
            raise ParseError("page must be an object", path=ppath)
        _reject_unknown(page, _PAGE_KEYS, ppath)
        ref = _as_str(_require(page, "ref", ppath), what="page ref", path=ppath)
        if ref in marks_by_ref:
            raise ParseError(f"duplicate page definition {ref!r}", path=ppath)
        marks = normalize_marks(_require(page, "marks", ppath), path=ppath)
        marks_by_ref[ref] = marks

        raw_available = page.get("available", [])
        if raw_available is None:
            raw_available = []
        if not isinstance(raw_available, list):
            raise ParseError("page available must be a list of windows", path=ppath)
        windows = tuple(
            build_window(win, path=f"{ppath}.available[{k}]", default_locale=locale)
            for k, win in enumerate(raw_available)
        )
        avail_by_ref[ref] = windows

    missing = [r for r in refs if r not in marks_by_ref]
    if missing:
        raise ParseError(f"page_order references undefined page(s) {missing}", path=path)
    unlisted = sorted(set(marks_by_ref) - seen)
    if unlisted:
        raise ParseError(f"page(s) defined but not in page_order: {unlisted}", path=path)

    return [
        Page(
            key=(book_id, ref),
            index=i,
            marks=marks_by_ref[ref],
            available=avail_by_ref[ref],
        )
        for i, ref in enumerate(refs)
    ]


def _build_book(raw: Any, path: str) -> Book:
    if not isinstance(raw, dict):
        raise ParseError("book must be an object", path=path)
    _reject_unknown(raw, _BOOK_KEYS, path)
    book_id = _as_str(_require(raw, "id", path), what="book id", path=path)
    if ":" in book_id:
        raise ParseError("book id must not contain ':'", path=path)
    locale = raw.get("default_locale")
    if locale is not None:
        locale = _as_str(locale, what="default_locale", path=path)
    pages = tuple(_build_pages(raw, book_id, locale, path))
    return Book(id=book_id, pages=pages, default_locale=locale)


def _build_receipt(raw: Any, path: str, books: dict[str, Book]) -> Receipt:
    if not isinstance(raw, dict):
        raise ParseError("receipt must be an object", path=path)
    _reject_unknown(raw, _RECEIPT_KEYS, path)
    rid = _as_str(_require(raw, "id", path), what="receipt id", path=path)

    book = raw.get("book")
    if book is not None:
        book = _as_str(book, what="receipt book", path=path)
        if book not in books:
            raise ParseError(f"receipt names unknown book {book!r}", path=path)

    pattern = normalize_marks(_require(raw, "pattern", path), path=path)
    if not pattern:
        raise ParseError("pattern must contain at least one mark", path=path)

    locale = raw.get("locale")
    window_raw = _require(raw, "window", path)
    default_locale = book and books[book].default_locale
    if locale is not None:
        locale = _as_str(locale, what="receipt locale", path=path)
        if isinstance(window_raw, dict):
            win_locale = window_raw.get("locale")
            if win_locale is not None and str(win_locale).strip() != locale:
                raise ParseError("receipt locale disagrees with window locale", path=path)

    window = build_window(window_raw, path=path, default_locale=default_locale or locale)
    if locale is not None and window.locale != locale:
        raise ParseError("receipt locale disagrees with window locale", path=path)
    return Receipt(id=rid, book=book, pattern=pattern, window=window, locale=window.locale)


def _build_transition(raw: Any, path: str, books: dict[str, Book]) -> Transition:
    if not isinstance(raw, dict):
        raise ParseError("transition must be an object", path=path)
    _reject_unknown(raw, _TRANSITION_KEYS, path)
    book = _as_str(_require(raw, "book", path), what="transition book", path=path)
    if book not in books:
        raise ParseError(f"transition names unknown book {book!r}", path=path)
    at_index = raw.get("at_index")
    if isinstance(at_index, bool) or not isinstance(at_index, int):
        raise ParseError("transition at_index must be an integer", path=path)
    if not 0 <= at_index <= len(books[book].pages):
        raise ParseError(
            f"transition at_index {at_index} is outside book {book!r}", path=path
        )
    raw_void = raw.get("voided_at_transition", raw.get("voided_pages", []))
    if not isinstance(raw_void, list):
        raise ParseError("transition voided pages must be a list of refs", path=path)
    refs: list[str] = []
    for item in raw_void:
        ref = _as_str(item, what="transition voided ref", path=path)
        if not books[book].has(ref):
            raise ParseError(f"transition voids unknown page {book}:{ref}", path=path)
        refs.append(ref)
    note = raw.get("note")
    if note is not None and not isinstance(note, str):
        raise ParseError("transition note must be a string", path=path)
    at_raw = raw.get("at")
    at = parse_moment(at_raw, path=f"{path}.at") if at_raw is not None else None
    return Transition(
        book=book, at_index=at_index, voided_refs=tuple(refs), at=at, note=note
    )


def _resolve_confirmed(raw: Any, archive: Archive) -> dict[str, Confirmed]:
    if not isinstance(raw, dict):
        raise ParseError("confirmed_receipts must be an object", path="confirmed_receipts")
    out: dict[str, Confirmed] = {}
    for rid, value in raw.items():
        path = f"confirmed_receipts[{rid!r}]"
        if rid not in archive.receipts:
            raise ParseError(f"confirmation names unknown receipt {rid!r}", path=path)
        receipt = archive.receipts[rid]
        if value is None:
            out[rid] = Confirmed(receipt=rid)
            continue
        if isinstance(value, dict):
            _reject_unknown(value, _CONFIRMED_KEYS, path)
            at_raw = value.get("at")
            at = parse_moment(at_raw, path=path) if at_raw is not None else None
            key: PageKey | None = None
            if "page" in value:
                book_hint = value.get("book", receipt.book)
                key = parse_page_key(value["page"], path=path, default_book=book_hint)
                if key[0] not in archive.books:
                    raise ParseError(
                        f"confirmed page names unknown book {key[0]!r}", path=path
                    )
                if not archive.books[key[0]].has(key[1]):
                    raise ParseError(
                        f"confirmed page {format_key(key)} does not exist", path=path
                    )
                if receipt.book is not None and key[0] != receipt.book:
                    raise ParseError(
                        f"confirmed page {format_key(key)} is outside receipt book "
                        f"{receipt.book!r}",
                        path=path,
                    )
            elif "book" in value:
                raise ParseError("confirmed 'book' needs a 'page'", path=path)
            out[rid] = Confirmed(receipt=rid, at=at, page=key)
            continue
        out[rid] = Confirmed(receipt=rid, at=parse_moment(value, path=path))
    return out


def build_archive(manifest: Any, *, pattern_mode: str = "overlap") -> Archive:
    """Validate a parsed manifest and return an :class:`Archive`."""

    if not isinstance(manifest, dict):
        raise ParseError("manifest must be a JSON object")
    _reject_unknown(manifest, _MANIFEST_KEYS, "")
    if pattern_mode not in ("overlap", "strict"):
        raise ParseError(f"unknown pattern_mode {pattern_mode!r}")

    raw_books = _require(manifest, "books", "")
    if not isinstance(raw_books, list) or not raw_books:
        raise ParseError("books must be a non-empty list", path="books")
    books: dict[str, Book] = {}
    for i, raw in enumerate(raw_books):
        book = _build_book(raw, f"books[{i}]")
        if book.id in books:
            raise ParseError(f"duplicate book id {book.id!r}", path=f"books[{i}]")
        books[book.id] = book

    raw_receipts = _require(manifest, "receipts", "")
    if not isinstance(raw_receipts, list) or not raw_receipts:
        raise ParseError("receipts must be a non-empty list", path="receipts")
    receipts: dict[str, Receipt] = {}
    for i, raw in enumerate(raw_receipts):
        receipt = _build_receipt(raw, f"receipts[{i}]", books)
        if receipt.id in receipts:
            raise ParseError(f"duplicate receipt id {receipt.id!r}", path=f"receipts[{i}]")
        receipts[receipt.id] = receipt

    voided: set[PageKey] = set()
    raw_voided = manifest.get("voided_pages", [])
    if not isinstance(raw_voided, list):
        raise ParseError("voided_pages must be a list", path="voided_pages")
    for i, item in enumerate(raw_voided):
        path = f"voided_pages[{i}]"
        key = parse_page_key(item, path=path)
        if key[0] not in books or not books[key[0]].has(key[1]):
            raise ParseError(f"voided page {format_key(key)} does not exist", path=path)
        voided.add(key)

    raw_transitions = manifest.get("transitions", [])
    if not isinstance(raw_transitions, list):
        raise ParseError("transitions must be a list", path="transitions")
    transitions: list[Transition] = []
    transition_books: set[str] = set()
    for i, raw in enumerate(raw_transitions):
        path = f"transitions[{i}]"
        transition = _build_transition(raw, path, books)
        if transition.book in transition_books:
            raise ParseError(f"book {transition.book!r} has more than one transition", path=path)
        transition_books.add(transition.book)
        transitions.append(transition)
    for transition in transitions:
        for ref in transition.voided_refs:
            voided.add((transition.book, ref))

    updated: dict[str, Book] = {}
    for book_id, book in books.items():
        pages = tuple(
            replace(page, voided=page.key in voided) for page in book.pages
        )
        updated[book_id] = Book(id=book.id, pages=pages, default_locale=book.default_locale)

    archive = Archive(
        books=updated,
        receipts=receipts,
        transitions=transitions,
        pattern_mode=pattern_mode,
    )

    confirmed = _resolve_confirmed(manifest.get("confirmed_receipts", {}), archive)
    for rid, info in confirmed.items():
        archive.receipts[rid] = replace(archive.receipts[rid], confirmed=info)
    return archive
