"""Shows ``ps-record-lcd`` what is on the panel.

The recorder listens on a socket; whoever owns the LCD connects and sends whole
BGRA frames, as pi-stomp does. We never touch the socket from the
main loop: a recorder that hangs must not freeze the menu.
"""

from __future__ import annotations

import copy
import logging
import select
import socket
import threading
import time
from pathlib import Path

from pistomp_recovery.ui.grid import COLS, ROWS, Grid
from pistomp_recovery.ui.raster import bgra, rasterise
from pistomp_recovery.ui.widgets.misc import Box

logger = logging.getLogger(__name__)

_POLL_S: float = 1.0


class LcdCapture:
    def __init__(self, socket_path: Path) -> None:
        self._socket_path: Path = socket_path
        self._grid: Grid = Grid()
        self._changed: threading.Event = threading.Event()

    def start(self) -> None:
        try:
            threading.Thread(target=self._run, name="lcd-capture", daemon=True).start()
        except RuntimeError:
            logger.warning("LCD capture is off", exc_info=True)

    def show(self, grid: Grid) -> None:
        """Note what the panel shows. Called from the main loop, so it only copies."""
        shown = copy.copy(grid)
        shown.chars, shown.fg, shown.bg = grid.chars[:], grid.fg[:], grid.bg[:]
        self._grid = shown
        self._changed.set()

    def _run(self) -> None:
        while True:
            try:
                if self._socket_path.exists():
                    self._serve()
            except Exception as e:
                logger.debug("LCD capture: %s", e)
            time.sleep(_POLL_S)

    def _serve(self) -> None:
        """Send a frame now and after each change, until the recorder hangs up."""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as recorder:
            recorder.connect(str(self._socket_path))
            logger.info("LCD capture connected")
            while True:
                self._changed.clear()
                recorder.sendall(rasterise(self._grid, Box(0, 0, COLS, ROWS), bgra))
                while not self._changed.wait(_POLL_S):
                    if _hung_up(recorder):
                        return


def _hung_up(recorder: socket.socket) -> bool:
    """The recorder never writes to us, so there is only something to read at the end."""
    return bool(select.select([recorder], [], [], 0)[0])
