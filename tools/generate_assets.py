#!/usr/bin/env python3
"""Generate fully synthetic crop assets and the first-screen dimension manifest.

Outputs (all under web/):
  assets/crops/narrow/fig-XX.svg   80 CSS px wide crops (two aspect ratios)
  assets/crops/wide/fig-XX.svg      120 CSS px wide, *different* crop framing
  assets/manifest.json              dimension list for every variant
  assets/manifest.js                same list as window.__CROP_MANIFEST__
                                    (synchronous first-screen <script>)

No network access, no external images, no credentials. Deterministic.
"""
from __future__ import annotations

import json
import os
import random
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WEB = REPO / "web"
NARROW_DIR = WEB / "assets" / "crops" / "narrow"
WIDE_DIR = WEB / "assets" / "crops" / "wide"

FIGURE_COUNT = 40  # tests exercise 24 / 30 / 37; 40 leaves headroom

# Fixed rendered widths demanded by the problem statement.
NARROW_W = 80
WIDE_W = 120

# The two editions deliberately have DIFFERENT aspect ratios, and the two
# files are different crop windows/compositions of the same synthetic scene
# family (shared hue + motif seed per figure id).
DIMENSIONS = {
    "narrow": {
        "landscape": (80, 54),    # 1.481 : 1
        "portrait": (80, 108),    # 0.741 : 1
    },
    "wide": {
        "landscape": (120, 80),   # 1.500 : 1
        "portrait": (120, 150),   # 0.800 : 1
    },
}

# 8-step interleaved orientation pattern: no long runs, both orientations,
# fig-00 is a landscape lead crop so the first-body-character anchor is
# directly sensitive to the inline crop width.
ORIENT_PATTERN = ["landscape", "portrait", "landscape", "portrait",
                  "portrait", "landscape", "portrait", "landscape"]


def orientation_for(index: int) -> str:
    if index == 0:
        return "landscape"
    return ORIENT_PATTERN[index % len(ORIENT_PATTERN)]


def _hsl(h: float, s: float, l: float, a: float = 1.0) -> str:
    return f"hsla({h:.1f},{s:.0f}%,{l:.0f}%,{a})"


def render_svg(*, fig_index: int, fig_id: str, edition: str,
               orientation: str, w: int, h: int) -> str:
    rng = random.Random(20261209 + fig_index * 1009 + (0 if edition == "narrow" else 77))
    hue = (fig_index * 47 + 12) % 360
    hue2 = (hue + 42) % 360
    accent = (hue + 178) % 360
    is_wide = edition == "wide"
    tag_cn = "窄裁" if edition == "narrow" else "宽裁"
    orient_cn = "横" if orientation == "landscape" else "竖"
    fs_label = 9 if not is_wide else 12
    fs_id = 8 if not is_wide else 11

    parts: list[str] = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" role="img" '
        f'aria-label="synthetic crop {fig_id} {edition} {orientation} {w}x{h}">'
    )
    parts.append("<defs>")
    parts.append(
        f'<linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{_hsl(hue, 72, 62)}"/>'
        f'<stop offset="1" stop-color="{_hsl(hue2, 68, 40)}"/>'
        f"</linearGradient>"
    )
    # Fine synthetic texture grid (suggests a photographed crop, no external data).
    step = 12 if is_wide else 8
    parts.append(
        f'<pattern id="grid" width="{step}" height="{step}" patternUnits="userSpaceOnUse">'
        f'<path d="M {step} 0 L 0 0 0 {step}" fill="none" '
        f'stroke="rgba(255,255,255,0.10)" stroke-width="0.6"/></pattern>'
    )
    parts.append("</defs>")
    parts.append(f'<rect width="{w}" height="{h}" fill="url(#g)"/>')
    parts.append(f'<rect width="{w}" height="{h}" fill="url(#grid)"/>')

    if is_wide:
        # Wide edition: a broader crop window with horizontally distributed motifs.
        sun_r = h * (0.16 + rng.random() * 0.05)
        parts.append(
            f'<circle cx="{w * (0.74 + rng.random()*0.08):.1f}" '
            f'cy="{h * (0.28 + rng.random()*0.1):.1f}" r="{sun_r:.1f}" '
            f'fill="{_hsl(accent, 85, 72, 0.9)}"/>'
        )
        for k in range(4):
            cx = w * (0.12 + k * 0.24 + rng.random() * 0.05)
            cy = h * (0.62 + rng.random() * 0.22)
            rw = w * (0.10 + rng.random() * 0.10)
            rh = h * (0.18 + rng.random() * 0.22)
            color = "rgba(255,255,255,0.20)" if k % 2 == 0 else _hsl(accent, 80, 68, 0.55)
            parts.append(
                f'<rect x="{cx - rw/2:.1f}" y="{cy - rh/2:.1f}" '
                f'width="{rw:.1f}" height="{rh:.1f}" rx="{max(2, rw*0.12):.1f}" fill="{color}"/>'
            )
        # Diagonal crop-band marker unique to the wide framing.
        parts.append(
            f'<polygon points="0,{h*0.82:.1f} {w},{h*0.62:.1f} {w},{h:.0f} 0,{h:.0f}" '
            f'fill="rgba(0,0,0,0.18)"/>'
        )
    else:
        # Narrow edition: a tighter, zoomed crop with overlapping dominant shapes.
        r1 = h * (0.42 + rng.random() * 0.12)
        parts.append(
            f'<circle cx="{w * (0.42 + rng.random()*0.16):.1f}" '
            f'cy="{h * (0.40 + rng.random()*0.12):.1f}" r="{r1:.1f}" '
            f'fill="rgba(255,255,255,0.22)"/>'
        )
        r2 = h * (0.22 + rng.random() * 0.10)
        parts.append(
            f'<circle cx="{w * (0.72 + rng.random()*0.1):.1f}" '
            f'cy="{h * (0.70 + rng.random()*0.12):.1f}" r="{r2:.1f}" '
            f'fill="{_hsl(accent, 82, 70, 0.75)}"/>'
        )
        bw = w * (0.5 + rng.random() * 0.2)
        bh = h * 0.16
        parts.append(
            f'<rect x="{w*0.08:.1f}" y="{h*(0.16+rng.random()*0.1):.1f}" '
            f'width="{bw:.1f}" height="{bh:.1f}" rx="{bh/2:.1f}" '
            f'fill="rgba(0,0,0,0.22)"/>'
        )
        parts.append(
            f'<polygon points="0,{h} {w*0.55:.1f},{h} 0,{h*0.55:.1f}" '
            f'fill="{_hsl(hue2, 70, 30, 0.55)}"/>'
        )

    # Crop frame border.
    parts.append(
        f'<rect x="0.75" y="0.75" width="{w-1.5}" height="{h-1.5}" '
        f'fill="none" stroke="rgba(255,255,255,0.75)" stroke-width="1.5"/>'
    )

    # Identity / dimension labels (humans and screenshots can tell editions apart).
    chip_w = fs_id * 3.4 + 8
    chip_h = fs_id + 7
    parts.append(
        f'<rect x="4" y="4" width="{chip_w:.1f}" height="{chip_h:.1f}" rx="3" '
        f'fill="rgba(20,24,33,0.55)"/>'
    )
    parts.append(
        f'<text x="{8:.1f}" y="{4 + fs_id + 1.5:.1f}" font-size="{fs_id}" '
        f'font-family="-apple-system,BlinkMacSystemFont,\'PingFang SC\','
        f'\'Hiragino Sans GB\',\'Microsoft YaHei\',sans-serif" '
        f'fill="#ffffff" font-weight="700">F{fig_index:02d}</text>'
    )
    label = f"{orient_cn}·{tag_cn} {w}×{h}"
    ly = h - 6
    parts.append(
        f'<text x="{w - 5:.1f}" y="{ly:.1f}" font-size="{fs_label}" '
        f'text-anchor="end" '
        f'font-family="-apple-system,BlinkMacSystemFont,\'PingFang SC\','
        f'\'Hiragino Sans GB\',\'Microsoft YaHei\',sans-serif" '
        f'fill="#ffffff" stroke="rgba(0,0,0,0.45)" stroke-width="2.5" '
        f'paint-order="stroke" font-weight="600">{label}</text>'
    )
    parts.append("</svg>")
    return "\n".join(parts)


