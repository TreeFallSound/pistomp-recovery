from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

from pistomp_recovery.device import DevicePaths
from pistomp_recovery.hardware import lcd
from pistomp_recovery.hardware.encoder import EncoderInput
from pistomp_recovery.ui.grid import Grid
from pistomp_recovery.ui.widgets.misc import Box

SPI_FD = 99


class FakeLgpio(ModuleType):
    SET_PULL_UP = 1
    BOTH_EDGES = 3

    class error(Exception):
        pass

    def __init__(self) -> None:
        super().__init__("lgpio")
        self.busy_claims: int = 0
        self.levels: dict[int, int] = {}
        self.edges: dict[int, Callable[..., None]] = {}

    def gpiochip_open(self, chip: int) -> int:
        return chip

    def gpio_claim_output(self, handle: int, pin: int, level: int) -> None:
        if self.busy_claims:
            self.busy_claims -= 1
            raise self.error("GPIO busy")
        self.levels[pin] = level

    def gpio_claim_alert(self, handle: int, pin: int, edges: int, flags: int) -> None:
        self.levels[pin] = 1

    def gpio_free(self, handle: int, pin: int) -> None:
        del self.levels[pin]

    def gpio_read(self, handle: int, pin: int) -> int:
        return self.levels[pin]

    def gpio_write(self, handle: int, pin: int, level: int) -> None:
        self.levels[pin] = level

    def callback(self, handle: int, pin: int, edges: int, fn: Callable[..., None]) -> None:
        self.edges[pin] = fn

    def drive(self, pin: int, level: int) -> None:
        self.levels[pin] = level
        self.edges[pin](0, pin, level, 0)


class FakeSpiDev:
    def open(self, bus: int, device: int) -> None: ...

    def fileno(self) -> int:
        return SPI_FD

    def close(self) -> None: ...


@pytest.fixture
def lg(monkeypatch: pytest.MonkeyPatch) -> FakeLgpio:
    fake = FakeLgpio()
    monkeypatch.setitem(sys.modules, "lgpio", fake)
    return fake


@pytest.fixture
def sent(lg: FakeLgpio, monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, bytes]]:
    """Every SPI write, as (D/C level, bytes)."""
    writes: list[tuple[int, bytes]] = []
    spidev = ModuleType("spidev")
    setattr(spidev, "SpiDev", FakeSpiDev)
    monkeypatch.setitem(sys.modules, "spidev", spidev)
    real_write = os.write

    def _write(fd: int, data: bytes) -> int:
        if fd != SPI_FD:
            return real_write(fd, data)
        assert lg.levels[lcd.CS_PIN] == 0
        writes.append((lg.levels[lcd.DC_PIN], bytes(data)))
        return len(data)

    monkeypatch.setattr(os, "write", _write)
    return writes


def _panel(root: Path, *, initialised: bool, flip: bool = True) -> lcd.LcdSpi:
    paths = DevicePaths(root)
    paths.init_stamp.parent.mkdir()
    if initialised:
        paths.init_stamp.touch()
    panel = lcd.LcdSpi(flip=flip, paths=paths)
    panel.init()
    return panel


@pytest.mark.parametrize(("flip", "madctl"), [(True, b"\xe8"), (False, b"\x28")])
def test_adopted_panel_is_not_reset_or_shown_in_portrait(
    tmp_path: Path, lg: FakeLgpio, sent: list[tuple[int, bytes]], flip: bool, madctl: bytes
) -> None:
    lg.busy_claims = 2
    _panel(tmp_path, initialised=True, flip=flip)
    assert lcd.RESET_PIN not in lg.levels
    assert [sent[i + 1] for i, w in enumerate(sent) if w == (0, b"\x36")] == [(1, madctl)]


def test_update_writes_only_the_dirty_window(
    tmp_path: Path, sent: list[tuple[int, bytes]]
) -> None:
    panel = _panel(tmp_path, initialised=True)
    sent.clear()
    panel.update(Grid(), [Box(1, 2, 3, 4)])
    assert sent[:5] == [
        (0, b"\x2a"),
        (1, bytes([0, 8, 0, 31])),
        (0, b"\x2b"),
        (1, bytes([0, 32, 0, 95])),
        (0, b"\x2c"),
    ]
    assert sum(len(data) for _, data in sent[5:]) == 24 * 64 * 2


def test_cleanup_frees_the_panel_but_holds_reset(
    tmp_path: Path, lg: FakeLgpio, sent: list[tuple[int, bytes]]
) -> None:
    _panel(tmp_path, initialised=False).cleanup()
    assert lg.levels == {lcd.RESET_PIN: 1}


@pytest.mark.parametrize(("first", "second", "sign"), [(17, 4, 1), (4, 17, -1)])
def test_encoder_direction(lg: FakeLgpio, first: int, second: int, sign: int) -> None:
    encoder = EncoderInput(pin_d=17, pin_clk=4)
    encoder.start()
    for pin, level in ((first, 0), (second, 0), (first, 1), (second, 1)):
        lg.drive(pin, level)
    assert encoder.poll() == sign
