# pyright: reportPrivateUsage=false
"""Tests for DOMAIN_FACETS aggregation and action routing on the real backends.

Runs RealDataBackend + real facets against the captured device fixture.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from typing import Callable

import pytest

from pistomp_recovery.backends_real import RealDataBackend, make_real_backends
from pistomp_recovery.constants import DOMAIN_FACETS
from pistomp_recovery.facet import all_facets
from tests.conftest import DeviceFixture


@pytest.fixture
def data(device: DeviceFixture) -> Iterator[RealDataBackend]:
    device.make_initialised_pedalboards()
    backends = make_real_backends(device.paths)
    assert isinstance(backends.data, RealDataBackend)
    yield backends.data


class TestConfigDomainAggregation:
    def test_factory_reset_config_includes_app_yaml_files(self, data: RealDataBackend) -> None:
        names = {it.name for it in data.domain_items("factory", "config")}
        assert "default_config.yml" in names
        assert "settings.yml" in names

    def test_factory_reset_config_includes_boot_files(self, data: RealDataBackend) -> None:
        names = {it.name for it in data.domain_items("factory", "config")}
        assert "config.txt" in names
        assert "jack" in names

    def test_config_item_names_are_unique(self, data: RealDataBackend) -> None:
        names = [it.name for it in data.domain_items("factory", "config")]
        assert len(names) == len(set(names)), f"Duplicate item names in Config: {names}"

    def test_updates_config_is_empty(self, data: RealDataBackend) -> None:
        assert data.domain_items("updates", "config") == []


class TestSystemDomainPackages:
    def test_updates_system_shows_package_updates(self, data: RealDataBackend) -> None:
        items = data.domain_items("updates", "system")
        assert len(items) >= 1

    def test_factory_system_shows_package_rollback_items(self, data: RealDataBackend) -> None:
        items = data.domain_items("factory", "system")
        assert len(items) > 0
        for it in items:
            assert "Rollback to factory" in {a.label for a in it.actions}

    def test_system_contains_no_file_facet_items(self, data: RealDataBackend) -> None:
        file_names = {
            "default_config.yml", "settings.yml", "config.txt", "cmdline.txt", "jack",
        }
        names = {it.name for it in data.domain_items("factory", "system")}
        assert not (names & file_names), "File-facet items leaked into System"

    def test_packages_have_no_checkpoint(self, data: RealDataBackend) -> None:
        assert "system" not in dict(data.domains("checkpoint"))


class TestActionRouting:
    def test_factory_rollback_of_boot_file_does_not_touch_config_file(
        self, data: RealDataBackend, device: DeviceFixture
    ) -> None:
        settings_path = device.paths.config_dir / "settings.yml"
        config_txt_path = device.paths.boot_firmware_dir / "config.txt"
        settings_before = settings_path.read_text()

        # Make config.txt dirty vs its factory baseline, then restore.
        stale = config_txt_path.read_text().replace("gpu_mem=16", "gpu_mem=128")
        config_txt_path.write_text(stale)
        items = data.domain_items("factory", "config")
        config_item = next(it for it in items if it.name == "config.txt")
        action = next(a for a in config_item.actions if a.label == "Rollback to factory")
        action.callback()

        restored = config_txt_path.read_text()
        assert "gpu_mem=16" in restored
        # The fitted sound card is preserved on factory rollback.
        assert "\ndtoverlay=iqaudio-codec\n" in restored
        assert settings_path.read_text() == settings_before

    def test_factory_rollback_of_config_file_does_not_touch_boot_file(
        self, data: RealDataBackend, device: DeviceFixture
    ) -> None:
        config_txt_path = device.paths.boot_firmware_dir / "config.txt"
        config_txt_before = config_txt_path.read_text()
        settings_path = device.paths.config_dir / "settings.yml"
        assert "# changed settings" not in settings_path.read_text()

        items = data.domain_items("factory", "config")
        settings_item = next(it for it in items if it.name == "settings.yml")
        action = next(a for a in settings_item.actions if a.label == "Rollback to factory")
        action.callback()

        assert settings_path.read_text().startswith("bank: null")
        assert config_txt_path.read_text() == config_txt_before


class _FlakyManager:
    """Downloads succeed only after a full index refresh, or never."""

    def __init__(self, *, refresh_helps: bool, works_at_once: bool = False) -> None:
        self.calls: list[str] = []
        self._refresh_helps = refresh_helps
        self._ready = works_at_once

    def prepare(self, on_busy: Callable[[], None]) -> bool:
        return True

    def would_remove(self, names: list[str]) -> tuple[str, ...]:
        return ()

    def download(self, names: list[str], *_: object) -> bool:
        self.calls.append("download")
        return self._ready

    def sync_db(self, *_: object) -> bool:
        self.calls.append("sync_db")
        self._ready = self._refresh_helps
        return True

    def versions_before(self, names: list[str]) -> dict[str, str]:
        return {}

    def install(self, names: list[str], *_: object) -> bool:
        self.calls.append("install")
        return True


class TestDownloadRetry:
    @pytest.mark.parametrize(
        ("manager", "calls", "outcome"),
        [
            (
                _FlakyManager(refresh_helps=True, works_at_once=True),
                ["download", "install"],
                "Installed",
            ),
            (
                _FlakyManager(refresh_helps=True),
                ["download", "sync_db", "download", "install"],
                "Installed",
            ),
            (
                _FlakyManager(refresh_helps=False),
                ["download", "sync_db", "download"],
                "Download failed.",
            ),
        ],
        ids=["no-refresh-needed", "refresh-repairs", "gives-up-after-one-retry"],
    )
    def test_failed_download_refreshes_every_index_once(
        self,
        data: RealDataBackend,
        monkeypatch: pytest.MonkeyPatch,
        manager: _FlakyManager,
        calls: list[str],
        outcome: str,
    ) -> None:
        monkeypatch.setattr(data, "_manager", manager)
        finished = threading.Event()
        titles: list[str] = []

        def progress(title: str, frac: float, status: str, done: bool, **_: object) -> None:
            titles.append(title)
            if done:
                finished.set()

        # Not in PACKAGE_SERVICES, so nothing is restarted.
        data.install_packages(["lg-pistomp"], progress, threading.Event())
        assert finished.wait(10)
        assert manager.calls == calls
        assert titles[-1] == outcome


class TestNoOrphanFacets:
    def test_all_registered_facets_are_reachable(self, data: RealDataBackend) -> None:
        registered = set(all_facets().keys())
        reachable = {f for facets in DOMAIN_FACETS.values() for f in facets}
        assert not (registered - reachable)
