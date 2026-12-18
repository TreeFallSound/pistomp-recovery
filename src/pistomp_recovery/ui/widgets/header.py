from __future__ import annotations

from pistomp_recovery.ui.grid import COLS, Canvas
from pistomp_recovery.ui.widgets.misc import Box

#: Glyphs for the header's top-right action icon.
ICON_BACK: str = "← Back"
ICON_EXIT: str = "♫ Exit"
ICON_CANCEL: str = "Cancel"


class Header:
    """Inverted title bar with a selectable back/exit icon at top-right."""

    def __init__(self, title: str, icon: str) -> None:
        self.title: str = title
        self.icon: str = icon

    def draw(self, canvas: Canvas, icon_selected: bool) -> None:
        canvas.fill(Box(0, 0, COLS, 1), " ", "title_fg", "title_bg")
        canvas.text(Box(1, 0, COLS - 2, 1), self.title, "title_fg")
        icon_w: int = len(self.icon)
        icon_x: int = COLS - 1 - icon_w
        if icon_selected:
            canvas.fill(Box(icon_x - 1, 0, icon_w + 2, 1), " ", "text", "bg")
            canvas.text(Box(icon_x, 0, icon_w, 1), self.icon, "text")
        else:
            canvas.text(Box(icon_x, 0, icon_w, 1), self.icon, "title_fg")
