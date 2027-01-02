from __future__ import annotations

from typing import Callable

from pistomp_recovery.items import Row, Target
from pistomp_recovery.service import CrashInfo, is_crash_result
from pistomp_recovery.ui.colors import ColorName
from pistomp_recovery.ui.grid import COLS, Canvas, Grid
from pistomp_recovery.ui.screens.menu_screen import HEADER, SEP, MenuScreen
from pistomp_recovery.ui.widgets.header import ICON_EXIT
from pistomp_recovery.ui.widgets.misc import Box, InputEvent

_HSCROLL_STEP: int = 5  # columns
_TEXTAREA_LINES: int = 6

NO_LOG_MESSAGE: str = "(no log available)"


class CrashScreen(MenuScreen):
    """Crash recovery: failed-service summary, log textarea, and actions.

    The log textarea shows the last 6 log lines, in a yellow frame when
    selected. Tweak1 scrolls it horizontally. Clicking opens the fullscreen
    log view.
    """

    def __init__(
        self,
        grid: Grid,
        on_resume: Callable[[], None],
        on_recovery: Callable[[], None],
        on_show_log: Callable[[], None],
        crash_info: CrashInfo | None = None,
    ) -> None:
        self._hscroll: int = 0
        self._log_lines: list[str] = []
        self._on_show_log: Callable[[], None] = on_show_log

        rows: list[Row] = []
        if crash_info is not None:
            for svc, state in crash_info.service_states.items():
                result: str = crash_info.service_results.get(svc, "")
                crashed: bool = state == "failed" or is_crash_result(result)
                is_failed: bool = crash_info.failed_service == svc
                marker: str = "  <--" if is_failed else ""
                label: str = "crashed" if crashed else state
                rows.append(Row(prefix=f"{svc}: {label}{marker}"))

            if crash_info.crash_log:
                self._log_lines = crash_info.crash_log.strip().split("\n")[-_TEXTAREA_LINES:]
                rows.append(Row(prefix="---", separator=True))
                rows.append(Row((Target("", on_show_log),)))
                rows.append(Row(prefix="---", separator=True))
            elif crash_info.failed_service:
                rows.append(Row(prefix=NO_LOG_MESSAGE))
            else:
                rows.append(Row(prefix=""))

        rows.append(
            Row(
                (
                    Target("RESUME", on_resume),
                    Target("RECOVERY", on_recovery),
                )
            )
        )

        super().__init__(
            grid,
            title="pi-Stomp! Crash",
            rows=rows,
            header_icon=Target(ICON_EXIT, on_resume),
        )

    def _textarea_row_index(self) -> int | None:
        if not self._log_lines:
            return None
        for i, row in enumerate(self._rows):
            if row.targets and not row.targets[0].label:
                return i
        return None

    def _row_visual_height(self, row_index: int) -> int:
        if self._textarea_row_index() == row_index:
            return _TEXTAREA_LINES
        return 1

    def _total_visual_height(self) -> int:
        return sum(self._row_visual_height(i) for i in range(len(self._rows)))

    def _content_lines(self) -> int:
        return max(1, self._grid.rows - self._content_top())

    def _scroll_into_view(self) -> None:
        r: int = self._nav[self._sel][0]
        if r < 0:
            return
        content_h: int = self._grid.rows - self._content_top()
        offset = sum(self._row_visual_height(i) for i in range(r))
        rh: int = self._row_visual_height(r)
        if offset < self._scroll:
            self._scroll = offset
        elif offset + rh > self._scroll + content_h:
            self._scroll = offset + rh - content_h

    def handle_event(self, event: InputEvent) -> list[Box]:
        if self._state != "LIST":
            return super().handle_event(event)

        textarea_idx = self._textarea_row_index()
        if textarea_idx is None:
            return super().handle_event(event)

        sel_pos = self._nav[self._sel]
        on_textarea = sel_pos != HEADER and sel_pos[0] == textarea_idx

        if on_textarea and event in (
            InputEvent.TWEAK1_LEFT,
            InputEvent.TWEAK1_RIGHT,
            InputEvent.TWEAK2_LEFT,
            InputEvent.TWEAK2_RIGHT,
        ):
            max_w = max((len(line) for line in self._log_lines), default=0)
            view_w = COLS - 2
            if event in (InputEvent.TWEAK1_LEFT, InputEvent.TWEAK2_LEFT):
                self._hscroll = max(0, self._hscroll - _HSCROLL_STEP)
            else:
                self._hscroll = min(max(0, max_w - view_w), self._hscroll + _HSCROLL_STEP)
            return [Box(0, 0, COLS, self._grid.rows)]

        if on_textarea and event == InputEvent.CLICK:
            self._on_show_log()
            return [Box(0, 0, COLS, self._grid.rows)]

        return super().handle_event(event)

    def _row_visual_y(self, row_index: int) -> int:
        offset = sum(self._row_visual_height(i) for i in range(row_index))
        return self._content_top() + offset - self._scroll

    def _selection_rect(self) -> Box:
        pos = self._nav[self._sel]
        if pos == HEADER:
            return Box(0, 0, COLS, 1)
        r = pos[0]
        y = self._row_visual_y(r)
        h = self._row_visual_height(r)
        top = self._content_top()
        if y + h <= top or y >= self._grid.rows:
            return Box(0, 0, 0, 0)
        if r == self._textarea_row_index():
            return self._textarea_frame(y)
        y = max(top, y)
        return Box(0, y, COLS, h)

    @staticmethod
    def _textarea_frame(y: int) -> Box:
        """Drawn over the separators and the margins, so it hides no log text."""
        return Box(0, y - 1, COLS, _TEXTAREA_LINES + 2)

    def _content_rect(self) -> Box:
        top = self._content_top()
        return Box(0, top, COLS, self._grid.rows - top)

    def _draw_rows(self, canvas: Canvas) -> None:
        top: int = self._content_top()
        bottom: int = self._grid.rows
        sel_pos = self._nav[self._sel]
        textarea_idx = self._textarea_row_index()

        for r in range(len(self._rows)):
            row: Row = self._rows[r]
            y = self._row_visual_y(r)
            rh = self._row_visual_height(r)
            if y + rh <= top or y >= bottom:
                continue

            row_selected: bool = sel_pos[0] == r
            if r == textarea_idx and self._log_lines:
                self._draw_textarea(canvas, y)
                continue

            if row_selected and not row.targets:
                canvas.fill(Box(0, y, COLS, 1), " ", "sel_fg", "sel_bg")

            x: int = 1
            if row.prefix:
                if row_selected and not row.targets:
                    prefix_color: ColorName = "sel_fg"
                else:
                    prefix_color = "disabled" if row.separator else "text"
                canvas.text(Box(x, y, COLS - 1 - x, 1), row.prefix, prefix_color)
                x += len(row.prefix)

            for ti, target in enumerate(row.targets):
                if ti > 0:
                    canvas.text(Box(x, y, len(SEP), 1), SEP, "text_dim")
                    x += len(SEP)
                x = self._draw_target(canvas, target, x, y, selected=sel_pos == (r, ti))

            if row.right:
                rw: int = len(row.right)
                canvas.text(Box(COLS - 1 - rw, y, rw, 1), row.right, row.right_color, h="right")

        if textarea_idx is not None and sel_pos[0] == textarea_idx:
            canvas.frame(self._textarea_frame(self._row_visual_y(textarea_idx)), "warning")

    def _draw_textarea(self, canvas: Canvas, y: int) -> None:
        visible: int = COLS - 2
        for i, line in enumerate(self._log_lines):
            text = line[self._hscroll : self._hscroll + visible]
            canvas.text(Box(1, y + i, visible, 1), text)
