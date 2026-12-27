# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
from __future__ import annotations

import logging
from functools import cache
from pathlib import Path
from typing import Any

from pistomp_recovery.device import DEVICE, DevicePaths

logger = logging.getLogger(__name__)


@cache
def _config(path: Path) -> Any:
    import yaml

    with open(path) as f:
        return yaml.safe_load(f)


def is_v2(paths: DevicePaths = DEVICE) -> bool:
    """True if the device is pi-Stomp Core (v2, Pi 3/4) rather than Tre (v3, Pi 5).

    Reads the hardware version from the same config file pi-stomp uses
    (written by firstboot.sh -> modify_version.sh). Shared by the LCD (panel
    orientation/reset) and input (nav-switch wiring) backends.
    """
    try:
        cfg = _config(paths.config_dir / "default_config.yml")
        version = float(cfg.get("hardware", {}).get("version", 3.0))
        return version < 3.0
    except Exception:
        return False


def tweak_adc_channels(paths: DevicePaths = DEVICE) -> list[int]:
    """ADC channels for Core's Tweak knob(s), read from the live default_config.yml."""
    try:
        cfg = _config(paths.config_dir / "default_config.yml")
        controllers = cfg.get("hardware", {}).get("analog_controllers") or []
        channels: list[int] = []
        for controller in controllers:
            if controller.get("type", "KNOB") != "KNOB":
                continue
            adc_input = controller.get("adc_input")
            if adc_input is not None:
                channels.append(int(adc_input))
        return channels
    except Exception:
        logger.exception("Failed to read tweak ADC channels from default_config.yml")
        return []
