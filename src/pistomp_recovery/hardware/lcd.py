# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
from __future__ import annotations

import logging
import os
import struct
import threading
import time
from typing import Any

from pistomp_recovery.constants import LCD_HEIGHT, LCD_WIDTH
from pistomp_recovery.device import DEVICE, DevicePaths
from pistomp_recovery.hardware.gpio import Chip
from pistomp_recovery.hardware.version import is_v2
from pistomp_recovery.spi_timing import transfer_ms as spi_transfer_ms
from pistomp_recovery.ui.grid import CELL_H, CELL_W, Grid
from pistomp_recovery.ui.raster import rasterise
from pistomp_recovery.ui.widgets.misc import Box, union_rects

logger = logging.getLogger(__name__)


def _read_spidev_bufsiz() -> int:
    try:
        with open("/sys/module/spidev/parameters/bufsiz", "r") as f:
            return int(f.read().strip())
    except Exception:
        return 4096


SPIDEV_BUFSIZ: int = _read_spidev_bufsiz()

DC_PIN: int = 6
CS_PIN: int = 8
RESET_PIN: int = 5

_COLUMN_SET: int = 0x2A
_PAGE_SET: int = 0x2B
_RAM_WRITE: int = 0x2C
_MADCTL: int = 0x36

# adafruit_rgb_display's sequence, minus its portrait MADCTL: that would garble an adopted frame.
_INIT: tuple[tuple[int, bytes], ...] = (
    (0xEF, b"\x03\x80\x02"),
    (0xCF, b"\x00\xc1\x30"),
    (0xED, b"\x64\x03\x12\x81"),
    (0xE8, b"\x85\x00\x78"),
    (0xCB, b"\x39\x2c\x00\x34\x02"),
    (0xF7, b"\x20"),
    (0xEA, b"\x00\x00"),
    (0xC0, b"\x23"),  # Power Control 1
    (0xC1, b"\x10"),  # Power Control 2
    (0xC5, b"\x3e\x28"),  # VCM Control 1
    (0xC7, b"\x86"),  # VCM Control 2
    (0x3A, b"\x55"),  # Pixel format: RGB565
    (0xB1, b"\x00\x18"),  # Frame rate
    (0xB6, b"\x08\x82\x27"),  # Display function control
    (0xF2, b"\x00"),  # 3-gamma off
    (0x26, b"\x01"),  # Gamma curve
    (0x11, b""),  # Sleep out
    (0x29, b""),  # Display on
)

# Gamma 2.0 on both boards' panels, matched by eye.
# The same bytes are LCD_GAMMA in pi-stomp and in lcd-splash.c.
_GAMMA_V2: tuple[tuple[int, bytes], ...] = (
    (0xE0, bytes.fromhex("0f312b0c0e0844f12d0710030e0900")),
    (0xE1, bytes.fromhex("000e140311073bc152080f0c31360f")),
)
_GAMMA_V3: tuple[tuple[int, bytes], ...] = (
    (0xE0, bytes.fromhex("0f312b0c0e0850f1390710030e0900")),
    (0xE1, bytes.fromhex("000e140311072fc146080f0c31360f")),
)


