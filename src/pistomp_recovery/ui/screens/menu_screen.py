from __future__ import annotations

from typing import Callable

from pistomp_recovery.items import Row, Target
from pistomp_recovery.ui.colors import ColorName
from pistomp_recovery.ui.grid import COLS, ROWS, Canvas, Grid
from pistomp_recovery.ui.screens import Screen
from pistomp_recovery.ui.widgets.confirm_dialog import ConfirmDialog
from pistomp_recovery.ui.widgets.header import ICON_CANCEL, Header
from pistomp_recovery.ui.widgets.misc import Box, InputEvent
from pistomp_recovery.ui.widgets.text import ProgressBar, StatusLine

SEP: str = " | "
_HSCROLL_STEP: int = 5  # columns

# Navigation position: (row index, target index). The header icon is (-1, 0).
NavPos = tuple[int, int]
HEADER: NavPos = (-1, 0)


class MenuScreen(Screen):
    """Universal screen: a header bar plus a list of :class:`Row` reticules.

    Encoder rotation walks every enabled :class:`Target` in reading order
    (header icon first, then rows top-to-bottom, left-to-right); click
    activates the selected target. Destructive targets pop a confirm modal.
    """

    def __init__(
        self,
        grid: Grid,
        title: str,
        rows: list[Row],
        header_icon: Target,
        *,
        mode: str = "",
        domain: str = "",
        reload_callback: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(grid)
        self._title: str = title
        self._rows: list[Row] = rows
        self._header_target: Target = header_icon
        self._header: Header = Header(title, header_icon.label)
        self._state: str = "LIST"
        self._confirm_dialog: ConfirmDialog | None = None
        self._scroll: int = 0
        self._status_text: str = ""
        self._progress_title: str = ""
        self._mode: str = mode
        self._domain: str = domain
        self._reload_callback: Callable[[], None] | None = reload_callback
        self._progress_hint: str = ""
        self._on_cancel: Callable[[], None] | None = None
        self._progress_bar: ProgressBar = ProgressBar(Box(2, 7, COLS - 4, 1))
        self._status: StatusLine = StatusLine(Box(1, ROWS - 1, COLS - 2, 1))
        self._nav: list[NavPos] = []
        self._sel: int = 0
        self._hscroll: int = 0
        self._build_nav()

        # TAIL state fields.
        self._tail_lines: list[str] = []
        self._tail_scroll: int = 0
        self._tail_cancel: Callable[[], None] | None = None
        self._tail_on_header: bool = True
        self._saved_header_target: Target | None = None
        self._saved_header_icon: str = ""

    # -- structure ----------------------------------------------------------

    def set_rows(self, rows: list[Row]) -> None:
        self._rows = rows
        self._scroll = 0
        if self._state == "LIST":
            self._build_nav()

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def domain(self) -> str:
        return self._domain

    def reload(self) -> None:
        if self._reload_callback is not None:
            self._reload_callback()

    def _build_nav(self) -> None:
        nav: list[NavPos] = [HEADER]
        for r, row in enumerate(self._rows):
            if row.targets:
                for ti, target in enumerate(row.targets):
                    if target.enabled:
                        nav.append((r, ti))
            elif row.selectable and not row.continues:
                nav.append((r, -1))
        self._nav = nav
        self._sel = 0
        for i, pos in enumerate(nav):
            if pos != HEADER and pos[1] >= 0:
                self._sel = i
                break
        self._scroll_into_view()

    def _target_at(self, pos: NavPos) -> Target | None:
        if pos == HEADER:
            return self._header_target
        r, ti = pos
        if ti < 0:
            return None
        return self._rows[r].targets[ti]

    # -- progress -----------------------------------------------------------

    def set_progress(
        self,
        title: str,
        progress: float,
        status: str,
        *,
        on_cancel: Callable[[], None] | None = None,
        hint: str = "",
    ) -> None:
        """Show a running step, with Cancel focused if it has ``on_cancel``.

        A click does nothing in a step without one, so that a late click on
        Cancel can't land on something else.
        """
        self._progress_title = title
        self._progress_bar.set_progress(progress)
        self._status_text = status
        self._on_cancel = on_cancel
        self._progress_hint = hint
        self._state = "PROGRESS"

    def show_result(self, title: str, status: str = "", action: Target | None = None) -> None:
        """End the progress screen with a popup. OK reloads the menu.

        ``action`` adds a second button, which leaves the popup open.
        """
        text = f"{title}\n{status}" if status else title
        self._status_text = ""
        if action is None:
            self._confirm_dialog = ConfirmDialog(text, self._dismiss_result, None)
        else:
            self._confirm_dialog = ConfirmDialog(
                text, action.on_select, self._dismiss_result, labels=("OK", action.label)
            )
        self._state = "CONFIRM"

    def _dismiss_result(self) -> None:
        self._confirm_dialog = None
        self.reload()
        self.clear_progress()

    def clear_progress(self) -> None:
        self._state = "LIST"
        self._status_text = ""
        self._build_nav()

    def set_status(self, text: str) -> None:
        self._status_text = text

    # -- tail (streaming output) --------------------------------------------

    def set_tail(self, title: str, cancel_callback: Callable[[], None]) -> None:
        self._saved_header_target = self._header_target
        self._saved_header_icon = self._header.icon
        self._header_target = Target("Cancel", cancel_callback)
        self._header.icon = "Cancel"
        self._header.title = title
        self._state = "TAIL"
        self._tail_lines = []
        self._tail_scroll = 0
        self._tail_cancel = cancel_callback
        self._tail_on_header = True

    def append_tail(self, line: str) -> None:
        self._tail_lines.append(line)
        self._tail_scroll = max(0, len(self._tail_lines) - self._content_lines())

    def clear_tail(self) -> None:
        if self._saved_header_target is not None:
            self._header_target = self._saved_header_target
            self._header.icon = self._saved_header_icon
            self._saved_header_target = None
            self._saved_header_icon = ""
        self._state = "LIST"
        self._tail_lines = []
        self._tail_cancel = None
        self._build_nav()

    # -- geometry -----------------------------------------------------------

    def _content_top(self) -> int:
        return 1

    def _content_lines(self) -> int:
        return max(1, ROWS - self._content_top() - 1)

    def _scroll_into_view(self) -> None:
        r: int = self._nav[self._sel][0]
        if r < 0:
            return
        lines: int = self._content_lines()
        last: int = self._block_end(r) - 1
        # Headings can't be selected, so bring them in with the row below them.
        first: int = r
        while first > 0 and last - first < lines - 1 and self._is_heading(first - 1):
            first -= 1
        if first < self._scroll:
            self._scroll = first
        elif last >= self._scroll + lines:
            self._scroll = last - lines + 1

    def _is_heading(self, r: int) -> bool:
        row = self._rows[r]
        return not row.targets and not row.selectable

    def _block_end(self, r: int) -> int:
        """The row after the last one that belongs to the stop at row ``r``."""
        end = r + 1
        while end < len(self._rows) and self._rows[end].continues:
            end += 1
        return end

    # -- input --------------------------------------------------------------

    def handle_event(self, event: InputEvent) -> list[Box]:
        if self._state == "TAIL":
            return self._handle_tail_event(event)
        if self._state == "PROGRESS":
            if event == InputEvent.CLICK and self._on_cancel is not None:
                on_cancel, self._on_cancel = self._on_cancel, None
                self._progress_title = "Cancelling"
                on_cancel()
            return [Box(0, 0, COLS, ROWS)]
        if self._state == "CONFIRM":
            if self._confirm_dialog is not None:
                self._confirm_dialog.handle_event(event)
            return [Box(0, 0, COLS, ROWS)]

        sel_pos = self._nav[self._sel]
        on_text_row = sel_pos != HEADER and sel_pos[1] < 0

        if on_text_row and event in (
            InputEvent.TWEAK1_LEFT,
            InputEvent.TWEAK1_RIGHT,
            InputEvent.TWEAK2_LEFT,
            InputEvent.TWEAK2_RIGHT,
        ):
            max_w = max((len(row.prefix) for row in self._rows if row.selectable), default=0)
            view_w = COLS - 2
            if event in (InputEvent.TWEAK1_LEFT, InputEvent.TWEAK2_LEFT):
                self._hscroll = max(0, self._hscroll - _HSCROLL_STEP)
            else:
                self._hscroll = min(max(0, max_w - view_w), self._hscroll + _HSCROLL_STEP)
            return [Box(0, 0, COLS, ROWS)]

        if event in (InputEvent.LEFT, InputEvent.RIGHT):
            old_rect = self._selection_rect()
            old_scroll = self._scroll
            step = -1 if event == InputEvent.LEFT else 1
            self._sel = (self._sel + step) % len(self._nav)
            self._hscroll = 0
            self._scroll_into_view()
            if self._scroll != old_scroll:
                return [self._content_rect()]
            return [old_rect, self._selection_rect()]
        if event == InputEvent.CLICK:
            self._activate()
            return [Box(0, 0, COLS, ROWS)]
        return []

    def _handle_tail_event(self, event: InputEvent) -> list[Box]:
        if event == InputEvent.LEFT:
            if self._tail_on_header:
                self._tail_on_header = False
                self._tail_scroll = max(0, len(self._tail_lines) - 1)
            elif self._tail_scroll > 0:
                self._tail_scroll -= 1
            else:
                self._tail_on_header = True
            return [Box(0, 0, COLS, ROWS)]
        if event == InputEvent.RIGHT:
            if self._tail_on_header:
                self._tail_on_header = False
                self._tail_scroll = 0
            else:
                max_scroll: int = max(0, len(self._tail_lines) - self._content_lines())
                if self._tail_scroll < max_scroll:
                    self._tail_scroll += 1
                else:
                    self._tail_on_header = True
            return [Box(0, 0, COLS, ROWS)]
        if event == InputEvent.CLICK and self._tail_on_header:
            if self._tail_cancel is not None:
                self._tail_cancel()
            return [Box(0, 0, COLS, ROWS)]
        return []

    def _selection_rect(self) -> Box:
        pos: NavPos = self._nav[self._sel]
        if pos == HEADER:
            return Box(0, 0, COLS, 1)
        r: int = pos[0]
        y: int = self._content_top() + (r - self._scroll)
        visible = Box(0, y, COLS, self._block_end(r) - r).clip(self._content_rect())
        return visible if visible is not None else Box(0, 0, 0, 0)

    def _content_rect(self) -> Box:
        return Box(0, self._content_top(), COLS, self._content_lines())

    def _activate(self) -> None:
        target: Target | None = self._target_at(self._nav[self._sel])
        if target is None:
            return
        if target.info is not None:
            self._open_info(target, target.info)
        elif target.confirm is not None:
            self._open_confirm(target, target.confirm)
        else:
            target.on_select()

    def _open_confirm(self, target: Target, text: str) -> None:
        self._state = "CONFIRM"
        self._confirm_dialog = ConfirmDialog(
            text, lambda: self._do_confirm(target), self.close_dialog
        )

    def _open_info(self, target: Target, text: str) -> None:
        self._state = "CONFIRM"
        self._confirm_dialog = ConfirmDialog(text, lambda: self._do_confirm(target), None)

    def open_busy(self, text: str) -> None:
        """Show ``text`` in a popup that stays until :meth:`close_dialog` or
        :meth:`open_notice`, ignoring input."""
        self._confirm_dialog = ConfirmDialog(text, None, None)
        self._state = "CONFIRM"

    def open_notice(self, text: str, action: Target | None = None) -> None:
        """Show ``text`` in a popup with OK and, if given, a button for ``action``."""
        if action is None:
            self._confirm_dialog = ConfirmDialog(text, self.close_dialog, None)
        else:
            self._confirm_dialog = ConfirmDialog(
                text,
                lambda: self._do_confirm(action),
                self.close_dialog,
                labels=("OK", action.label),
            )
        self._state = "CONFIRM"

    def _do_confirm(self, target: Target) -> None:
        self._state = "LIST"
        self._confirm_dialog = None
        target.on_select()

    def close_dialog(self) -> None:
        self._state = "LIST"
        self._confirm_dialog = None

    # -- drawing ------------------------------------------------------------

    def draw(self, clip: Box | None = None) -> None:
        canvas: Canvas | None = Canvas(self._grid).clip_to(
            clip if clip is not None else Box(0, 0, COLS, ROWS)
        )
        if canvas is None:
            return
        canvas.fill(Box(0, 0, COLS, ROWS), " ", "text", "bg")

        if self._state == "TAIL":
            self._draw_tail(canvas)
            return

        if self._state == "PROGRESS":
            self._draw_progress(canvas)
            return

        self._header.draw(canvas, icon_selected=self._sel == 0)
        self._draw_rows(canvas)
        if self._status_text:
            self._status.set_text(self._status_text)
            self._status.draw(canvas)

        if self._state == "CONFIRM" and self._confirm_dialog is not None:
            self._confirm_dialog.draw(canvas)

    def _draw_progress(self, canvas: Canvas) -> None:
        canvas.text(Box(0, 3, COLS, 1), self._progress_title, "text", h="center")
        canvas.text(Box(0, 5, COLS, 1), self._status_text, "text_dim", h="center")
        self._progress_bar.draw(canvas)
        if self._on_cancel is not None:
            button = Box((COLS - len(ICON_CANCEL)) // 2 - 1, 11, len(ICON_CANCEL) + 2, 1)
            canvas.fill(button, " ", "sel_fg", "sel_bg")
            canvas.text(button, ICON_CANCEL, "sel_fg", h="center")
        elif self._progress_hint:
            canvas.text(Box(0, 11, COLS, 1), self._progress_hint, "warning", h="center")

    def _draw_tail(self, canvas: Canvas) -> None:
        self._header.draw(canvas, icon_selected=self._tail_on_header)
        top: int = self._content_top()
        lines: int = self._content_lines()
        end: int = min(self._tail_scroll + lines, len(self._tail_lines))
        for i in range(self._tail_scroll, end):
            y: int = top + (i - self._tail_scroll)
            selected: bool = i == self._tail_scroll and not self._tail_on_header
            if selected:
                canvas.fill(Box(0, y, COLS - 1, 1), " ", "sel_fg", "sel_bg")
                fg: ColorName = "sel_fg"
            else:
                fg = "text"
            canvas.text(Box(1, y, COLS - 2, 1), self._tail_lines[i], fg)
        canvas.scrollbar(
            Box(COLS - 1, top, 1, lines), len(self._tail_lines), lines, self._tail_scroll
        )

    def _draw_rows(self, canvas: Canvas) -> None:
        top: int = self._content_top()
        lines: int = self._content_lines()
        end: int = min(self._scroll + lines, len(self._rows))
        sel_pos: NavPos = self._nav[self._sel]
        sel_end: int = self._block_end(sel_pos[0]) if sel_pos != HEADER else 0

        for r in range(self._scroll, end):
            row: Row = self._rows[r]
            y: int = top + (r - self._scroll)
            row_selected: bool = sel_pos[0] <= r < sel_end

            if row_selected and not row.targets:
                canvas.fill(Box(0, y, COLS, 1), " ", "sel_fg", "sel_bg")

            x: int = 1
            if row.prefix:
                if row_selected and not row.targets:
                    prefix_color: ColorName = "sel_fg"
                else:
                    prefix_color = "disabled" if row.separator else row.prefix_color
                if row.selectable:
                    text = row.prefix[self._hscroll : self._hscroll + COLS - 2]
                    canvas.text(Box(1, y, COLS - 2, 1), text, prefix_color)
                    x = min(COLS, 1 + len(row.prefix))
                else:
                    canvas.text(Box(x, y, COLS - 1 - x, 1), row.prefix, prefix_color)

            for ti, target in enumerate(row.targets):
                if ti > 0:
                    canvas.text(Box(x, y, 4, 1), SEP, "text_dim")
                    x += len(SEP)
                x = self._draw_target(canvas, target, x, y, selected=sel_pos == (r, ti))

            if row.spans:
                x = COLS - 1 - sum(len(text) for text, _ in row.spans) if row.prefix else 1
                for text, color in row.spans:
                    canvas.text(Box(x, y, len(text), 1), text, color)
                    x += len(text)

            if row.right and not row.selectable:
                rw: int = len(row.right)
                canvas.text(Box(COLS - 1 - rw, y, rw, 1), row.right, row.right_color, h="right")

        canvas.scrollbar(Box(COLS - 1, top, 1, lines), len(self._rows), lines, self._scroll)

    @staticmethod
    def _draw_target(canvas: Canvas, target: Target, x: int, y: int, selected: bool) -> int:
        w: int = len(target.label)
        if selected:
            canvas.fill(Box(x - 1, y, w + 2, 1), " ", "sel_fg", "sel_bg")
            color: ColorName = "sel_fg"
        else:
            color = "text" if target.enabled else "disabled"
        canvas.text(Box(x, y, w, 1), target.label, color)
        return x + w
