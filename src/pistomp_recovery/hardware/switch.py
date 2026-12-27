# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportOptionalMemberAccess=false, reportAttributeAccessIssue=false, reportUnknownArgumentType=false
from __future__ import annotations

import logging
import time
from typing import Protocol

from pistomp_recovery.hardware.gpio import Chip

logger = logging.getLogger(__name__)


class Switch(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...
    def poll(self) -> int: ...

NAV_SWITCH_ADC_CHAN: int = 4
THRESHOLD: int = 800
LONG_PRESS_SEC: float = 0.5

# pi-Stomp Core (v2) wires the nav encoder's push switch straight to this BCM
# GPIO pin (see ../pi-stomp pistomp/pistompcore.py's `EncoderController(...,
# sw_pin=1)` -> gpioswitch.GpioSwitch(1, ...)) rather than through the MCP3008
# ADC used on v3/Tre. It is not routed through the footswitch debounce chip.
NAV_SWITCH_GPIO_PIN: int = 1


class AdcSwitch:
    def __init__(self, adc_channel: int = NAV_SWITCH_ADC_CHAN) -> None:
        self._adc_channel: int = adc_channel
        self._spi: object | None = None
        self._pressed: bool = False
        self._press_start: float = 0.0
        self._long_fired: bool = False
        self._click_pending: bool = False

    def start(self) -> None:
        try:
            import spidev  # type: ignore[import-untyped]
            self._spi = spidev.SpiDev()
            # MCP3008 ADC is on bus 0, CE1 (CE0 is the LCD). Matches pi-stomp's
            # hardware.init_spi() — reading CE0 here would talk to the display.
            self._spi.open(0, 1)
            self._spi.max_speed_hz = 1_000_000
        except ImportError:
            logger.warning("spidev not available, ADC switch disabled")
        logger.info("ADC switch started on channel %d", self._adc_channel)

    def stop(self) -> None:
        if self._spi is not None and hasattr(self._spi, "close"):
            self._spi.close()  # type: ignore[union-attr]

    def _read_adc(self) -> int:
        if self._spi is None:
            return 1023
        adc = self._spi.xfer2([1, (8 + self._adc_channel) << 4, 0])  # type: ignore[union-attr]
        return ((adc[1] & 3) << 8) + adc[2]

    def poll(self) -> int:
        value: int = self._read_adc()
        now: float = time.monotonic()

        if value <= THRESHOLD:
            if not self._pressed:
                self._pressed = True
                self._press_start = now
                self._long_fired = False
            elif not self._long_fired and now - self._press_start >= LONG_PRESS_SEC:
                self._long_fired = True
                self._pressed = False
                return -1  # long press
        else:
            if self._pressed and not self._long_fired:
                self._pressed = False
                return 1  # short click
            self._pressed = False

        return 0


class GpioSwitch:
    """v2/Core nav button, polled slower than its contacts bounce."""

    def __init__(self, pin: int = NAV_SWITCH_GPIO_PIN) -> None:
        self._pin: int = pin
        self._chip: Chip | None = None
        self._pressed: bool = False
        self._press_start: float = 0.0
        self._long_fired: bool = False

    def start(self) -> None:
        try:
            chip = Chip()
            chip.claim_input(self._pin)
            self._chip = chip
        except Exception:
            logger.exception("No switch on pin %d", self._pin)

    def stop(self) -> None:
        self._chip = None

    def poll(self) -> int:
        if self._chip is None:
            return 0
        is_pressed: bool = self._chip.read(self._pin) == 0
        now: float = time.monotonic()

        if is_pressed:
            if not self._pressed:
                self._pressed = True
                self._press_start = now
                self._long_fired = False
            elif not self._long_fired and now - self._press_start >= LONG_PRESS_SEC:
                self._long_fired = True
                self._pressed = False
                return -1  # long press
        else:
            if self._pressed and not self._long_fired:
                self._pressed = False
                return 1  # short click
            self._pressed = False

        return 0
