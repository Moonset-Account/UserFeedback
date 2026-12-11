"""Build the synthetic input set.

Two revisions (rev-a, rev-b) each carry an internal proof pair:

* proof@1x.png - 48x48, 72 DPI density in pHYs
* proof@2x.png - 96x96, 144 DPI density in pHYs

The 1x and 2x art inside one revision share the same RGB color values, as the
story states. The internal files additionally carry private textual metadata
(print batch numbers) in tEXt/zTXt/iTXt chunks. Everything is generated
locally; no network access and no real credentials are involved.

Outputs land under ``internal/`` which is never served, and under ``site/``
only after the sanitizer in publish.py has stripped textual chunks.
"""

from __future__ import annotations

import os

import pngtool

ROOT = os.path.dirname(os.path.abspath(__file__))
INTERNAL_DIR = os.path.join(ROOT, "internal")
SITE_DIR = os.path.join(ROOT, "site")

# (logical size in px, physical px, dpi)
SIZE_1X = (48, 48, 72)
SIZE_2X = (96, 96, 144)

REVISIONS = {
    "rev-a": {
        "fill": (214, 64, 64),
        "border": (40, 12, 12),
        "batch": "BATCH-A-20261211-001",
        "press": "PRESS-LINE-7",
    },
    "rev-b": {
        "fill": (42, 150, 92),
        "border": (8, 44, 26),
        "batch": "BATCH-B-20261211-014",
        "press": "PRESS-LINE-3",
    },
}


def draw(width: int, height: int, fill: tuple[int, int], border: tuple[int, int]):
    """Return RGB bytes for a filled card with a 1/8-wide solid border."""
    border_width = max(1, min(width, height) // 8)
    pixels = bytearray(width * height * 3)
    for y in range(height):
        for x in range(width):
            on_border = (
                x < border_width
                or y < border_width
                or x >= width - border_width
                or y >= height - border_width
            )
            r, g, b = border if on_border else fill
            idx = (y * width + x) * 3
            pixels[idx] = r
            pixels[idx + 1] = g
            pixels[idx + 2] = b
    return bytes(pixels)


def build_proof(width: int, height: int, dpi: int, spec: dict, density_name: str):
    rgb = draw(width, height, spec["fill"], spec["border"])
    chunks = [
        pngtool.make_ihdr(width, height),
        # A non-textual ancillary chunk: sanitization must preserve it.
        pngtool.make_chunk(pngtool.GAMA, b"\x00\x00\xb1\x8f"),  # gamma 0.45
        pngtool.make_phys_chunk(pngtool.dpi_to_ppm(dpi), pngtool.dpi_to_ppm(dpi)),
        # Private print metadata, deliberately Latin-1 and keyword based.
        pngtool.make_text_chunk("Print-Batch-No", spec["batch"]),
        pngtool.make_text_chunk("Press-Line", spec["press"]),
        pngtool.make_text_chunk(
            "Proof-Note", f"internal {density_name} proof; do not publish"
        ),
        pngtool.encode_pixels(width, height, rgb),
        pngtool.make_chunk(pngtool.IEND, b""),
    ]
    return chunks, rgb


def build_revision(name: str, spec: dict) -> None:
    out_dir = os.path.join(INTERNAL_DIR, name)
    os.makedirs(out_dir, exist_ok=True)
    for density_name, (width, height, dpi) in (
        ("1x", SIZE_1X),
        ("2x", SIZE_2X),
    ):
        chunks, _ = build_proof(width, height, dpi, spec, density_name)
        pngtool.write_chunks(os.path.join(out_dir, f"proof@{density_name}.png"), chunks)


def build_edge_fixtures() -> None:
    """Boundary cases for the sanitizer and parser."""
    edge_dir = os.path.join(INTERNAL_DIR, "edge")
    os.makedirs(edge_dir, exist_ok=True)
    width, height, dpi = 16, 16, 96
    rgb = draw(width, height, (30, 60, 120), (5, 10, 20))
    base = [
        pngtool.make_ihdr(width, height),
        pngtool.make_phys_chunk(pngtool.dpi_to_ppm(dpi), pngtool.dpi_to_ppm(dpi)),
        pngtool.encode_pixels(width, height, rgb),
        pngtool.make_chunk(pngtool.IEND, b""),
    ]

    # 1. Already-clean file: publication must be byte stable (idempotent path).
    pngtool.write_chunks(os.path.join(edge_dir, "clean.png"), base)

    # 2. All three textual chunk flavors, including Unicode and compressed.
    with_text = base[:-1] + [
        pngtool.make_text_chunk("Print-Batch-No", "BATCH-EDGE-999"),
        pngtool.make_ztxt_chunk("Ztxt-Batch", "BATCH-EDGE-Z-999"),
        pngtool.make_itxt_chunk("国际批号", "印工批号-边值-λ"),
        pngtool.make_chunk(pngtool.IEND, b""),
    ]
    pngtool.write_chunks(os.path.join(edge_dir, "all-text-types.png"), with_text)

    # 3. Textual chunk placed immediately after IHDR (ordering edge case).
    front_text = [
        base[0],
        pngtool.make_text_chunk("Print-Batch-No", "BATCH-EDGE-FRONT"),
        *base[1:],
    ]
    pngtool.write_chunks(os.path.join(edge_dir, "text-before-phys.png"), front_text)

    # 4. Non-square density (horizontal vs vertical ppm differ) must survive.
    ppm_x = pngtool.dpi_to_ppm(120)
    ppm_y = pngtool.dpi_to_ppm(96)
    anisotropic = [
        pngtool.make_ihdr(width, height),
        pngtool.make_phys_chunk(ppm_x, ppm_y),
        pngtool.encode_pixels(width, height, rgb),
        pngtool.make_chunk(pngtool.IEND, b""),
    ]
    pngtool.write_chunks(os.path.join(edge_dir, "anisotropic.png"), anisotropic)


def build_all() -> None:
    for name, spec in REVISIONS.items():
        build_revision(name, spec)
    build_edge_fixtures()
    print("internal fixtures written under", INTERNAL_DIR)


if __name__ == "__main__":
    build_all()
