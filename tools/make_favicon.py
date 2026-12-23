"""Write ``trading/static/ui/favicon.ico`` from the same mark as ``favicon.svg``.

The app ships an SVG favicon (crisp at any size, supported by every current
browser) plus this 16/32px ``.ico`` for the clients that still ask for
``/favicon.ico``.  Pillow is not installed in the venv, so the mark is
rasterised here with the stdlib: draw at 8x, box-filter down, wrap the PNGs in
an ICO container.

    .venv\\Scripts\\python.exe tools\\make_favicon.py

The geometry below is the SVG's: a 64-unit rounded square in the accent blue
with a serif "I" knocked out in white.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

BOX = 64.0
RADIUS = 16.0
ACCENT = (76, 125, 240)  # --accent #4C7DF0
INK = (255, 255, 255)
# (x0, y0, x1, y1) of the three bars that make the "I"
BARS = ((20.0, 17.0, 44.0, 23.0), (29.0, 23.0, 35.0, 41.0), (20.0, 41.0, 44.0, 47.0))
SIZES = (16, 32)
SUPERSAMPLE = 8
OUT = Path(__file__).resolve().parent.parent / "trading" / "static" / "ui" / "favicon.ico"


def _inside_rounded_square(x: float, y: float) -> bool:
    if not (0.0 <= x <= BOX and 0.0 <= y <= BOX):
        return False
    cx = min(max(x, RADIUS), BOX - RADIUS)
    cy = min(max(y, RADIUS), BOX - RADIUS)
    return (x - cx) ** 2 + (y - cy) ** 2 <= RADIUS * RADIUS


def _sample(x: float, y: float) -> tuple[int, int, int, int]:
    if not _inside_rounded_square(x, y):
        return (0, 0, 0, 0)
    for x0, y0, x1, y1 in BARS:
        if x0 <= x <= x1 and y0 <= y <= y1:
            return (*INK, 255)
    return (*ACCENT, 255)


def _render(size: int) -> list[bytes]:
    """RGBA scanlines for one square icon, antialiased by supersampling."""
    rows: list[bytes] = []
    step = BOX / size
    n = SUPERSAMPLE * SUPERSAMPLE
    for j in range(size):
        row = bytearray()
        for i in range(size):
            r = g = b = a = 0
            for sy in range(SUPERSAMPLE):
                y = (j + (sy + 0.5) / SUPERSAMPLE) * step
                for sx in range(SUPERSAMPLE):
                    x = (i + (sx + 0.5) / SUPERSAMPLE) * step
                    pr, pg, pb, pa = _sample(x, y)
                    r += pr * pa
                    g += pg * pa
                    b += pb * pa
                    a += pa
            if a:
                row += bytes((round(r / a), round(g / a), round(b / a), round(a / n)))
            else:
                row += b"\x00\x00\x00\x00"
        rows.append(bytes(row))
    return rows


def _png(size: int, rows: list[bytes]) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + row for row in rows)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def build() -> bytes:
    images = [(size, _png(size, _render(size))) for size in SIZES]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries = b""
    payload = b""
    for size, data in images:
        entries += struct.pack(
            "<BBBBHHII", size, size, 0, 0, 1, 32, len(data), offset + len(payload)
        )
        payload += data
    return header + entries + payload


def main() -> None:
    OUT.write_bytes(build())
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes, sizes {', '.join(map(str, SIZES))})")


if __name__ == "__main__":
    main()
