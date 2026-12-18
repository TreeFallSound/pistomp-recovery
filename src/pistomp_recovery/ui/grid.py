"""Cell-grid framebuffer and drawing primitives.

The LCD is a 40x15 grid of 8x16 cells. Every screen draws through a clipped
:class:`Canvas` using five primitives: ``fill``, ``text``, ``frame``,
``shadow`` and ``scrollbar``. All coordinates are cells; pixels exist only
in the rasteriser.
"""

from __future__ import annotations

from typing import Literal

from pistomp_recovery.constants import LCD_HEIGHT, LCD_WIDTH
from pistomp_recovery.ui.colors import ColorName
from pistomp_recovery.ui.widgets.misc import Box

CELL_W: int = 8
CELL_H: int = 16
COLS: int = LCD_WIDTH // CELL_W
ROWS: int = LCD_HEIGHT // CELL_H

DEFAULT_FG: ColorName = "text"
DEFAULT_BG: ColorName = "bg"

HAlign = Literal["left", "center", "right"]
VAlign = Literal["top", "middle", "bottom"]

_BOX_SINGLE: dict[str, str] = {
    "tl": "┌", "tr": "┐", "bl": "└", "br": "┘", "h": "─", "v": "│",
}
_BOX_DOUBLE: dict[str, str] = {
    "tl": "╔", "tr": "╗", "bl": "╚", "br": "╝", "h": "═", "v": "║",
}


class Grid:
    """The 40x15 cell framebuffer: one char, foreground and background per cell."""

    def __init__(self, cols: int = COLS, rows: int = ROWS) -> None:
        self.cols: int = cols
        self.rows: int = rows
        size: int = cols * rows
        self.chars: list[str] = [" "] * size
        self.fg: list[ColorName] = [DEFAULT_FG] * size
        self.bg: list[ColorName] = [DEFAULT_BG] * size

    def clear(self) -> None:
        size = self.cols * self.rows
        self.chars = [" "] * size
        self.fg = [DEFAULT_FG] * size
        self.bg = [DEFAULT_BG] * size

    def snapshot(self) -> str:
        """Exact, human-readable text dump for snapshot tests."""
        lines: list[str] = []
        for y in range(self.rows):
            start: int = y * self.cols
            lines.append("".join(self.chars[start : start + self.cols]).rstrip())
        lines.append("")
        for y in range(self.rows):
            runs: list[str] = []
            start = y * self.cols
            x = 0
            while x < self.cols:
                i = start + x
                fg, bg = self.fg[i], self.bg[i]
                if fg == DEFAULT_FG and bg == DEFAULT_BG:
                    x += 1
                    continue
                end = x + 1
                while end < self.cols:
                    j = start + end
                    if self.fg[j] != fg or self.bg[j] != bg:
                        break
                    end += 1
                cols = f"{x}" if end - x == 1 else f"{x}-{end - 1}"
                runs.append(f"{cols}={fg}/{bg}")
                x = end
            if runs:
                lines.append(f"@{y} " + " ".join(runs))
        return "\n".join(lines).rstrip("\n") + "\n"


