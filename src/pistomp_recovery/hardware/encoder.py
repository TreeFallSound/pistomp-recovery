from __future__ import annotations

import logging
import threading

from pistomp_recovery.hardware.gpio import Chip

logger = logging.getLogger(__name__)

NAV_PIN_D: int = 17
NAV_PIN_CLK: int = 4
TWEAK1_PIN_D: int = 12
TWEAK1_PIN_CLK: int = 25


class EncoderInput:
    """Quadrature decoder, the same state machine as pi-stomp's pistomp/encoder.py."""

    def __init__(self, pin_d: int, pin_clk: int) -> None:
        self._pin_d: int = pin_d
        self._pin_clk: int = pin_clk
        self._direction: int = 0
        self._lock: threading.Lock = threading.Lock()
        self._chip: Chip | None = None

        self._prev_next_code: int = 0
        self._store: int = 0

        # 16 possible gray codes. 1=valid, 0=invalid (bounce).
        self._rot_enc_table: list[int] = [
            0, 1, 1, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0, 1, 1, 0,
        ]

    def start(self) -> None:
        try:
            self._chip = Chip()
            self._chip.claim_input(self._pin_d, self._on_edge)
            self._chip.claim_input(self._pin_clk, self._on_edge)
        except Exception:
            logger.exception("No encoder on pins %d and %d", self._pin_d, self._pin_clk)

    def stop(self) -> None:
        self._chip = None

    def _active(self, pin: int) -> bool:
        return self._chip is not None and self._chip.read(pin) == 0

    def _process_gpios(self) -> int:
        # Decode/debounce adapted from
        # https://www.best-microcontroller-projects.com/rotary-encoder.html
        # (same implementation as pi-stomp's Encoder._process_gpios).
        self._prev_next_code <<= 2
        if self._active(self._pin_d):
            self._prev_next_code |= 0x02
        if self._active(self._pin_clk):
            self._prev_next_code |= 0x01
        self._prev_next_code &= 0x0f

        direction = 0
        if self._rot_enc_table[self._prev_next_code]:
            self._store <<= 4
            self._store |= self._prev_next_code
            if (self._store & 0xff) == 0x2b:  # full sequence 13,4,2,11 → clockwise
                direction = 1
            if (self._store & 0xff) == 0x17:  # full sequence 14,8,1,7 → counter-clockwise
                direction = -1
        if direction != 0:
            self._store = self._prev_next_code
        return direction

    def _on_edge(self) -> None:
        d = self._process_gpios()
        if d != 0:
            with self._lock:
                self._direction += d

    def poll(self) -> int:
        with self._lock:
            d: int = self._direction
            self._direction = 0
        return d