class LcdSpi:
    """ILI9341 driver that sends the same bytes as lcd-splash and pi-stomp."""

    def __init__(
        self, baudrate: int = 80_000_000, flip: bool = True, paths: DevicePaths = DEVICE
    ) -> None:
        self._baudrate: int = baudrate
        self._flip: bool = flip
        self._paths: DevicePaths = paths
        self._chip: Chip | None = None
        self._spi: Any = None
        self._fd: int = -1
        self._lock: threading.Lock = threading.Lock()

    @property
    def width(self) -> int:
        return LCD_WIDTH

    @property
    def height(self) -> int:
        return LCD_HEIGHT

    @property
    def has_system_splash(self) -> bool:
        return self._paths.init_stamp.exists()

    @staticmethod
    def is_v2() -> bool:
        """True if the device is pi-Stomp Core (v2, Pi 3/4)."""
        return is_v2()

    def init(self) -> None:
        import spidev  # type: ignore[import-untyped]

        chip = Chip()
        chip.claim_output(CS_PIN, 1)
        chip.claim_output(DC_PIN, 0)
        self._spi = spidev.SpiDev()
        self._spi.open(0, 0)
        self._spi.mode = 0
        self._spi.max_speed_hz = self._baudrate
        self._fd = self._spi.fileno()
        self._chip = chip

        # Adopt the panel lcd-splash painted; reset only one nobody has initialised.
        needs_reset = not self.has_system_splash
        if needs_reset:
            chip.claim_output(RESET_PIN, 0)
            time.sleep(0.05)
            chip.write(RESET_PIN, 1)
            time.sleep(0.05)
        self._command(_MADCTL, bytes([self._madctl_for(self._flip)]))
        for command, data in _INIT + (_GAMMA_V2 if is_v2(self._paths) else _GAMMA_V3):
            self._command(command, data)
        if needs_reset:
            self._create_stamp()

        logger.info("LCD initialized: %dx%d (flip=%s)", LCD_WIDTH, LCD_HEIGHT, self._flip)

    def _create_stamp(self) -> None:
        try:
            self._paths.init_stamp.touch()
        except OSError:
            pass

    @staticmethod
    def _madctl_for(flip: bool) -> int:
        """``flip`` mirrors both axes, the inverse of pi-stomp's ``LcdIli9341.flip``."""
        return 0xE8 if flip else 0x28

    def _command(self, command: int, data: bytes | memoryview = b"") -> None:
        chip = self._chip
        assert chip is not None
        chip.write(DC_PIN, 0)
        chip.write(CS_PIN, 0)
        try:
            os.write(self._fd, bytes([command]))
            if data:
                chip.write(DC_PIN, 1)
                for i in range(0, len(data), SPIDEV_BUFSIZ):
                    os.write(self._fd, data[i : i + SPIDEV_BUFSIZ])
        finally:
            chip.write(CS_PIN, 1)

    def _block(self, x0: int, y0: int, x1: int, y1: int, data: bytes) -> None:
        self._command(_COLUMN_SET, struct.pack(">HH", x0, x1))
        self._command(_PAGE_SET, struct.pack(">HH", y0, y1))
        self._command(_RAM_WRITE, memoryview(data))

    def update(self, grid: Grid, rects: list[Box] | None = None) -> None:
        """Push the bounding box of ``rects``, in cells; None pushes the whole panel."""
        with self._lock:
            if self._chip is None:
                return

            dirty: Box | None = union_rects(rects) if rects else None
            if dirty is not None and dirty.is_empty():
                return
            if dirty is None:
                dirty = Box(0, 0, grid.cols, grid.rows)
            dirty = dirty.clip(Box(0, 0, grid.cols, grid.rows))
            if dirty is None:
                return

            pixels_bytes: bytes = rasterise(grid, dirty)
            x0, y0 = dirty.x * CELL_W, dirty.y * CELL_H
            x1 = x0 + dirty.w * CELL_W - 1
            y1 = y0 + dirty.h * CELL_H - 1
            self._block(x0, y0, x1, y1, pixels_bytes)

    def cleanup(self) -> None:
        """Release the panel for lcd-splash."""
        with self._lock:
            chip, self._chip = self._chip, None
            if chip is None:
                return
            try:
                # Not RESET_PIN: released, it floats low on a Core and blanks the panel.
                chip.free(CS_PIN)
                chip.free(DC_PIN)
                self._spi.close()
            except Exception:
                logger.warning("Could not release the panel", exc_info=True)

    def transfer_ms(self, rect: Box | None = None) -> float:
        """Estimated milliseconds to push ``rect`` (cell coords; None = full panel)."""
        if rect is None:
            pixels: int = LCD_WIDTH * LCD_HEIGHT
        else:
            pixels = max(0, rect.w) * CELL_W * max(0, rect.h) * CELL_H
        return spi_transfer_ms(pixels, float(self._baudrate))
