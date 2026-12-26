# pyright: reportPrivateUsage=false
"""The update flow as the player sees it, from the list to the end of an install."""

from __future__ import annotations

from typing import Callable

import pytest

from pistomp_recovery.backends_real import RealDataBackend
from pistomp_recovery.packages import manager
from pistomp_recovery.ui.widgets.misc import InputEvent
from tests.conftest import AppHarness, DeviceFixture

Snapshot = Callable[..., None]


def _open_updates(harness: AppHarness) -> None:
    harness.select("Updates")
    harness.drain(timeout=10.0)
    harness.redraw()


def _open_package(harness: AppHarness, name: str) -> None:
    _open_updates(harness)
    harness.select(name)
    harness.drain(timeout=10.0)
    harness.redraw()


class TestUpdateList:
    def test_list(self, harness: AppHarness, snapshot: Snapshot) -> None:
        _open_updates(harness)
        assert "amidithru 1.0-2 ↑1.0-3" in harness.text()
        assert "helm-pistomp ↑1.0.0-1" in harness.text()  # new to this pedal
        snapshot("top")
        harness.scroll_to("Update All")
        harness.redraw()
        assert "pi-stomp 3.3.3-0 ↑3.4.2-0" in harness.text()
        assert "Update All 19 pkgs" in harness.text()
        snapshot("bottom")
        assert len(harness.row_labels()) == 20

    def test_nothing_to_update(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        device.write("/apt/apt-list.txt", "mod-ui/trixie,now 3.1-1 arm64 [installed]\n")
        _open_updates(harness)
        assert harness.text() == "Updates ← Back\nNo updates available"
        snapshot()

    def test_offline(self, harness: AppHarness, snapshot: Snapshot) -> None:
        data = harness.app._backends.data
        assert isinstance(data, RealDataBackend)
        data._internet = False
        _open_updates(harness)
        assert harness.text() == "Updates ← Back\nNo internet"
        snapshot()

    def test_pi_stomp_in_git_is_blocked(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        marker = device.paths.pistomp_expanded_marker
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("")
        _open_updates(harness)
        harness.select("pi-stomp")
        assert harness.text() == (
            "Cannot update pi-stomp: using git. Run util/contract-git.sh to re-enable updates. OK"
        )
        snapshot("info")
        harness.inject(InputEvent.CLICK)
        harness.select("Update All")
        assert harness.text() == "Update all 18 packages? (pi-stomp skipped: using git) No Yes"
        snapshot("update_all")


class TestPackageDetail:
    @pytest.mark.parametrize(
        ("name", "change"),
        [("mod-ui", "3.0-16 → 3.1-1"), ("helm-pistomp", "install 1.0.0-1")],
    )
    def test_detail_says_what_changes(self, harness: AppHarness, name: str, change: str) -> None:
        _open_package(harness, name)
        assert harness.text().startswith(f"{name} ← Back\n{change}\n")
        assert "Install" in harness.nav_labels()


class TestInstall:
    def test_one_package(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        device.hold("download", "install", "restart")
        _open_package(harness, "mod-ui")
        harness.select("Install")
        for title, step in (
            ("Downloading", "download"),
            ("Installing", "install"),
            ("Restarting", "restart"),
        ):
            harness.wait_progress(title)
            assert "mod-ui" in harness.text()
            device.release(step)
        harness.wait_result("Installed")
        assert harness.text() == "Installed mod-ui → 3.1-1 OK"
        snapshot("done")
        harness.inject(InputEvent.CLICK)
        assert not any(label.startswith("mod-ui") for label in harness.row_labels())

    def test_update_all_restarts_recovery_last(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        device.hold("download", "restart")
        _open_updates(harness)
        harness.select("Update All")
        assert harness.text() == "Update all 19 packages? No Yes"
        snapshot("confirm")
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK)
        harness.wait_progress("Downloading")
        assert "19 packages" in harness.text()
        device.release("download")
        harness.wait_progress("Restarting")
        assert "pistomp-recovery" not in harness.text()
        device.release("restart")
        harness.wait_status("pistomp-recovery")

    def test_download_fails(self, harness: AppHarness, device: DeviceFixture) -> None:
        device.fail("download", "E: You don't have enough free space.\n")
        _open_package(harness, "mod-ui")
        harness.select("Install")
        harness.wait_result("Download failed")
        harness.inject(InputEvent.CLICK)
        assert "mod-ui 3.0-16" in harness.row_labels()

    def test_install_fails(self, harness: AppHarness, device: DeviceFixture) -> None:
        device.fail("install", "E: dpkg returned an error code (1)\n")
        _open_package(harness, "mod-ui")
        harness.select("Install")
        harness.wait_result("Install failed")
        assert "Old versions restored." in harness.text()
        harness.inject(InputEvent.CLICK)
        assert "mod-ui 3.0-16" in harness.row_labels()

    def test_update_that_would_remove_a_package_is_refused(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        device.fail("download", "E: Packages need to be removed but remove is disabled.\n")
        device.plan("Remv sfizz-pistomp [1.2.3-1]", "Inst mod-ui [3.0-16] (3.1-1 pistomp:trixie)")
        _open_package(harness, "mod-ui")
        harness.select("Install")
        harness.wait_result("Not installed")
        assert "It would remove sfizz-pistomp." in harness.text()
        snapshot()
        harness.inject(InputEvent.CLICK)
        assert "mod-ui 3.0-16" in harness.row_labels()

    def test_waits_for_another_install(
        self,
        harness: AppHarness,
        device: DeviceFixture,
        snapshot: Snapshot,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(manager, "_LOCK_POLL_S", 0.02)
        device.lock_packages()
        _open_package(harness, "mod-ui")
        harness.select("Install")
        harness.wait_progress("Waiting")
        assert "Another install is running." in harness.text()
        snapshot()
        device.unlock_packages()
        harness.wait_result("Installed")

    def test_gives_up_on_another_install(
        self,
        harness: AppHarness,
        device: DeviceFixture,
        snapshot: Snapshot,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(manager, "_LOCK_WAIT_S", 0.0)
        device.lock_packages()
        _open_package(harness, "mod-ui")
        harness.select("Install")
        harness.wait_result("Try again later")
        assert "Another install is still running." in harness.text()
        snapshot()
        harness.inject(InputEvent.CLICK)
        assert "mod-ui 3.0-16" in harness.row_labels()
