"""Publication step: turn internal proofs into public PNGs.

The sanitizer removes every textual chunk (tEXt, zTXt, iTXt) and keeps every
other chunk in its original order. IHDR, IDAT (the pixel stream), pHYs
(density) and non-textual ancillary chunks such as gAMA therefore survive
unchanged. Each output is re-read and asserted:

* valid PNG framing and CRCs
* no textual chunk remains
* IHDR dimensions are unchanged
* pHYs density is unchanged
* decoded pixels are byte-identical to the internal source
"""

from __future__ import annotations

import os
import shutil

import pngtool
from build_fixtures import INTERNAL_DIR, SITE_DIR, REVISIONS


def sanitize_chunks(chunks: list[pngtool.Chunk]) -> list[pngtool.Chunk]:
    kept = [c for c in chunks if c.type not in pngtool.TEXTUAL_CHUNK_TYPES]
    types = [c.type for c in kept]
    if types[0] != pngtool.IHDR or types[-1] != pngtool.IEND:
        raise ValueError("sanitization destroyed IHDR/IEND framing")
    if pngtool.IDAT not in types:
        raise ValueError("sanitization removed the IDAT pixel stream")
    return kept


def publish_png(src_path: str, dst_path: str) -> dict:
    src_chunks = pngtool.read_chunks(src_path)
    dst_chunks = sanitize_chunks(src_chunks)

    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    pngtool.write_chunks(dst_path, dst_chunks)

    # Verify the written file independently by reading it back.
    public_chunks = pngtool.read_chunks(dst_path)
    if pngtool.textual_chunks(public_chunks):
        raise AssertionError(f"textual chunk survived in {dst_path}")

    src_ihdr = pngtool.parse_ihdr(next(c for c in src_chunks if c.type == pngtool.IHDR))
    dst_ihdr = pngtool.parse_ihdr(next(c for c in public_chunks if c.type == pngtool.IHDR))
    if src_ihdr != dst_ihdr:
        raise AssertionError(f"IHDR changed in {dst_path}")

    src_phys = [pngtool.parse_phys(c) for c in src_chunks if c.type == pngtool.PHYS]
    dst_phys = [pngtool.parse_phys(c) for c in public_chunks if c.type == pngtool.PHYS]
    if src_phys != dst_phys:
        raise AssertionError(f"pHYs changed in {dst_path}")

    src_w, src_h, src_rgb = pngtool.decode_pixels(src_chunks)
    dst_w, dst_h, dst_rgb = pngtool.decode_pixels(public_chunks)
    if (src_w, src_h, src_rgb) != (dst_w, dst_h, dst_rgb):
        raise AssertionError(f"pixel stream changed in {dst_path}")

    removed = [c.type.decode("ascii") for c in pngtool.textual_chunks(src_chunks)]
    return {
        "src": src_path,
        "dst": dst_path,
        "removed_chunks": removed,
        "kept_chunks": [c.type.decode("ascii") for c in public_chunks],
        "width": dst_w,
        "height": dst_h,
        "phys": dst_phys,
    }


def publish_all() -> list[dict]:
    if os.path.exists(SITE_DIR):
        shutil.rmtree(SITE_DIR)
    reports: list[dict] = []
    for revision in sorted(REVISIONS):
        for density in ("1x", "2x"):
            src = os.path.join(INTERNAL_DIR, revision, f"proof@{density}.png")
            dst = os.path.join(SITE_DIR, "assets", revision, f"proof@{density}.png")
            reports.append(publish_png(src, dst))

    # Edge fixtures are published too so tests can probe them over HTTP.
    edge_map = {
        "clean.png": "clean.png",
        "all-text-types.png": "all-text-types.png",
        "text-before-phys.png": "text-before-phys.png",
        "anisotropic.png": "anisotropic.png",
    }
    for src_name, dst_name in edge_map.items():
        reports.append(
            publish_png(
                os.path.join(INTERNAL_DIR, "edge", src_name),
                os.path.join(SITE_DIR, "assets", "edge", dst_name),
            )
        )
    return reports


if __name__ == "__main__":
    for report in publish_all():
        print(
            os.path.relpath(report["dst"], SITE_DIR),
            "removed=", report["removed_chunks"],
            "kept=", report["kept_chunks"],
        )
