"""Glyph rasteriser: cells -> RGB565 pixels for the SPI panel.

Glyphs are the 8x16 bitmaps extracted from Mx437 IBM VGA: the 256 CP437 glyphs
(``ui/fonts/cp437-8x16.bin``) plus the non-CP437 glyphs the UI uses, arrows,
blocks, triangles and notes (``ui/fonts/extras-8x16.bin``). Unknown characters
fall back to ``?``.
"""

from __future__ import annotations

import struct
from pathlib import Path

from pistomp_recovery.ui.colors import COLORS, ColorName
from pistomp_recovery.ui.grid import CELL_H, CELL_W, Grid
from pistomp_recovery.ui.widgets.misc import Box

_FONT_DIR: Path = Path(__file__).parent / "fonts"
_GLYPH_PATHS: tuple[Path, ...] = (
    _FONT_DIR / "cp437-8x16.bin",
    _FONT_DIR / "extras-8x16.bin",
)
_RECORD: int = 4 + CELL_H  # LE uint32 codepoint + 16 row bytes (MSB = left pixel)

_FALLBACK: str = "?"
_GLYPHS: dict[int, bytes] = {}
_COLOR_BYTES: dict[ColorName, bytes] = {}
# Each tile is 16 row-strings of 16 bytes (8 RGB565 pixels), so a screen row
# is assembled by joining one string per cell rather than slicing 600 tiles.
_TILES: dict[tuple[str, ColorName, ColorName], tuple[bytes, ...]] = {}


def _load_glyphs() -> dict[int, bytes]:
    if not _GLYPHS:
        for path in _GLYPH_PATHS:
            data: bytes = path.read_bytes()
            for i in range(0, len(data), _RECORD):
                cp: int = struct.unpack_from("<I", data, i)[0]
                _GLYPHS[cp] = data[i + 4 : i + _RECORD]
    return _GLYPHS


def _rgb565_bytes(rgb: tuple[int, int, int]) -> bytes:
    r, g, b = rgb
    value: int = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
    return struct.pack(">H", value)


def _color_bytes(name: ColorName) -> bytes:
    if name not in _COLOR_BYTES:
        _COLOR_BYTES[name] = _rgb565_bytes(COLORS[name])
    return _COLOR_BYTES[name]


def _glyph(ch: str) -> bytes:
    glyphs = _load_glyphs()
    return glyphs.get(ord(ch)) or glyphs[ord(_FALLBACK)]


def _tile(ch: str, fg: ColorName, bg: ColorName) -> tuple[bytes, ...]:
    key = (ch, fg, bg)
    cached = _TILES.get(key)
    if cached is not None:
        return cached
    glyph = _glyph(ch)
    fg_b = _color_bytes(fg)
    bg_b = _color_bytes(bg)
    tile: list[bytes] = []
    for bits in glyph:
        tile.append(
            b"".join(
                fg_b if bits & (1 << (CELL_W - 1 - x)) else bg_b for x in range(CELL_W)
            )
        )
    result = tuple(tile)
    _TILES[key] = result
    return result


def rasterise(grid: Grid, rect: Box) -> bytes:
    """Render the cells of ``rect`` (cell coordinates) to row-major RGB565 bytes."""
    out = bytearray()
    join = b"".join
    for cy in range(rect.y, rect.bottom):
        base: int = cy * grid.cols
        row_tiles = [
            _tile(grid.chars[base + cx], grid.fg[base + cx], grid.bg[base + cx])
            for cx in range(rect.x, rect.right)
        ]
        for py in range(CELL_H):
            out += join(tile[py] for tile in row_tiles)
    return bytes(out)
