"""``ps-record-lcd`` sees the panel, and can't disturb it."""

from __future__ import annotations

import shutil
import socket
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image

from pistomp_recovery import lcd_capture
from pistomp_recovery.backends_real import LcdDisplayBackend
from pistomp_recovery.constants import LCD_HEIGHT, LCD_WIDTH
from pistomp_recovery.device import DevicePaths
from pistomp_recovery.ui.grid import COLS, ROWS, Canvas, Grid
from pistomp_recovery.ui.raster import rasterise
from pistomp_recovery.ui.widgets.misc import Box
from tests.conftest import rgb565_to_image

SIZE = (LCD_WIDTH, LCD_HEIGHT)


@pytest.fixture
def paths(monkeypatch: pytest.MonkeyPatch) -> Iterator[DevicePaths]:
    monkeypatch.setattr(lcd_capture, "_POLL_S", 0.02)
    # Not tmp_path: a socket's path must fit in about 100 characters.
    root = Path(tempfile.mkdtemp(dir="/tmp"))
    (root / "tmp").mkdir()
    yield DevicePaths(root)
    shutil.rmtree(root)


def _listen(paths: DevicePaths) -> socket.socket:
    """What ``ps-record-lcd`` does before it waits for a frame."""
    paths.lcd_capture_socket.unlink(missing_ok=True)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.settimeout(5)
    server.bind(str(paths.lcd_capture_socket))
    server.listen(1)
    return server


def _as_rgb565(image: Image.Image) -> bytes:
    """Drops the colour depth that the panel doesn't have."""
    return (np.asarray(image) & np.array((0xF8, 0xFC, 0xF8), np.uint8)).tobytes()


def _frame(conn: socket.socket) -> bytes:
    conn.settimeout(5)
    data = b""
    while len(data) < LCD_WIDTH * LCD_HEIGHT * 4:
        chunk = conn.recv(1 << 20)
        assert chunk, "hung up mid-frame"
        data += chunk
    return _as_rgb565(Image.frombytes("RGB", SIZE, data, "raw", "BGRX"))


def _show(display: LcdDisplayBackend, text: str) -> bytes:
    """Draw ``text`` and return the panel's pixels."""
    Canvas(display.grid).text(Box(0, 0, COLS, 1), text, "warning")
    display.update([Box(0, 0, COLS, 1)])
    return _panel(display.grid)


def _panel(grid: Grid) -> bytes:
    return _as_rgb565(rgb565_to_image(rasterise(grid, Box(0, 0, COLS, ROWS)), SIZE))


def test_recorder_gets_the_screen_then_each_change(paths: DevicePaths) -> None:
    display = LcdDisplayBackend(MagicMock(), paths)
    display.init()
    first = _show(display, "one")
    for _ in range(2):  # a second recording works after the first hangs up
        with _listen(paths) as server, server.accept()[0] as conn:
            assert _frame(conn) == first
            second = _show(display, "two")
            assert _frame(conn) == second
        first = second


def test_recording_outlasts_a_still_screen(paths: DevicePaths) -> None:
    display = LcdDisplayBackend(MagicMock(), paths)
    display.init()
    _show(display, "one")
    with _listen(paths) as server, server.accept()[0] as conn:
        _frame(conn)
        threading.Event().wait(0.5)
        second = _show(display, "two")
        assert _frame(conn) == second


def test_stuck_recorder_does_not_hold_up_the_screen(paths: DevicePaths) -> None:
    lcd = MagicMock()
    display = LcdDisplayBackend(lcd, paths)
    display.init()
    with _listen(paths) as server, server.accept()[0]:
        drawing = threading.Thread(
            target=lambda: [_show(display, str(i)) for i in range(20)], daemon=True
        )
        drawing.start()
        drawing.join(4)
        assert not drawing.is_alive()
    assert lcd.update.call_count == 20


def test_recorder_works_after_a_broken_socket(paths: DevicePaths) -> None:
    _listen(paths).close()  # killed, so its socket refuses connections
    display = LcdDisplayBackend(MagicMock(), paths)
    display.init()
    shown = _show(display, "still here")
    threading.Event().wait(0.1)
    with _listen(paths) as server, server.accept()[0] as conn:
        assert _frame(conn) == shown


def test_screen_works_without_a_capture_thread(
    paths: DevicePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threading.Thread, "start", MagicMock(side_effect=RuntimeError))
    lcd = MagicMock()
    display = LcdDisplayBackend(lcd, paths)
    display.init()
    _show(display, "one")
    lcd.update.assert_called_once()
