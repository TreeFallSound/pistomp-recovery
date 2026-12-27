"""Widget snapshot tests for pistomp-recovery.

Each test draws a widget arrangement onto a cell grid and asserts its text
and its PNG snapshot. Run with --snapshot-update to regenerate.
"""

from __future__ import annotations

from typing import Callable

import pytest

from pistomp_recovery.ui.colors import ColorName
from pistomp_recovery.ui.grid import COLS, ROWS, Canvas
from pistomp_recovery.ui.widgets.confirm_dialog import ConfirmDialog
from pistomp_recovery.ui.widgets.header import ICON_BACK, ICON_EXIT, Header
from pistomp_recovery.ui.widgets.misc import Box
from pistomp_recovery.ui.widgets.text import ProgressBar, StatusLine
from tests.conftest import FakeDisplayBackend, screen_text


@pytest.fixture
def canvas(fake_lcd: FakeDisplayBackend) -> Canvas:
    return Canvas(fake_lcd.grid)


@pytest.fixture
def fake_lcd_fixture(fake_lcd: FakeDisplayBackend) -> FakeDisplayBackend:
    return fake_lcd


class TestHeader:
    def test_exit_icon_unselected(
        self, canvas: Canvas, fake_lcd: FakeDisplayBackend, snapshot: Callable[..., None]
    ) -> None:
        canvas.fill(Box(0, 0, COLS, ROWS))
        Header("Recovery and Updates", ICON_EXIT).draw(canvas, icon_selected=False)
        fake_lcd.update(None)
        assert screen_text(canvas.grid) == "Recovery and Updates ♫ Exit"
        snapshot()

    def test_back_icon_selected(
        self, canvas: Canvas, fake_lcd: FakeDisplayBackend, snapshot: Callable[..., None]
    ) -> None:
        canvas.fill(Box(0, 0, COLS, ROWS))
        Header("Pedalboards", ICON_BACK).draw(canvas, icon_selected=True)
        fake_lcd.update(None)
        assert screen_text(canvas.grid) == "Pedalboards ← Back"
        snapshot()


class TestProgressBar:
    def test_empty_progress(
        self, canvas: Canvas, fake_lcd: FakeDisplayBackend, snapshot: Callable[..., None]
    ) -> None:
        canvas.fill(Box(0, 0, COLS, ROWS))
        ProgressBar(Box(2, 7, COLS - 4, 1)).draw(canvas)
        fake_lcd.update(None)
        snapshot()

    def test_half_progress(
        self, canvas: Canvas, fake_lcd: FakeDisplayBackend, snapshot: Callable[..., None]
    ) -> None:
        canvas.fill(Box(0, 0, COLS, ROWS))
        ProgressBar(Box(2, 7, COLS - 4, 1), progress=0.5, label="Installing...").draw(canvas)
        fake_lcd.update(None)
        assert "Installing..." in screen_text(canvas.grid)
        snapshot()

    def test_full_progress(
        self, canvas: Canvas, fake_lcd: FakeDisplayBackend, snapshot: Callable[..., None]
    ) -> None:
        canvas.fill(Box(0, 0, COLS, ROWS))
        ProgressBar(Box(2, 7, COLS - 4, 1), progress=1.0, label="Complete").draw(canvas)
        fake_lcd.update(None)
        assert "Complete" in screen_text(canvas.grid)
        snapshot()


class TestStatusLine:
    def test_status_text(
        self, canvas: Canvas, fake_lcd: FakeDisplayBackend, snapshot: Callable[..., None]
    ) -> None:
        canvas.fill(Box(0, 0, COLS, ROWS))
        StatusLine(Box(1, ROWS - 1, COLS - 2, 1), text="3 updates available").draw(canvas)
        fake_lcd.update(None)
        assert screen_text(canvas.grid) == "3 updates available"
        snapshot()

    def test_error_status(
        self, canvas: Canvas, fake_lcd: FakeDisplayBackend, snapshot: Callable[..., None]
    ) -> None:
        color: ColorName = "error"
        canvas.fill(Box(0, 0, COLS, ROWS))
        StatusLine(Box(1, ROWS - 1, COLS - 2, 1), text="Download failed", color=color).draw(canvas)
        fake_lcd.update(None)
        assert screen_text(canvas.grid) == "Download failed"
        snapshot()


class TestConfirmDialog:
    def test_short_name(
        self, canvas: Canvas, fake_lcd: FakeDisplayBackend, snapshot: Callable[..., None]
    ) -> None:
        canvas.fill(Box(0, 0, COLS, ROWS))
        ConfirmDialog("Reset jackdrc\nto factory?", lambda: None, lambda: None).draw(canvas)
        fake_lcd.update(None)
        assert screen_text(canvas.grid) == "Reset jackdrc to factory? No Yes"
        snapshot()

    def test_long_name_wraps(
        self, canvas: Canvas, fake_lcd: FakeDisplayBackend, snapshot: Callable[..., None]
    ) -> None:
        canvas.fill(Box(0, 0, COLS, ROWS))
        ConfirmDialog(
            "Rollback My-Very-Long-Pedalboard-Name\n to last stamp?",
            lambda: None,
            lambda: None,
        ).draw(canvas)
        fake_lcd.update(None)
        assert screen_text(canvas.grid) == (
            "Rollback My-Very-Long-Pedalboard-Name to last stamp? No Yes"
        )
        snapshot()
