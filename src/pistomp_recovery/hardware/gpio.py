# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
"""GPIO lines on lgpio, because Blinka and gpiozero are slow to import."""

from __future__ import annotations

import time
from typing import Any, Callable

# pi-Stomp holds its lines until its process is gone.
_CLAIM_TIMEOUT_SEC: float = 10.0
_CLAIM_RETRY_SEC: float = 0.05


class Chip:
    """The header's gpiochip, which is 4 on a Pi 5 and 0 before it."""

    def __init__(self) -> None:
        import lgpio  # type: ignore[import-untyped]

        self._lg: Any = lgpio
        try:
            self._handle: int = lgpio.gpiochip_open(4)
        except lgpio.error:
            self._handle = lgpio.gpiochip_open(0)

    def _claim(self, claim: Callable[[], object]) -> None:
        deadline = time.monotonic() + _CLAIM_TIMEOUT_SEC
        while True:
            try:
                claim()
                return
            except self._lg.error:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(_CLAIM_RETRY_SEC)

    def claim_output(self, pin: int, level: int) -> None:
        self._claim(lambda: self._lg.gpio_claim_output(self._handle, pin, level))

    def claim_input(self, pin: int, on_edge: Callable[[], None] | None = None) -> None:
        """Claim with the pull-up on; ``on_edge`` runs on lgpio's thread."""
        lg, handle = self._lg, self._handle
        if on_edge is None:
            self._claim(lambda: lg.gpio_claim_input(handle, pin, lg.SET_PULL_UP))
            return
        self._claim(lambda: lg.gpio_claim_alert(handle, pin, lg.BOTH_EDGES, lg.SET_PULL_UP))

        def _callback(chip: int, pin: int, level: int, tick: int) -> None:
            on_edge()

        lg.callback(handle, pin, lg.BOTH_EDGES, _callback)

    def read(self, pin: int) -> int:
        return self._lg.gpio_read(self._handle, pin)

    def write(self, pin: int, level: int) -> None:
        self._lg.gpio_write(self._handle, pin, level)

    def free(self, pin: int) -> None:
        self._lg.gpio_free(self._handle, pin)
