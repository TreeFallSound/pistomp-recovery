from __future__ import annotations

from typing import Callable

from pistomp_recovery.ui.colors import ColorName
from pistomp_recovery.ui.grid import COLS, ROWS, Canvas
from pistomp_recovery.ui.widgets.misc import Box, InputEvent

_AIM_COLS: int = 27
_MAX_COLS: int = 38
_MIN_COLS: int = 20


class ConfirmDialog:
    """Modal DOS-style dialog: opaque double-line box with a drop shadow.

    Text is word-wrapped in columns; the box grows to fit the longest line up
    to ``_MAX_COLS``. The focused button is reverse video; the first is the one
    that cancels. ``labels`` renames the two buttons. With
    ``on_cancel=None`` it shows a single OK button; with ``on_confirm=None`` too,
    no button, and only its owner can close it. Intercepts all input until
    dismissed.
    """

    def __init__(
        self,
        title: str,
        on_confirm: Callable[[], object] | None,
        on_cancel: Callable[[], None] | None,
        labels: tuple[str, str] = ("No", "Yes"),
    ) -> None:
        self._title: str = title
        self._on_confirm: Callable[[], object] | None = on_confirm
        self._on_cancel: Callable[[], None] | None = on_cancel
        self._labels: tuple[str, str] = labels
        self._confirmed: bool = False
        self._lines: list[str] = []
        self._width: int = _AIM_COLS
        self._wrap()

    def _wrap(self) -> None:
        inner: int = _AIM_COLS - 4
        lines: list[str] = []
        for paragraph in self._title.split("\n"):
            words = paragraph.split(" ")
            line: list[str] = []
            for word in words:
                if line and sum(len(w) for w in line) + len(line) + len(word) > inner:
                    lines.append(" ".join(line))
                    line = [word]
                else:
                    line.append(word)
            lines.append(" ".join(line))
        self._lines = lines or [""]
        longest: int = max(len(line) for line in self._lines)
        self._width = max(_MIN_COLS, min(_MAX_COLS, max(_AIM_COLS, longest + 4)))

    def _rect(self) -> Box:
        h: int = len(self._lines) + (2 if self._on_confirm is None else 4)
        return Box((COLS - self._width) // 2, (ROWS - h) // 2, self._width, h)

    def handle_event(self, event: InputEvent) -> bool:
        if self._on_confirm is None:
            return False
        if self._on_cancel is None:
            if event == InputEvent.CLICK:
                self._on_confirm()
                return True
            return False
        if event in (InputEvent.LEFT, InputEvent.RIGHT):
            self._confirmed = not self._confirmed
            return True
        if event == InputEvent.CLICK:
            if self._confirmed:
                self._on_confirm()
            else:
                self._on_cancel()
            return True
        return False

    def draw(self, canvas: Canvas) -> None:
        r = self._rect()
        canvas.shadow(r)
        canvas.fill(r, " ", "text", "bg")
        canvas.frame(r, "text", "bg", style="double")

        body = Box(r.x + 2, r.y + 1, r.w - 4, len(self._lines))
        for i, line in enumerate(self._lines):
            canvas.text(Box(body.x, body.y + i, body.w, 1), line, "text", h="center")

        if self._on_confirm is None:
            return
        btn_y = r.bottom - 2
        if self._on_cancel is None:
            self._draw_button(canvas, r, "OK", COLS // 2, btn_y, True)
        else:
            no, yes = self._labels
            self._draw_button(canvas, r, no, r.x + r.w // 4, btn_y, not self._confirmed)
            self._draw_button(canvas, r, yes, r.x + 3 * r.w // 4, btn_y, self._confirmed)

    @staticmethod
    def _draw_button(
        canvas: Canvas, box: Box, label: str, cx: int, y: int, selected: bool
    ) -> None:
        button = Box(cx - len(label) // 2 - 1, y, len(label) + 2, 1)
        if button.x < box.x + 1:
            button = Box(box.x + 1, y, button.w, 1)
        elif button.right > box.right - 1:
            button = Box(box.right - 1 - button.w, y, button.w, 1)
        fg: ColorName = "sel_fg" if selected else "text"
        bg: ColorName = "sel_bg" if selected else "bg"
        canvas.fill(button, " ", fg, bg)
        canvas.text(button, label, fg, h="center")
