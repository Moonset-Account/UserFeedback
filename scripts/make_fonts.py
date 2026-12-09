#!/usr/bin/env python3
"""Generate the three synthetic exhibition fonts used by the fixture.

Each font is built from scratch with fontTools, no external assets.

Face keys and the advance width of their designated glyph at 20px:
  exhibit-a1.ttf : "A" -> 11px  (advance 550 / upem 1000)
  exhibit-a2.ttf : "A" -> 15px  (advance 750 / upem 1000)
  exhibit-b.ttf  : "0" ->  9px  (advance 450 / upem 1000)

The faces are synthetic test fixtures: one area alternates a1/a2 (both cover
uppercase A), the other alternates a1/b (b only covers the digit zero).
"""

import math
import os
import sys

from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

UPEM = 1000
FONT_SIZE = 20


def polygon(pen, points):
    pen.moveTo(points[0])
    for pt in points[1:]:
        pen.lineTo(pt)
    pen.closePath()


def hollow_a(width, stem=60):
    """A capital A made of two contours, fitted into the given advance."""
    right = width - 40
    mid = width / 2.0
    pen = TTGlyphPen(None)
    outer = [
        (40, 0),
        (mid - 30, 740),
        (mid + 30, 740),
        (right, 0),
        (right - stem, 0),
        (mid + 30, 610),
        (mid - 30, 610),
        (40 + stem, 0),
    ]
    polygon(pen, outer)
    # crossbar
    bar_y = 260
    bar_h = 70
    left_at = 40 + (mid - 60) * (bar_y / 740.0)
    right_at = right - (mid - 60) * (bar_y / 740.0)
    polygon(
        pen,
        [
            (left_at, bar_y),
            (right_at, bar_y),
            (right_at, bar_y + bar_h),
            (left_at, bar_y + bar_h),
        ],
    )
    return pen.glyph()


def oval_zero(width, outer_rx=170, outer_ry=360, inner_rx=95, inner_ry=250):
    """A digit zero: an outer ellipse and a reversed inner counter."""
    cx = width / 2.0
    cy = 370.0
    pen = TTGlyphPen(None)

    def ellipse(rx, ry, clockwise):
        steps = 36
        pts = []
        for i in range(steps):
            angle = 2 * math.pi * i / steps
            if not clockwise:
                angle = -angle
            pts.append(
                (
                    round(cx + rx * math.cos(angle), 2),
                    round(cy + ry * math.sin(angle), 2),
                )
            )
        pen.moveTo(pts[0])
        for pt in pts[1:]:
            pen.lineTo(pt)
        pen.closePath()

    ellipse(outer_rx, outer_ry, clockwise=True)
    ellipse(inner_rx, inner_ry, clockwise=False)
    return pen.glyph()


def build_font(path, family, style, glyphs, advances, cmap):
    fb = FontBuilder(UPEM, isTTF=True)
    glyph_order = [".notdef"] + list(glyphs.keys())
    fb.setupGlyphOrder(glyph_order)
    fb.setupCharacterMap(cmap)
    fb.setupGlyf({".notdef": TTGlyphPen(None).glyph(), **glyphs})
    metrics = {".notdef": (500, 0)}
    for name, advance in advances.items():
        metrics[name] = (advance, 40)
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable(
        {
            "familyName": family,
            "styleName": style,
            "uniqueFontIdentifier": f"{family} {style} synthetic fixture",
            "fullName": f"{family} {style}",
            "psName": f"{family}-{style}".replace(" ", ""),
            "version": "Version 1.000",
        }
    )
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    fb.setupPost()
    fb.save(path)
    print(f"wrote {path}")


def main(out_dir):
    os.makedirs(out_dir, exist_ok=True)

    build_font(
        os.path.join(out_dir, "exhibit-a1.ttf"),
        family="Exhibit A1",
        style="Regular",
        glyphs={"A": hollow_a(550, stem=64)},
        advances={"A": 550},
        cmap={0x41: "A"},
    )
    build_font(
        os.path.join(out_dir, "exhibit-a2.ttf"),
        family="Exhibit A2",
        style="Regular",
        glyphs={"A": hollow_a(750, stem=110)},
        advances={"A": 750},
        cmap={0x41: "A"},
    )
    build_font(
        os.path.join(out_dir, "exhibit-b.ttf"),
        family="Exhibit B",
        style="Regular",
        glyphs={"zero": oval_zero(450)},
        advances={"zero": 450},
        cmap={0x30: "zero"},
    )

    # Self-check: report the advance widths at 20px for the designated glyphs.
    from fontTools.ttLib import TTFont

    for name, glyph, expected in [
        ("exhibit-a1.ttf", "A", 11),
        ("exhibit-a2.ttf", "A", 15),
        ("exhibit-b.ttf", "zero", 9),
    ]:
        font = TTFont(os.path.join(out_dir, name))
        advance = font["hmtx"][glyph][0]
        px = advance / UPEM * FONT_SIZE
        status = "ok" if abs(px - expected) < 1e-9 else "MISMATCH"
        print(f"{name}: {glyph} advance={advance} -> {px}px [{status}]")
        if status != "ok":
            raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "site/fonts")
