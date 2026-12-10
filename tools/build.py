#!/usr/bin/env python3
"""Build exact-size synthetic static assets without network access."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SITE = ROOT / "site"
ASSETS = SITE / "assets"
MARKER = b"/* __SYNTHETIC_PADDING__ */\n"
TARGETS = {
    "base.js": ("base.template.js", 4096),
    "left.js": ("left.template.js", 12288),
    "right.js": ("right.template.js", 20480),
}


def exact_padding(template: bytes, target: int) -> bytes:
    if MARKER not in template:
        raise ValueError("missing synthetic padding marker")
    without_marker = template.replace(MARKER, b"", 1)
    padding_size = target - len(without_marker)
    prefix = b"// Synthetic padding keeps the generated chunk at an exact KiB size.\n/*"
    suffix = b"*/\n"
    if padding_size <= len(prefix) + len(suffix):
        raise ValueError("target is smaller than required runtime code")
    body_size = padding_size - len(prefix) - len(suffix)
    padding = prefix + (b"x" * body_size) + suffix
    result = without_marker + padding
    if len(result) != target:
        raise AssertionError((len(result), target))
    return result


def main() -> None:
    if SITE.exists():
        shutil.rmtree(SITE)
    ASSETS.mkdir(parents=True)
    shutil.copy2(SRC / "index.html", SITE / "index.html")

    manifest = {}
    for output_name, (template_name, target) in TARGETS.items():
        template = (SRC / template_name).read_bytes()
        output = exact_padding(template, target)
        (ASSETS / output_name).write_bytes(output)
        manifest[output_name] = {
            "bytes": len(output),
            "kibibytes": len(output) / 1024,
            "exact_target": target
        }

    test_source = ROOT / "tests" / "browser.html"
    if test_source.exists():
        shutil.copy2(test_source, SITE / "browser-test.html")
    (SITE / "asset-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8"
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(f"site directory: {SITE}")


if __name__ == "__main__":
    main()
