# pyright: reportPrivateUsage=false
"""The update flow as the player sees it, from the list to the end of an install."""

from __future__ import annotations

from typing import Callable

import pytest

from pistomp_recovery.packages import manager
from pistomp_recovery.ui.screens.log_view import LogViewScreen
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
        assert harness.text().startswith("Updates ← Back\nUpdate All 19 packages▲\n")
        assert harness.nav_labels()[1] == "Update All"
        snapshot("top")
        harness.scroll_to("touchosc2midi")
        harness.redraw()
        assert "pi-stomp 3.4.2-0" in harness.text()
        snapshot("bottom")
        assert len(harness.row_labels()) == 20

    def test_unstable_shows_dates(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        device.follow_unstable()
        _open_updates(harness)
        harness.scroll_to("pistomp-recovery")
        harness.redraw()
        text = harness.text()
        assert "jackbridge 1.0-6~pre1" in text
        assert "mod-ui Dec 22" in text
        assert "pi-stomp Yesterday 15:50" in text
        snapshot()

    def test_nothing_to_update(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        device.write("/apt/apt-list.txt", "mod-ui/trixie,now 3.1-1 arm64 [installed]\n")
        _open_updates(harness)
        assert harness.text() == "Updates ← Back\nNo updates available"
        snapshot()

    def test_failed_check_keeps_the_list_and_retries(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        device.fail("update", "E: Failed to fetch https://treefallsound.github.io\n")
        _open_updates(harness)
        assert harness.text() == (
            "Couldn't check for updates. This list may be old. OK Retry"
        )
        assert "mod-ui" in harness.row_labels()
        snapshot()
        device.path("/opt/pistomp/fixture-state/fail-update").unlink()
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK)
        harness.drain(timeout=10.0)
        harness.redraw()
        assert harness.text().startswith("Updates ← Back\nUpdate All 19 packages")

    def test_failed_check_never_says_up_to_date(
        self, harness: AppHarness, device: DeviceFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        device.write("/apt/apt-list.txt", "")
        monkeypatch.setattr(harness.app._backends.data, "has_internet", lambda: False)
        _open_updates(harness)
        assert harness.text() == "Couldn't check for updates. OK Retry"
        harness.inject(InputEvent.CLICK)
        assert harness.text() == "Updates ← Back\nNot checked yet"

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
        harness.drain(timeout=10.0)
        harness.redraw()
        assert harness.text().startswith(
            "Update All ← Back\nInstall 18 packages ▲\npi-stomp skipped: using git."
        )
        snapshot("update_all")


class TestWhatsNew:
    def test_changes_of_one_package(self, harness: AppHarness, snapshot: Snapshot) -> None:
        _open_package(harness, "mod-ui")
        assert harness.text().startswith(
            "mod-ui ← Back\nInstall ▲\n3.0-16 → 3.1-1 █\n• Upstream merge: mod-audio/mod-ui"
        )
        snapshot("top")
        harness.inject(*[InputEvent.RIGHT] * 5)
        assert "tell an unsaved edit from a" in harness.text()
        snapshot("scrolled")

    def test_new_package_says_what_it_is(self, harness: AppHarness, snapshot: Snapshot) -> None:
        _open_package(harness, "helm-pistomp")
        assert harness.text().startswith("helm-pistomp ← Back\nInstall\nNew 1.0.0-1\n")
        snapshot()

    def test_update_all_lists_every_package(self, harness: AppHarness, snapshot: Snapshot) -> None:
        _open_package(harness, "Update All")
        assert harness.text().startswith(
            "Update All ← Back\nInstall 19 packages ▲\namidithru 1.0-2 → 1.0-3"
        )
        snapshot("top")
        # Turning left from Install passes Back and lands on the last change.
        harness.inject(InputEvent.LEFT, InputEvent.LEFT)
        assert "touchosc2midi 1.0-4 → 1.0-5" in harness.text()
        snapshot("bottom")

    def test_unstable_release(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        device.follow_unstable()
        device.write(
            "/apt/apt-list.txt",
            "pi-stomp/trixie-unstable 3.4.2-0+snap202612252050 arm64"
            " [upgradable from: 3.4.2-0+snap202612231701]\n",
        )
        _open_package(harness, "pi-stomp")
        assert harness.text() == (
            "pi-stomp ← Back\nInstall\nDec 23 → Yesterday 15:50\n3.4.2-0+snap202612252050\n"
            "Unstable release of main.\nNo release notes."
        )
        snapshot()

    def test_missing_changelog_does_not_block_the_install(
        self, harness: AppHarness, device: DeviceFixture
    ) -> None:
        device.path("/apt/changelogs/mod-ui").unlink()
        _open_package(harness, "mod-ui")
        assert "Could not load the release notes." in harness.text()
        assert "Install" in harness.nav_labels()


class TestInstall:
    def test_one_package(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        device.hold("download", "install", "restart")
        _open_package(harness, "mod-ui")
        harness.select("Install")
        harness.wait_status("98 MB")
        assert harness.text() == "Downloading\n98 MB\n" + "█" * 36 + "\nCancel"
        device.release("download")
        harness.wait_progress("Installing mod-ui")
        assert "Don't turn off the power" in harness.text()
        # A click meant for Cancel does nothing.
        harness.inject(InputEvent.CLICK)
        assert harness.text().startswith("Installing mod-ui")
        device.release("install")
        harness.wait_progress("Restarting")
        device.release("restart")
        harness.wait_result("Installed")
        assert harness.text() == "Installed mod-ui → 3.1-1 OK"
        snapshot("done")
        harness.inject(InputEvent.CLICK)
        assert harness.text().startswith("Updates ← Back")
        assert "mod-ui" not in harness.row_labels()

    def test_last_update_leaves_an_empty_list(
        self, harness: AppHarness, device: DeviceFixture
    ) -> None:
        device.write(
            "/apt/apt-list.txt", "mod-ui/trixie 3.1-1 arm64 [upgradable from: 3.0-16]\n"
        )
        _open_package(harness, "mod-ui")
        harness.select("Install")
        harness.wait_result("Installed")
        harness.inject(InputEvent.CLICK)
        assert harness.text() == "Updates ← Back\nNo updates available"

    def test_update_all_restarts_recovery_last(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        device.hold("download", "install", "restart")
        _open_package(harness, "Update All")
        harness.select("Install 19 packages")
        harness.wait_status("10 of 19, 98 MB")
        snapshot("downloading")
        device.release("download")
        harness.wait_status("10 of 19")
        assert harness.text().startswith("Installing mod-ui\n10 of 19\n")
        snapshot("installing")
        device.release("install")
        harness.wait_progress("Restarting")
        assert "pistomp-recovery" not in harness.text()
        device.release("restart")
        harness.wait_status("pistomp-recovery")

    def test_cancel_download(self, harness: AppHarness, device: DeviceFixture) -> None:
        device.hold("download")
        _open_package(harness, "mod-ui")
        harness.select("Install")
        harness.wait_status("98 MB")
        harness.inject(InputEvent.CLICK)
        harness.drain(timeout=10.0)
        harness.redraw()
        assert harness.text().startswith("mod-ui ← Back\nInstall")
        # Nothing was installed, and it can be started again.
        device.release("download")
        harness.select("Install")
        harness.wait_result("Installed")

    def test_download_fails(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        error = "E: You don't have enough free space in /var/cache/apt/archives/."
        device.fail("download", error + "\n")
        _open_package(harness, "mod-ui")
        harness.select("Install")
        harness.wait_result("Not enough space.")
        assert harness.text() == "Not enough space. Nothing was changed. OK Details"
        snapshot("reason")
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK)
        assert isinstance(harness.app.current_screen(), LogViewScreen)
        assert error[:38] in harness.text()
        snapshot("details")
        harness.inject(InputEvent.LONG_CLICK)
        assert harness.text().startswith("Not enough space.")
        harness.inject(InputEvent.LEFT, InputEvent.CLICK)
        assert harness.text().startswith("mod-ui ← Back\nInstall")

    def test_install_fails(self, harness: AppHarness, device: DeviceFixture) -> None:
        device.fail(
            "install",
            "Errors were encountered while processing:\n mod-ui\n"
            "E: Sub-process /usr/bin/dpkg returned an error code (1)\n",
        )
        _open_package(harness, "mod-ui")
        harness.select("Install")
        harness.wait_result("Could not set up mod-ui.")
        assert "Old versions restored." in harness.text()

    def test_install_runs_out_of_memory(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Snapshot
    ) -> None:
        device.fail(
            "install",
            "dpkg-deb: error: <decompress> subprocess was killed by signal (Killed)\n"
            "Errors were encountered while processing:\n"
            " /var/cache/apt/archives/mod-ui_3.1-1_arm64.deb\n"
            "E: Sub-process /usr/bin/dpkg returned an error code (1)\n",
        )
        _open_package(harness, "mod-ui")
        harness.select("Install")
        harness.wait_result("Ran out of memory.")
        assert harness.text() == "Ran out of memory. Old versions restored. OK Details"
        snapshot()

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

    @pytest.mark.parametrize("menu", ["Updates", "Channel: Stable"])
    def test_cancel_waiting(self, harness: AppHarness, device: DeviceFixture, menu: str) -> None:
        device.lock_packages()
        if menu == "Updates":
            _open_package(harness, "mod-ui")
            harness.select("Install")
        else:
            harness.select(menu)
            harness.select("Testing")
            harness.inject(InputEvent.RIGHT, InputEvent.CLICK)
        harness.wait_progress("Waiting")
        assert harness.text().endswith("Cancel")
        before = harness.app.current_screen()
        harness.inject(InputEvent.CLICK)
        harness.drain(timeout=10.0)
        harness.redraw()
        assert harness.app.current_screen() is before
        assert "← Back" in harness.text() and "╔" not in harness.text()
        assert not (device.paths.apt_sources_dir / "pistomp-testing.list").exists()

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
