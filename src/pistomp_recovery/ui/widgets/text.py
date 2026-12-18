from __future__ import annotations

from pistomp_recovery.ui.colors import ColorName
from pistomp_recovery.ui.grid import Canvas
from pistomp_recovery.ui.widgets.misc import Box


class ProgressBar:
    """One-line block progress bar with a centered label."""

    def __init__(self, bounds: Box, progress: float = 0.0, label: str = "") -> None:
        self.bounds: Box = bounds
        self.progress: float = progress
        self.label: str = label

    def set_progress(self, progress: float, label: str = "") -> None:
        self.progress = max(0.0, min(1.0, progress))
        if label:
            self.label = label

    def draw(self, canvas: Canvas) -> None:
        r = self.bounds
        canvas.fill(r, "█", "progress_bg", "progress_bg")
        filled: int = round(r.w * self.progress)
        if filled > 0:
            canvas.fill(Box(r.x, r.y, filled, r.h), "█", "progress_fg", "progress_bg")
        if self.label:
            canvas.text(r, self.label, "text", h="center", v="middle")


class StatusLine:
    """Single line of text, used for hints and progress messages."""

    def __init__(self, bounds: Box, text: str = "", color: ColorName = "text_dim") -> None:
        self.bounds: Box = bounds
        self.text: str = text
        self.color: ColorName = color

    def set_text(self, text: str, color: ColorName | None = None) -> None:
        self.text = text
        if color is not None:
            self.color = color

    def draw(self, canvas: Canvas) -> None:
        if self.text:
            canvas.text(self.bounds, self.text, self.color, h="left", v="middle")
