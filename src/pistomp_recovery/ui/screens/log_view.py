from __future__ import annotations

from typing import Callable

from pistomp_recovery.ui.colors import ColorName
from pistomp_recovery.ui.grid import COLS, ROWS, Canvas, Grid
from pistomp_recovery.ui.screens import Screen
from pistomp_recovery.ui.widgets.header import ICON_BACK, Header
from pistomp_recovery.ui.widgets.misc import Box, InputEvent

_HSCROLL_STEP: int = 5  # columns


class LogViewScreen(Screen):
    """Fullscreen log viewer with vertical and horizontal scrolling.

    Nav encoder selects lines. Tweak1 scrolls all lines horizontally.
    LONG_CLICK or navigating to and clicking the back icon exits.
    """

    def __init__(
        self,
        grid: Grid,
        lines: list[str],
        on_back: Callable[[], None],
        title: str = "Crash Log",
    ) -> None:
        super().__init__(grid)
        self._lines: list[str] = lines
        self._on_back: Callable[[], None] | None = on_back
        self._header: Header = Header(title, ICON_BACK)
        self._scroll: int = max(0, len(lines) - self._content_lines())
        self._hscroll: int = 0
        self._sel: int = len(lines) - 1 if lines else 0
        self._on_header: bool = False

    def draw(self, clip: Box | None = None) -> None:
        canvas: Canvas | None = Canvas(self._grid).clip_to(
            clip if clip is not None else Box(0, 0, COLS, ROWS)
        )
        if canvas is None:
            return
        canvas.fill(Box(0, 0, COLS, ROWS), " ", "text", "bg")
        self._header.draw(canvas, icon_selected=self._on_header)
        self._draw_lines(canvas)

    def _content_top(self) -> int:
        return 1

    def _content_lines(self) -> int:
        return max(1, self._grid.rows - self._content_top())

    def _draw_lines(self, canvas: Canvas) -> None:
        top: int = self._content_top()
        lines: int = self._content_lines()
        end: int = min(self._scroll + lines, len(self._lines))
        visible: int = COLS - 2

        for i in range(self._scroll, end):
            y: int = top + (i - self._scroll)
            selected: bool = i == self._sel and not self._on_header
            if selected:
                canvas.fill(Box(0, y, COLS - 1, 1), " ", "sel_fg", "sel_bg")
                fg: ColorName = "sel_fg"
            else:
                fg = "text"
            text = self._lines[i][self._hscroll : self._hscroll + visible]
            canvas.text(Box(1, y, visible, 1), text, fg)

        canvas.scrollbar(
            Box(COLS - 1, top, 1, lines), len(self._lines), lines, self._scroll
        )

    def handle_event(self, event: InputEvent) -> list[Box]:
        full = [Box(0, 0, COLS, ROWS)]
        if event == InputEvent.LEFT:
            if self._on_header:
                self._on_header = False
                self._sel = len(self._lines) - 1
            elif self._sel == 0:
                self._on_header = True
            else:
                self._sel -= 1
            self._scroll_into_view()
            return full
        if event == InputEvent.RIGHT:
            if self._on_header:
                self._on_header = False
                self._sel = 0
            elif self._sel >= len(self._lines) - 1:
                self._on_header = True
            else:
                self._sel += 1
            self._scroll_into_view()
            return full
        if event in (InputEvent.TWEAK1_LEFT, InputEvent.TWEAK2_LEFT):
            self._hscroll = max(0, self._hscroll - _HSCROLL_STEP)
            return full
        if event in (InputEvent.TWEAK1_RIGHT, InputEvent.TWEAK2_RIGHT):
            max_w = max((len(line) for line in self._lines), default=0)
            view_w = COLS - 2
            self._hscroll = min(max(0, max_w - view_w), self._hscroll + _HSCROLL_STEP)
            return full
        if event == InputEvent.CLICK and self._on_header:
            self._go_back()
            return full
        if event == InputEvent.LONG_CLICK:
            self._go_back()
            return full
        return []

    def _scroll_into_view(self) -> None:
        if self._on_header:
            return
        lines: int = self._content_lines()
        if self._sel < self._scroll:
            self._scroll = self._sel
        elif self._sel >= self._scroll + lines:
            self._scroll = self._sel - lines + 1
