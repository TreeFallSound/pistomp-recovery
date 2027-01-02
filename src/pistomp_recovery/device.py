"""Filesystem paths on a pi-Stomp device, rooted for fixtures/tests.

On the device ``root`` is ``/``. A test passes a temporary root holding a
fixture tree with the same layout, so the real facets and backends run against
real files without touching the host.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

INIT_STAMP: str = "/run/lcd.init"


@dataclass(frozen=True)
class DevicePaths:
    root: Path = Path("/")

    def _p(self, rel: str) -> Path:
        return self.root / rel.lstrip("/")

    # pi-stomp data
    @property
    def config_dir(self) -> Path:
        return self._p("/home/pistomp/data/config")

    @property
    def pedalboards_dir(self) -> Path:
        return self._p("/home/pistomp/data/.pedalboards")

    @property
    def plugins_dir(self) -> Path:
        return self._p("/home/pistomp/data/.lv2")

    @property
    def pistomp_src_dir(self) -> Path:
        return self._p("/opt/pistomp/pi-stomp")

    @property
    def pistomp_expanded_marker(self) -> Path:
        return self.pistomp_src_dir / ".git" / "EXPANDED"

    # recovery state
    @property
    def recovery_dir(self) -> Path:
        return self._p("/home/pistomp/.pistomp-recovery")

    @property
    def plugins_stamp_file(self) -> Path:
        return self.recovery_dir / "plugins.stamp"

    @property
    def init_stamp(self) -> Path:
        return self._p(INIT_STAMP)

    @property
    def lcd_capture_socket(self) -> Path:
        """``SOCKET_PATH`` in pi-stomp's ``util/record_lcd.py``."""
        return self._p("/tmp/pistomp-lcd.sock")

    # system / boot
    @property
    def boot_firmware_dir(self) -> Path:
        return self._p("/boot/firmware")

    @property
    def seed_script(self) -> Path:
        return self._p("/usr/lib/pistomp/alsa/seed.sh")

    @property
    def audio_select(self) -> Path:
        return self._p("/usr/sbin/pistomp-audio-select")

    @property
    def jack_defaults(self) -> Path:
        return self._p("/etc/default/jack")

    @property
    def jack_card_cache(self) -> Path:
        return self._p("/var/lib/pistomp-jack")

    @property
    def hat_states_dir(self) -> Path:
        return self._p("/usr/lib/pistomp/alsa")

    @property
    def alsa_state_file(self) -> Path:
        return self._p("/var/lib/alsa/asound.state")

    # factory lists
    @property
    def factory_packages_file(self) -> Path:
        return self._p("/etc/pistomp/factory-packages.list")

    @property
    def factory_lv2_bundles_file(self) -> Path:
        return self._p("/etc/pistomp/factory-lv2-bundles.list")

    @property
    def factory_lv2_system_bundles_file(self) -> Path:
        return self._p("/etc/pistomp/factory-lv2-system-bundles.list")

    # apt
    @property
    def apt_sources_dir(self) -> Path:
        return self._p("/etc/apt/sources.list.d")

    @property
    def apt_source(self) -> Path:
        return self.apt_sources_dir / "pistomp.list"

    @property
    def apt_lists_dir(self) -> Path:
        return self._p("/var/lib/apt/lists")

    @property
    def apt_cache_dir(self) -> Path:
        return self._p("/var/cache/apt/archives")

    @property
    def factory_debs_dir(self) -> Path:
        return self._p("/opt/pistomp/factory-debs")


DEVICE = DevicePaths()
