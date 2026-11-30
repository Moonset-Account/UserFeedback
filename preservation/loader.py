"""Load a corpus from a plain JSON document.

The JSON shape mirrors the dataclasses directly so that a case file can be
produced by a records system, reviewed by a human, and re-evaluated years later
without any code change.  See ``README.md`` for an example.

Facts are separated from derivations on purpose: the file contains only things
that happened (items, calendars, notices and when they were received).  It never
contains a computed deadline — that is always recomputed.
"""

from __future__ import annotations

import json
from typing import Any, Mapping, Union

from .errors import DataError
from .model import Corpus


def load_corpus_document(document: Union[str, bytes, Mapping[str, Any]]) -> Corpus:
    """Build a :class:`Corpus` from a JSON string/bytes or an already-parsed dict."""
    if isinstance(document, Mapping):
        data = document
    else:
        if isinstance(document, bytes):
            document = document.decode("utf-8")
        try:
            data = json.loads(document)
        except json.JSONDecodeError as exc:
            raise DataError("bad_json", f"corpus document is not valid JSON: {exc}") from exc
    if not isinstance(data, Mapping):
        raise DataError("bad_json", "corpus document must be a JSON object")
    return Corpus.from_records(
        institutions=data.get("institutions", ()),
        documents=data.get("documents", ()),
        directives=data.get("directives", ()),
        strict=bool(data.get("strict", True)),
    )


def load_corpus_file(path: str) -> Corpus:
    with open(path, "r", encoding="utf-8") as handle:
        return load_corpus_document(handle.read())