class Canvas:
    """A clipped cell view onto a :class:`Grid`."""

    def __init__(self, grid: Grid, clip: Box | None = None) -> None:
        self.grid: Grid = grid
        self.clip: Box = clip if clip is not None else Box(0, 0, grid.cols, grid.rows)

    def clip_to(self, rect: Box) -> "Canvas | None":
        clipped: Box | None = self.clip.clip(rect)
        if clipped is None:
            return None
        return Canvas(self.grid, clipped)

    def _set(self, x: int, y: int, ch: str, fg: ColorName | None, bg: ColorName | None) -> None:
        if x < self.clip.x or x >= self.clip.right or y < self.clip.y or y >= self.clip.bottom:
            return
        grid = self.grid
        i = y * grid.cols + x
        grid.chars[i] = ch
        if fg is not None:
            grid.fg[i] = fg
        if bg is not None:
            grid.bg[i] = bg

    def fill(self, rect: Box, ch: str = " ", fg: ColorName = "text", bg: ColorName = "bg") -> None:
        clipped: Box | None = self.clip.clip(rect)
        if clipped is None:
            return
        for y in range(clipped.y, clipped.bottom):
            for x in range(clipped.x, clipped.right):
                self._set(x, y, ch, fg, bg)

    def text(
        self,
        rect: Box,
        s: str,
        fg: ColorName = "text",
        *,
        h: HAlign = "left",
        v: VAlign = "top",
    ) -> None:
        """Write single-line ``s`` anywhere inside ``rect`` (clipped to rect and canvas)."""
        if not s or rect.is_empty():
            return
        if h == "left":
            x0 = rect.x
        elif h == "center":
            x0 = rect.x + (rect.w - len(s)) // 2
        else:
            x0 = rect.right - len(s)
        if v == "top":
            y = rect.y
        elif v == "middle":
            y = rect.y + (rect.h - 1) // 2
        else:
            y = rect.bottom - 1
        if y < rect.y or y >= rect.bottom:
            return
        for i, ch in enumerate(s):
            x = x0 + i
            if rect.x <= x < rect.right:
                self._set(x, y, ch, fg, None)

    def frame(
        self,
        rect: Box,
        fg: ColorName = "text",
        bg: ColorName | None = None,
        style: Literal["single", "double"] = "single",
    ) -> None:
        """Draw a single- or double-line box border along ``rect``."""
        if rect.w < 2 or rect.h < 2:
            return
        chars = _BOX_SINGLE if style == "single" else _BOX_DOUBLE
        x0, y0, x1, y1 = rect.x, rect.y, rect.right - 1, rect.bottom - 1
        self._set(x0, y0, chars["tl"], fg, bg)
        self._set(x1, y0, chars["tr"], fg, bg)
        self._set(x0, y1, chars["bl"], fg, bg)
        self._set(x1, y1, chars["br"], fg, bg)
        for x in range(x0 + 1, x1):
            self._set(x, y0, chars["h"], fg, bg)
            self._set(x, y1, chars["h"], fg, bg)
        for y in range(y0 + 1, y1):
            self._set(x0, y, chars["v"], fg, bg)
            self._set(x1, y, chars["v"], fg, bg)

    def shadow(self, rect: Box) -> None:
        """Classic DOS drop shadow: one cell right and below, solid black."""
        for y in range(rect.y + 1, rect.bottom + 1):
            self._set(rect.right, y, " ", "shadow", "shadow")
        for x in range(rect.x + 1, rect.right + 1):
            self._set(x, rect.bottom, " ", "shadow", "shadow")

    def scrollbar(
        self,
        rect: Box,
        total: int,
        visible: int,
        first: int,
        fg: ColorName = "text_dim",
        bg: ColorName = "bg",
    ) -> None:
        """One-column block scrollbar: ``░`` track, ``█`` thumb, ▲/▼ caps."""
        if rect.h <= 0 or total <= visible or visible <= 0:
            return
        x = rect.x
        top = rect.y
        bottom = rect.bottom - 1
        inner_y = top
        inner_h = rect.h
        if rect.h >= 3:
            self._set(x, top, "▲", fg, bg)
            self._set(x, bottom, "▼", fg, bg)
            inner_y = top + 1
            inner_h = rect.h - 2
        if inner_h <= 0:
            return
        thumb_h = max(1, min(inner_h, inner_h * visible // total))
        max_first = max(1, total - visible)
        thumb_y = inner_y + (inner_h - thumb_h) * min(max(first, 0), max_first) // max_first
        for y in range(inner_y, inner_y + inner_h):
            if thumb_y <= y < thumb_y + thumb_h:
                self._set(x, y, "█", fg, bg)
            else:
                self._set(x, y, "░", fg, bg)