def main() -> None:
    NARROW_DIR.mkdir(parents=True, exist_ok=True)
    WIDE_DIR.mkdir(parents=True, exist_ok=True)
    (WEB / "assets").mkdir(parents=True, exist_ok=True)

    figures = []
    for i in range(FIGURE_COUNT):
        fig_id = f"fig-{i:02d}"
        orientation = orientation_for(i)
        nw, nh = DIMENSIONS["narrow"][orientation]
        ww, wh = DIMENSIONS["wide"][orientation]

        narrow_svg = render_svg(
            fig_index=i, fig_id=fig_id, edition="narrow",
            orientation=orientation, w=nw, h=nh,
        )
        wide_svg = render_svg(
            fig_index=i, fig_id=fig_id, edition="wide",
            orientation=orientation, w=ww, h=wh,
        )
        (NARROW_DIR / f"{fig_id}.svg").write_text(narrow_svg, encoding="utf-8")
        (WIDE_DIR / f"{fig_id}.svg").write_text(wide_svg, encoding="utf-8")

        figures.append({
            "id": fig_id,
            "index": i,
            "orientation": orientation,
            "narrow": {"src": f"assets/crops/narrow/{fig_id}.svg", "w": nw, "h": nh},
            "wide": {"src": f"assets/crops/wide/{fig_id}.svg", "w": ww, "h": wh},
        })

    manifest = {
        "generator": "tools/generate_assets.py",
        "note": "Synthetic crops only. Dimensions are the first-screen manifest; "
                "the page reserves layout from these values before any image response.",
        "narrowWidthCssPx": NARROW_W,
        "wideWidthCssPx": WIDE_W,
        "figureCount": FIGURE_COUNT,
        "figures": figures,
    }
    (WEB / "assets" / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    manifest_js = (
        "/* AUTO-GENERATED by tools/generate_assets.py — do not edit by hand. */\n"
        "window.__CROP_MANIFEST__ = "
        + json.dumps(manifest, ensure_ascii=False, indent=2)
        + ";\n"
    )
    (WEB / "assets" / "manifest.js").write_text(manifest_js, encoding="utf-8")

    n_land = sum(1 for f in figures if f["orientation"] == "landscape")
    print(f"generated {FIGURE_COUNT} figure sets "
          f"({n_land} landscape / {FIGURE_COUNT - n_land} portrait), "
          f"{FIGURE_COUNT * 2} SVG files + manifest")


if __name__ == "__main__":
    main()
