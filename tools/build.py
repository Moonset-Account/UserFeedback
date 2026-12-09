#!/usr/bin/env python3
"""Build the publishable site from synthetic fixtures (localhost only).

Outputs:
  dist/calibration.js       exact bytes of the current release script
  dist/index.html           host page with one 51-byte SRI token
  dist/SHA256SUMS           plain-text inventory of the decoded bodies
The previous-release fixture is copied to stale-fixture/ so the local server
can simulate a node that still serves the old release; it is never part of
the public dist/ tree.
"""
from __future__ import annotations

import base64
import hashlib
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
DIST = ROOT / "dist"
STALE = ROOT / "stale-fixture"

SCRIPT_NAME = "calibration.js"
TEMPLATE_NAME = "index.template.html"
PLACEHOLDER = "__INTEGRITY__"


def sri_token(data: bytes) -> str:
    """Return the single 51-ASCII-byte sha256 SRI token for *data*."""
    digest = base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")
    token = "sha256-" + digest
    assert len(token) == 51 and token.isascii()
    return token


def build() -> dict[str, object]:
    DIST.mkdir(exist_ok=True)
    STALE.mkdir(exist_ok=True)

    current = (SRC / "calibration.current.js").read_bytes()
    previous = (SRC / "calibration.previous.js").read_bytes()
    if hashlib.sha256(current).digest() == hashlib.sha256(previous).digest():
        raise SystemExit("current and previous fixtures must differ in content")

    script_path = DIST / SCRIPT_NAME
    script_path.write_bytes(current)

    token = sri_token(current)
    template = (SRC / TEMPLATE_NAME).read_text(encoding="utf-8")
    if PLACEHOLDER not in template:
        raise SystemExit("template missing integrity placeholder")
    (DIST / "index.html").write_text(
        template.replace(PLACEHOLDER, token), encoding="utf-8"
    )

    # Sums describe the DECODED entities, i.e. what the SRI digest covers.
    lines = [
        f"{hashlib.sha256(current).hexdigest()}  {SCRIPT_NAME} (current, decoded)",
        f"{hashlib.sha256(previous).hexdigest()}  calibration.previous.js (stale fixture, decoded)",
    ]
    (DIST / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="ascii")
    shutil.copyfile(SRC / "calibration.previous.js", STALE / SCRIPT_NAME)

    return {"script": script_path, "token": token}


if __name__ == "__main__":
    result = build()
    print("built", result["script"])
    print("integrity token (51 ASCII bytes):", result["token"])
