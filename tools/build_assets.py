#!/usr/bin/env python3
"""Generate deterministic synthetic exhibit assets (no network, no real data).

Each stylesheet body is padded to exactly 1536 bytes. The two disabled west
themes are real files on disk but are never referenced by the application.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
WEST = SITE / "dist" / "west"
EAST = SITE / "dist" / "east"

STYLE_BYTES = 1536


def write_exact(path: Path, css: bytes) -> None:
    assert isinstance(css, bytes)
    assert len(css) == STYLE_BYTES, (path, len(css))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(css)
    print(f"wrote {path.relative_to(ROOT)} ({len(css)} bytes)")


def make_css(hall_id: str, color: str, theme: str, enabled: bool) -> bytes:
    """Build an ASCII stylesheet padded to exactly 1536 bytes."""
    header = (
        f"/* exhibit-label-style hall={hall_id} theme={theme} "
        f"enabled={int(enabled)} */\n"
    )
    rules = (
        f".hall-label {{ color: {color}; }}\n"
        f".hall-card[data-hall=\"{hall_id}\"] .hall-label {{ color: {color}; }}\n"
        f":root {{ --hall-color: {color}; --hall-id: \"{hall_id}\"; }}\n"
    )
    prefix = (header + rules).encode("ascii")
    assert len(prefix) < STYLE_BYTES - 4
    # Filler layout (deterministic, auditable without long space runs):
    #   60 marker lines of 22 bytes = 1320 bytes, plus a 6-byte "yyyyyy" tail.
    line = b"x0123456789abcdefghij\n"  # 22 bytes
    assert len(line) == 22
    line_count, tail_len = 60, 6
    filler = line * line_count + (b"y" * tail_len)
    filler_len = STYLE_BYTES - len(prefix) - 4  # opening "/*" + closing "*/\n"
    assert len(filler) == filler_len, (len(filler), filler_len)
    return prefix + b"/*" + filler + b"*/\n"


WEST_STAMP = """<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128" data-hall="west" role="img" aria-label="west hall stamp">
  <circle cx="64" cy="64" r="54" fill="none" stroke="#8a2f2a" stroke-width="5"/>
  <circle cx="64" cy="64" r="44" fill="none" stroke="#8a2f2a" stroke-width="2"/>
  <text x="64" y="71" text-anchor="middle" font-family="serif" font-size="22" fill="#8a2f2a">WEST</text>
</svg>
"""

EAST_STAMP = """<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128" data-hall="east" role="img" aria-label="east hall stamp">
  <rect x="12" y="12" width="104" height="104" fill="none" stroke="#1f4e79" stroke-width="5"/>
  <rect x="22" y="22" height="84" width="84" fill="none" stroke="#1f4e79" stroke-width="2"/>
  <text x="64" y="71" text-anchor="middle" font-family="serif" font-size="22" fill="#1f4e79">EAST</text>
</svg>
"""


def main() -> None:
    write_exact(WEST / "style.css", make_css("west", "#8a2f2a", "default", True))
    write_exact(WEST / "style-theme-a.css", make_css("west", "#7a3b1d", "theme-a", False))
    write_exact(WEST / "style-theme-b.css", make_css("west", "#5f4b32", "theme-b", False))
    write_exact(EAST / "style.css", make_css("east", "#1f4e79", "default", True))
    (WEST / "stamp.svg").write_text(WEST_STAMP, encoding="utf-8")
    (EAST / "stamp.svg").write_text(EAST_STAMP, encoding="utf-8")
    print("wrote dist/west/stamp.svg and dist/east/stamp.svg")


if __name__ == "__main__":
    main()
