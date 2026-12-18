"""Grid, Canvas primitives and the rasteriser."""

from __future__ import annotations

from pistomp_recovery.ui.colors import COLORS
from pistomp_recovery.ui.grid import CELL_H, CELL_W, COLS, ROWS, Canvas, Grid
from pistomp_recovery.ui.raster import rasterise
from pistomp_recovery.ui.widgets.misc import Box


def _row(grid: Grid, y: int) -> str:
    return "".join(grid.chars[y * grid.cols : (y + 1) * grid.cols]).rstrip()


def test_canvas_clips_fill_and_text() -> None:
    grid = Grid()
    canvas = Canvas(grid).clip_to(Box(0, 0, 5, 2))
    assert canvas is not None
    canvas.text(Box(3, 0, 10, 1), "abcdef", "text")
    canvas.fill(Box(0, 1, 10, 10), "x", "warning", "bg")
    assert _row(grid, 0) == "   ab"
    assert _row(grid, 1) == "xxxxx"
    assert _row(grid, 2) == ""


def test_text_alignment() -> None:
    grid = Grid()
    c = Canvas(grid)
    c.text(Box(0, 0, 10, 1), "ab", "text", h="center")
    c.text(Box(0, 1, 10, 1), "ab", "text", h="right")
    c.text(Box(0, 2, 10, 3), "ab", "text", h="center", v="middle")
    assert _row(grid, 0) == "    ab"
    assert _row(grid, 1) == "        ab"
    assert _row(grid, 3) == "    ab"


def test_frame_draws_only_border() -> None:
    grid = Grid()
    Canvas(grid).frame(Box(0, 0, 4, 3), "text", bg="bg", style="double")
    assert _row(grid, 0) == "╔══╗"
    assert _row(grid, 1) == "║  ║"
    assert _row(grid, 2) == "╚══╝"


def test_shadow_is_offset_black_cells() -> None:
    grid = Grid()
    Canvas(grid).shadow(Box(1, 1, 2, 2))
    assert grid.bg[2 * grid.cols + 3] == "shadow"
    assert grid.bg[3 * grid.cols + 2] == "shadow"
    assert grid.bg[3 * grid.cols + 3] == "shadow"
    assert grid.bg[1 * grid.cols + 1] == "bg"


def test_scrollbar_thumb_and_caps() -> None:
    grid = Grid()
    Canvas(grid).scrollbar(Box(0, 0, 1, 5), total=10, visible=5, first=0)
    column = [grid.chars[y * grid.cols] for y in range(5)]
    assert column[0] == "▲"
    assert column[-1] == "▼"
    assert column.count("█") >= 1
    assert "░" in column
    Canvas(Grid()).scrollbar(Box(0, 0, 1, 5), total=5, visible=5, first=0)


def test_rasterise_output_size_and_colors() -> None:
    grid = Grid()
    grid.chars[0] = "█"
    grid.fg[0] = "warning"
    grid.bg[0] = "shadow"
    data = rasterise(grid, Box(0, 0, 1, 1))
    assert len(data) == CELL_W * CELL_H * 2
    r, g, b = COLORS["warning"]
    assert data[:2] == ((r & 0xF8) << 8 | (g & 0xFC) << 3 | b >> 3).to_bytes(2, "big")
    # space cell (second row of the grid) is all background
    grid.chars[grid.cols] = " "
    data = rasterise(grid, Box(0, 1, 1, 1))
    r, g, b = COLORS["bg"]
    assert data[:2] == ((r & 0xF8) << 8 | (g & 0xFC) << 3 | b >> 3).to_bytes(2, "big")


def test_rasterise_full_frame_size() -> None:
    grid = Grid()
    assert len(rasterise(grid, Box(0, 0, COLS, ROWS))) == 320 * 240 * 2


def test_unknown_char_falls_back() -> None:
    grid = Grid()
    grid.chars[0] = "?"
    expected = rasterise(grid, Box(0, 0, 1, 1))
    grid.chars[0] = "\u2603"
    assert rasterise(grid, Box(0, 0, 1, 1)) == expected
