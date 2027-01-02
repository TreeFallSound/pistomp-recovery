# pyright: reportPrivateUsage=false
"""Screen and flow tests driven through the real backends on the device fixture."""
from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Callable

import pytest

from pistomp_recovery.app import RecoveryAppCore
from pistomp_recovery.backends_real import make_real_backends
from pistomp_recovery.items import Row, Target
from pistomp_recovery.service import BootMode, CrashInfo, diagnose_crash
from pistomp_recovery.ui.grid import COLS, ROWS
from pistomp_recovery.ui.screens.crash import NO_LOG_MESSAGE, CrashScreen
from pistomp_recovery.ui.screens.log_view import LogViewScreen
from pistomp_recovery.ui.screens.menu_screen import MenuScreen
from pistomp_recovery.ui.widgets.header import ICON_BACK, ICON_EXIT
from pistomp_recovery.ui.widgets.misc import Box, InputEvent
from tests.conftest import AppHarness, DeviceFixture, FakeDisplayBackend, FakeInputBackend


def test_badge() -> None:
    assert RecoveryAppCore.badge("updates", 2) == "2 available"
    assert RecoveryAppCore.badge("updates", 0) == ""


def _push(
    harness: AppHarness, title: str, rows: list[Row], back: bool
) -> MenuScreen:
    icon = Target(ICON_BACK if back else ICON_EXIT, harness.app.pop_screen)
    screen = MenuScreen(harness.app.grid, title, rows, icon)
    harness.app.push_screen(screen)
    return screen


def _crash_harness(
    device: DeviceFixture,
    *,
    failed_unit: str = "mod-ala-pi-stomp",
    display: FakeDisplayBackend | None = None,
    inp: FakeInputBackend | None = None,
) -> tuple[AppHarness, RecoveryAppCore]:
    device.set_service("jack", "active", "success")
    device.set_service("mod-ui", "active", "success")
    if failed_unit == "mod-ala-pi-stomp":
        device.set_service("mod-ala-pi-stomp", "failed", "exit-code")
        device.set_journal(
            "mod-ala-pi-stomp",
            [
                "INFO:root:Loading pedalboard info: Beths",
                "ERROR:root:Failed to load pedalboard: Beths",
                "Traceback (most recent call last):",
                "  File 'modalapistomp.py', line 142",
                "    handler.load_pedalboard(name)",
                "ValueError: invalid pedalboard format",
            ],
        )
    else:
        device.set_service(failed_unit, "activating", "exit-code")
        device.set_journal(failed_unit, [f"{failed_unit}: jack backend gone"])
    return _open_crash_screen(device, display or FakeDisplayBackend(), inp or FakeInputBackend())


def _open_crash_screen(
    device: DeviceFixture, display: FakeDisplayBackend, inp: FakeInputBackend
) -> tuple[AppHarness, RecoveryAppCore]:
    crash_info = diagnose_crash()
    assert crash_info.boot_mode == BootMode.CRASH_RECOVERY, crash_info
    backends = make_real_backends(device.paths, display=display, input=inp)
    app = RecoveryAppCore(backends, crash_info, device.paths)
    app.init()
    app.draw_current_screen()
    display.update([Box(0, 0, COLS, ROWS)])
    app._lcd_needs_update = False
    app._pending_lcd_clip = None
    return AppHarness(app, display, inp), app


class TestMainMenu:
    def test_main_menu_renders(self, harness: AppHarness, snapshot: Callable[..., None]) -> None:
        harness.redraw()
        assert harness.text().startswith("Recovery and Updates ♫ Exit\nRestart Jack\n")
        snapshot()

        labels = harness.nav_labels()
        assert labels[0] == ICON_EXIT
        assert "Audio: iqaudio-codec" in labels
        assert labels.index("Channel: Stable") == labels.index("Updates") + 1
        assert "Restart Jack" in labels and "Restart MOD" in labels
        assert "Reset to Checkpoint" in labels
        assert "Reboot" in labels and "Power Off" in labels

    def test_main_menu_shows_unknown_audio_card(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        cfg = device.paths.boot_firmware_dir / "config.txt"
        cfg.write_text(
            cfg.read_text().replace("dtoverlay=iqaudio-codec", "#dtoverlay=iqaudio-codec")
        )
        harness.app._show_main_menu()
        harness.inject()
        snapshot()
        assert "Audio: unknown" in harness.nav_labels()

    def test_main_menu_hides_channel_without_pistomp_source(
        self, harness: AppHarness, device: DeviceFixture
    ) -> None:
        for p in device.paths.apt_sources_dir.glob("pistomp*.list"):
            p.unlink()
        harness.app._screen_stack.clear()
        harness.app._show_main_menu()
        harness.inject()
        assert not any(label.startswith("Channel:") for label in harness.nav_labels())

    def test_main_menu_shows_external_audio_device(
        self, harness: AppHarness, device: DeviceFixture
    ) -> None:
        (device.paths.jack_defaults).write_text('JACK_DEVICE="hw:UR22C"\n')
        cache = device.paths.jack_card_cache / "UR22C"
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text("CAPTURE=4\nPLAYBACK=2\nNAME=Steinberg UR22C\n")
        harness.app._screen_stack.clear()
        harness.app._show_main_menu()
        harness.inject()
        assert "Audio: Steinberg UR22C" in harness.nav_labels()

    def test_reset_packages_sits_between_audio_and_checkpoint(self, harness: AppHarness) -> None:
        labels = harness.nav_labels()
        at = labels.index("Reset Packages")
        assert labels[at - 1].startswith("Audio:")
        assert labels[at + 1] == "Reset to Checkpoint"

    def test_opening_recovery_does_not_verify_packages(
        self, harness: AppHarness, device: DeviceFixture
    ) -> None:
        log = device.path("/opt/pistomp/dpkg.log")
        device.path("/opt/pistomp/fixture-bin/dpkg").write_text(f'#!/bin/sh\necho x >> "{log}"\n')
        harness.app._screen_stack.clear()
        harness.app._show_main_menu()
        time.sleep(0.5)
        assert not log.exists()
        harness.select("Reset Packages")
        _wait_for_reset_check(harness)
        assert log.exists()


def _wait_for_reset_check(harness: AppHarness) -> None:
    """Wait until the check's popup gives way to the list or an OK button."""
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        menu = harness._menu()
        assert menu is not None
        dialog = menu._confirm_dialog
        if menu._title == "Reset Packages" or (dialog and dialog._on_confirm):
            harness.redraw()
            return
        time.sleep(0.02)
    raise TimeoutError("package check did not finish")


class TestResetPackagesMenu:
    def _open(self, harness: AppHarness, device: DeviceFixture, *packages: str) -> None:
        for name in packages:
            device.modify_file(name, f"/opt/pistomp/{name}/changed.py")
        device.set_installed({"pi-stomp": "3.4.2-0"})
        harness.select("Reset Packages")
        _wait_for_reset_check(harness)

    @staticmethod
    def _apt_get(device: DeviceFixture, on_install: str) -> None:
        script = device.path("/opt/pistomp/fixture-bin/apt-get")
        script.write_text(
            f'#!/bin/sh\ncd "$(dirname "$0")/../fixture-state"\n'
            f'case "$*" in *install*pi-stomp=3.4.2-0*) {on_install} ;; esac\n'
        )

    @staticmethod
    def _confirm_and_wait(harness: AppHarness) -> None:
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK)
        harness.wait_result()

    def test_reset_the_only_package_returns_to_main_menu(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        self._open(harness, device, "pi-stomp")
        self._apt_get(device, "rm pi-stomp.verify")
        harness.select("pi-stomp")
        assert harness.text() == "Reinstall pi-stomp? Changes to its files will be lost. No Yes"
        snapshot("confirm")
        self._confirm_and_wait(harness)
        assert harness.text() == "Reinstalled pi-stomp. Its files are restored. OK"
        snapshot("done")
        harness.inject(InputEvent.CLICK)
        assert "Reset to Checkpoint" in harness.nav_labels()

    def test_popup_ignores_input_while_checking(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        hold = device.write("/opt/pistomp/fixture-state/verify.hold", "")
        harness.select("Reset Packages")
        harness.inject(InputEvent.CLICK, InputEvent.RIGHT, InputEvent.CLICK)
        harness.redraw()
        assert harness.text() == "Checking installed files..."
        snapshot("checking")
        hold.unlink()
        _wait_for_reset_check(harness)
        assert harness.text() == "Nothing to reset. No package files have changed. OK"
        snapshot("nothing")
        harness.inject(InputEvent.CLICK)
        assert "Reset to Checkpoint" in harness.nav_labels()
        menu = harness._menu()
        assert menu is not None and menu._state == "LIST"

    def test_reset_one_of_two_keeps_the_other_listed(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        self._open(harness, device, "pi-stomp", "mod-ui")
        assert harness.nav_labels() == [ICON_BACK, "mod-ui", "pi-stomp"]
        snapshot("list")
        self._apt_get(device, "rm pi-stomp.verify")
        harness.select("pi-stomp")
        self._confirm_and_wait(harness)
        harness.inject(InputEvent.CLICK)
        assert harness.nav_labels() == [ICON_BACK, "mod-ui"]

    def test_failed_reset_keeps_the_package_listed(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        self._open(harness, device, "pi-stomp")
        self._apt_get(device, "exit 100")
        harness.select("pi-stomp")
        self._confirm_and_wait(harness)
        assert "Reinstall failed" in harness.text()
        snapshot("failed")
        harness.inject(InputEvent.CLICK)
        assert harness.nav_labels() == [ICON_BACK, "pi-stomp"]

    def test_git_expanded_pi_stomp_cannot_be_reset(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        device.write("/opt/pistomp/pi-stomp/.git/EXPANDED", "")
        self._open(harness, device, "pi-stomp")
        harness.select("pi-stomp")
        assert harness.text() == (
            "Cannot reset pi-stomp: using git. Run util/contract-git.sh to re-enable resets. OK"
        )
        snapshot("blocked")


class TestAudioCardMenu:
    def test_audio_card_submenu_renders(
        self, harness: AppHarness, snapshot: Callable[..., None]
    ) -> None:
        harness.select("Audio:")
        snapshot()
        assert harness.nav_labels() == [
            ICON_BACK,
            "audioinjector-wm8731-audio",
            "iqaudio-codec",
            "hifiberry-dacplusadc",
        ]

    def test_audio_card_submenu_on_an_external_card(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        device.paths.jack_defaults.write_text('JACK_DEVICE="hw:UR22C"\n')
        cache = device.paths.jack_card_cache / "UR22C"
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text("NAME=Steinberg UR22C\n")
        harness.app._screen_stack.clear()
        harness.app._show_main_menu()
        harness.inject()
        harness.select("Audio:")
        snapshot()
        assert harness.nav_labels()[1] == "Reset to internal audio"

    def test_audio_card_confirm_reboots(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        harness.select("Audio:")
        harness.select("hifiberry-dacplusadc")
        assert harness.text() == "Switch to hifiberry-dacplusadc and reboot now? No Yes"
        snapshot("confirm")
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK)
        cfg = (device.paths.boot_firmware_dir / "config.txt").read_text()
        assert "\ndtoverlay=hifiberry-dacplusadc\n" in cfg
        assert "\ndtoverlay=iqaudio-codec\n" not in cfg

    @pytest.mark.parametrize("label", ["Reboot", "Power Off"])
    def test_leaving_can_be_dismissed_if_systemd_refuses(
        self, harness: AppHarness, snapshot: Callable[..., None], label: str
    ) -> None:
        harness.select(label)
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK)
        snapshot("leaving")
        harness.inject(InputEvent.CLICK)
        snapshot("dismissed")
        assert label in harness.nav_labels()

    def test_reset_audio_to_hat_failure_shows_error(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        device.paths.jack_defaults.write_text('JACK_DEVICE="hw:UR22C"\n')
        cache = device.paths.jack_card_cache / "UR22C"
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text("NAME=Steinberg UR22C\n")
        select = device.paths.audio_select
        select.write_text("#!/bin/sh\nexit 1\n")
        select.chmod(0o755)
        harness.app._screen_stack.clear()
        harness.app._show_main_menu()
        harness.inject()
        harness.select("Audio:")
        harness.select("Reset to internal audio")
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK)
        assert "Could not reset audio." in harness.text()
        snapshot("failed")
        menu = harness._menu()
        assert menu is not None and menu._title == "Reset Audio Failed"


class TestChannelMenu:
    @staticmethod
    def _confirm_and_wait(harness: AppHarness) -> None:
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK)
        harness.wait_result()

    @staticmethod
    def _reopen_on_unstable(harness: AppHarness, device: DeviceFixture) -> None:
        device.follow_unstable()
        harness.app._screen_stack.clear()
        harness.app._show_main_menu()
        harness.inject()

    def test_channel_submenu_marks_current(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        self._reopen_on_unstable(harness, device)
        harness.select("Channel: Unstable")
        snapshot()
        assert harness.nav_labels() == [ICON_BACK, "Stable", "Testing", "Unstable"]
        menu = harness._menu()
        assert menu is not None
        assert [row.right for row in menu._rows] == ["", "", "current"]

    def test_leaving_a_channel_warns_and_switches(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        device.set_installed({"jack2-pistomp": "1.9.22-10~pre3", "pistomp-audio": "1.1.0-5~pre2"})
        self._reopen_on_unstable(harness, device)
        harness.select("Channel: Unstable")
        harness.select("Stable")
        assert harness.text() == (
            "Switch to Stable? Newer or modified packages will be reverted. No Yes"
        )
        snapshot("confirm")
        self._confirm_and_wait(harness)
        assert "On Stable" in harness.text()
        assert "2 reverted. OK" in harness.text()
        snapshot("done")
        assert not (device.paths.apt_sources_dir / "pistomp-testing.list").exists()
        assert not (device.paths.apt_sources_dir / "pistomp-unstable.list").exists()
        harness.inject(InputEvent.CLICK)
        menu = harness._menu()
        assert menu is not None
        assert [row.right for row in menu._rows] == ["current", "", ""]

    def test_resync_reverts_a_deployed_package(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        device.modify_file("pi-stomp", "/opt/pistomp/pi-stomp/modalapistomp.py")
        harness.select("Channel: Stable")
        harness.select("Stable")
        assert harness.text() == (
            "Re-sync with Stable? Newer or modified packages will be reverted. No Yes"
        )
        snapshot("confirm")
        self._confirm_and_wait(harness)
        assert "1 reverted. OK" in harness.text()
        snapshot("done")

    def test_resync_keeps_a_git_expanded_pi_stomp(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        device.write("/opt/pistomp/pi-stomp/.git/EXPANDED", "")
        device.modify_file("pi-stomp", "/opt/pistomp/pi-stomp/modalapistomp.py")
        harness.select("Channel: Stable")
        harness.select("Stable")
        self._confirm_and_wait(harness)
        assert "pi-stomp kept: using git." in harness.text()
        snapshot("done")


def test_channel_confirm_text() -> None:
    confirm = RecoveryAppCore._channel_confirm
    assert confirm("stable", "testing") == (
        "Switch to Testing?\nPre-release packages may have bugs."
    )
    assert confirm("testing", "unstable").startswith("Switch to Unstable?\nUnstable releases")
    assert confirm("unstable", "testing") == (
        "Switch to Testing?\nNewer or modified packages will be reverted."
    )
    assert confirm("stable", "stable") == (
        "Re-sync with Stable?\nNewer or modified packages will be reverted."
    )


class TestConfirmAndProgress:
    def test_confirm_cancel(self, harness: AppHarness, snapshot: Callable[..., None]) -> None:
        called: list[bool] = []
        harness.app._screen_stack.clear()
        screen = _push(
            harness,
            "Factory Reset",
            [Row((Target("jackdrc", lambda: called.append(True), confirm="Reset jackdrc?"),))],
            back=True,
        )
        harness.inject()
        assert harness.text() == "Factory Reset ← Back\njackdrc"
        snapshot("list")
        harness.select("jackdrc")
        assert screen._state == "CONFIRM"
        assert harness.text() == "Reset jackdrc? No Yes"
        snapshot("confirm")
        harness.inject(InputEvent.CLICK)  # No is focused by default -> cancel
        assert screen._state == "LIST"
        assert called == []
        assert harness.text() == "Factory Reset ← Back\njackdrc"
        snapshot("cancelled")

    def test_confirm_confirm(self, harness: AppHarness, snapshot: Callable[..., None]) -> None:
        called: list[bool] = []
        harness.app._screen_stack.clear()
        screen = _push(
            harness,
            "Factory Reset",
            [Row((Target("jackdrc", lambda: called.append(True), confirm="Reset jackdrc?"),))],
            back=True,
        )
        harness.inject()
        harness.select("jackdrc")
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK)
        assert called == [True]
        assert screen._state == "LIST"
        assert harness.text() == "Factory Reset ← Back\njackdrc"
        snapshot("confirmed")

    def test_progress_blocks_then_dismisses(
        self, harness: AppHarness, snapshot: Callable[..., None]
    ) -> None:
        harness.app._screen_stack.clear()
        screen = _push(harness, "Updates", [], back=True)
        screen.set_progress("Downloading...", 0.5, "Downloading 2 package(s)...")
        harness.inject()
        assert "Downloading 2 package(s)..." in harness.text()
        snapshot("progress")
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK, InputEvent.LONG_CLICK)
        assert screen._state == "PROGRESS"
        screen.show_result("Update complete", "Done.")
        harness.redraw()
        assert "Update complete" in harness.text()
        snapshot("done")
        harness.inject(InputEvent.CLICK)
        assert screen._state == "LIST"

    def test_submenu_has_back_icon(
        self, harness: AppHarness, snapshot: Callable[..., None]
    ) -> None:
        harness.app._screen_stack.clear()
        _push(
            harness,
            "Pedalboards",
            [Row((Target("foo.pedalboard", lambda: None, enabled=False),), right="factory")],
            back=True,
        )
        harness.inject()
        assert "foo.pedalboard factory" in harness.text()
        snapshot()
        assert harness.nav_labels()[0] == ICON_BACK

    def test_disabled_target_skipped(self, harness: AppHarness) -> None:
        harness.app._screen_stack.clear()
        _push(
            harness,
            "Plugins",
            [Row((Target("No updates", lambda: None, enabled=False),))],
            back=True,
        )
        harness.inject()
        assert harness.nav_labels() == [ICON_BACK]
        assert harness.row_labels() == ["No updates"]


class TestDomains:
    def test_reset_picker_navigation(self, harness: AppHarness) -> None:
        harness.select("Reset to Checkpoint")
        names = harness.row_labels()
        assert names == ["Pedalboards", "Plugins", "Config"]

    def test_factory_system_offers_the_factory_version(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        device.set_installed({"jack2-pistomp": "1.9.22-9"})
        harness.select("Factory Reset")
        assert harness.row_labels() == ["Pedalboards", "Plugins", "Config", "System"]
        harness.select("System")
        assert "jack2-pistomp * 1.9.22-8" in harness.text()
        snapshot()

    def test_checkpoint_config_shows_dirty_files(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        settings = device.paths.config_dir / "settings.yml"
        settings.write_text("# changed\n")
        harness.select("Reset to Checkpoint")
        harness.select("Config")
        assert "settings.yml * just now" in harness.text()
        snapshot()
        rows = harness.row_labels()
        assert "settings.yml *" in rows

    def test_factory_reset_config_restores_modified_file(
        self, harness: AppHarness, device: DeviceFixture
    ) -> None:
        settings = device.paths.config_dir / "settings.yml"
        settings.write_text("# changed\n")
        harness.select("Factory Reset")
        harness.select("Config")
        harness.select("settings.yml")
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK)  # Yes
        harness.drain()
        harness.inject(InputEvent.CLICK)  # dismiss done
        harness.inject()
        assert settings.read_text().startswith("bank: null")

    def test_factory_reset_config_txt_preserves_fitted_card(
        self, harness: AppHarness, device: DeviceFixture
    ) -> None:
        cfg = device.paths.boot_firmware_dir / "config.txt"
        cfg.write_text(cfg.read_text().replace("gpu_mem=16", "gpu_mem=128"))
        harness.select("Factory Reset")
        harness.select("Config")
        harness.select("config.txt")
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK)
        harness.drain()
        harness.inject(InputEvent.CLICK)
        harness.inject()
        restored = cfg.read_text()
        assert "gpu_mem=16" in restored
        assert "\ndtoverlay=iqaudio-codec\n" in restored

    def test_checkpoint_pedalboards_shows_stamped_dirty(
        self, harness: AppHarness, device: DeviceFixture
    ) -> None:
        manifest = device.paths.pedalboards_dir / "Guitar.pedalboard" / "manifest.ttl"
        manifest.write_text("# changed again\n")
        harness.select("Reset to Checkpoint")
        harness.select("Pedalboards")
        rows = harness.row_labels()
        assert "Guitar.pedalboard" in rows
        assert "default.pedalboard" not in rows

    def test_factory_pedalboards_lists_all(
        self, harness: AppHarness, snapshot: Callable[..., None]
    ) -> None:
        harness.select("Factory Reset")
        harness.select("Pedalboards")
        assert "Guitar.pedalboard just now\nAllEq.pedalboard factory" in harness.text()
        snapshot()
        assert set(harness.row_labels()) == {
            "Guitar.pedalboard",
            "AllEq.pedalboard",
            "default.pedalboard",
        }

    def test_checkpoint_pedalboard_rollback_restores_stamp(
        self, harness: AppHarness, device: DeviceFixture
    ) -> None:
        manifest = device.paths.pedalboards_dir / "Guitar.pedalboard" / "manifest.ttl"
        assert manifest.read_text() == "# user preset\n"
        manifest.write_text("# changed again\n")
        harness.select("Reset to Checkpoint")
        harness.select("Pedalboards")
        harness.select("Guitar.pedalboard")
        harness.inject(InputEvent.RIGHT, InputEvent.CLICK)
        harness.drain()
        harness.inject(InputEvent.CLICK)
        harness.inject()
        assert manifest.read_text() == "# user preset\n"


class TestServiceRestarts:
    def _wait(
        self, harness: AppHarness, predicate: Callable[[], bool], timeout: float = 3.0
    ) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            harness._flush()
            if predicate():
                return
            time.sleep(0.02)
        raise TimeoutError("condition not reached")

    def test_restart_jack_success_snapshot(
        self, harness: AppHarness, snapshot: Callable[..., None]
    ) -> None:
        harness.select("Restart Jack")
        self._wait(
            harness,
            lambda: (m := harness._menu()) is not None
            and m._state == "CONFIRM",
        )
        assert "Jack restarted OK. OK" in harness.text()
        snapshot()
        harness.inject(InputEvent.CLICK)
        menu = harness._menu()
        assert menu is not None and menu._state == "LIST"

    def test_restart_jack_failure_shows_states(
        self, harness: AppHarness, device: DeviceFixture, snapshot: Callable[..., None]
    ) -> None:
        device.set_service("jack", "failed", "exit-code")
        device.set_journal("jack", ["ALSA: cannot find card", "JACK: server failed"])
        harness.select("Restart Jack")
        self._wait(harness, lambda: len(harness.app._screen_stack) >= 2)
        assert "jack: failed <--\nALSA: cannot find card\nJACK: server failed" in harness.text()
        snapshot()
        screen = harness.app.current_screen()
        assert isinstance(screen, MenuScreen) and "Failed" in screen._title
        labels = harness.nav_labels()
        assert "BACK" in labels and "RETRY" in labels
        harness.select("BACK")
        assert len(harness.app._screen_stack) == 1


class TestCrashAndLogView:
    @pytest.fixture
    def crash(
        self,
        device: DeviceFixture,
        fake_display: FakeDisplayBackend,
        fake_input: FakeInputBackend,
    ) -> Iterator[AppHarness]:
        device.make_initialised_pedalboards()
        harness, app = _crash_harness(device, display=fake_display, inp=fake_input)
        yield harness  # type: ignore[misc]
        app.cleanup()

    def test_crash_screen_snapshot(
        self, crash: AppHarness, snapshot: Callable[..., None]
    ) -> None:
        crash.inject()
        assert "mod-ala-pi-stomp: crashed <--" in crash.text()
        assert "ValueError: invalid pedalboard format" in crash.text()
        snapshot("resume_focused")
        assert "RESUME" in crash.nav_labels()
        assert "RECOVERY" in crash.nav_labels()
        crash.inject(InputEvent.RIGHT)
        snapshot("recovery_focused")

    def test_crash_textarea_scrolls_with_tweak(
        self, crash: AppHarness, snapshot: Callable[..., None]
    ) -> None:
        crash.inject()
        assert "ERROR:root:Failed to load pedalboard: │\n" in crash.text()
        snapshot("selected")
        crash.inject(InputEvent.TWEAK1_RIGHT)
        assert ":root:Failed to load pedalboard: Beths│\n" in crash.text()
        snapshot("scrolled")
        crash.inject(InputEvent.TWEAK1_LEFT)
        assert "ERROR:root:Failed to load pedalboard: │\n" in crash.text()
        snapshot("back")

    def test_crash_click_opens_log_view_and_back(
        self, crash: AppHarness, snapshot: Callable[..., None]
    ) -> None:
        crash.inject()
        crash.inject(InputEvent.CLICK)
        crash.inject()
        assert isinstance(crash.app.current_screen(), LogViewScreen)
        assert crash.text().startswith("Crash Log ← Back\nINFO:root:")
        snapshot("log_view")
        crash.inject(InputEvent.RIGHT)
        crash.inject(InputEvent.TWEAK1_RIGHT)
        assert ":root:Failed to load pedalboard: Beths\n" in crash.text()
        snapshot("log_view_scrolled")
        crash.inject(InputEvent.LONG_CLICK)
        assert isinstance(crash.app.current_screen(), CrashScreen)
        assert crash.text().startswith("pi-Stomp! Crash ♫ Exit\n")
        snapshot("back")

    def test_crash_log_view_header_back(
        self, crash: AppHarness, snapshot: Callable[..., None]
    ) -> None:
        crash.inject()
        crash.inject(InputEvent.CLICK)
        crash.inject()
        screen = crash.app.current_screen()
        assert isinstance(screen, LogViewScreen)
        for _ in range(len(screen._lines)):
            crash.inject(InputEvent.LEFT)
        assert crash.text().startswith("Crash Log ← Back\n")
        snapshot("header")
        crash.inject(InputEvent.CLICK)
        assert isinstance(crash.app.current_screen(), CrashScreen)

    @pytest.mark.parametrize(
        ("journal", "result", "reason", "noise"),
        [
            ("crash-loop", "exit-code", "x42-eq is missing from", "Triggering OnFailure"),
            ("timeout-after-crash", "timeout", "Failed with result 'timeout'.", "x42-eq"),
        ],
        ids=["crash-loop", "timeout-after-crash"],
    )
    def test_crash_screen_shows_only_why_it_failed(
        self,
        device: DeviceFixture,
        fake_display: FakeDisplayBackend,
        fake_input: FakeInputBackend,
        snapshot: Callable[..., None],
        journal: str,
        result: str,
        reason: str,
        noise: str,
    ) -> None:
        device.set_service("mod-ala-pi-stomp", "failed", result)
        device.replay_journal(journal)
        harness, app = _open_crash_screen(device, fake_display, fake_input)
        assert reason in harness.text()
        assert noise not in harness.text()
        snapshot("crash")
        harness.inject(InputEvent.CLICK)
        harness.inject()
        screen = app.current_screen()
        assert isinstance(screen, LogViewScreen)
        assert any(noise in line for line in screen._lines)
        app.cleanup()

    def test_crash_without_log_says_so(self, device: DeviceFixture) -> None:
        device.set_service("jack", "failed", "exit-code")
        crash_info = CrashInfo(
            boot_mode=BootMode.CRASH_RECOVERY,
            failed_service="jack",
            crash_log="",
            crash_log_full="",
            service_states={"jack": "failed"},
            service_results={"jack": "exit-code"},
        )
        display = FakeDisplayBackend()
        inp = FakeInputBackend()
        backends = make_real_backends(device.paths, display=display, input=inp)
        app = RecoveryAppCore(backends, crash_info, device.paths)
        app.init()
        screen = app.current_screen()
        assert isinstance(screen, CrashScreen)
        assert NO_LOG_MESSAGE in [row.prefix for row in screen._rows]
        app.cleanup()

    def test_activating_race_shows_crashed(self, device: DeviceFixture) -> None:
        _, app = _crash_harness(device, failed_unit="mod-host")
        try:
            app._screen_stack.clear()
            app._show_main_menu()
            crash_info = CrashInfo(
                boot_mode=BootMode.CRASH_RECOVERY,
                failed_service="mod-host",
                crash_log="mod-host: jack backend gone",
                crash_log_full="mod-host: jack backend gone",
                service_states={
                    "jack": "active",
                    "mod-host": "activating",
                    "mod-ui": "inactive",
                    "mod-ala-pi-stomp": "inactive",
                },
                service_results={
                    "jack": "success",
                    "mod-host": "exit-code",
                    "mod-ui": "success",
                    "mod-ala-pi-stomp": "success",
                },
            )
            display = FakeDisplayBackend()
            inp = FakeInputBackend()
            backends = make_real_backends(device.paths, display=display, input=inp)
            app2 = RecoveryAppCore(backends, crash_info, device.paths)
            app2.init()
            h2 = AppHarness(app2, display, inp)
            h2.inject()
            menu = h2._menu()
            assert menu is not None
            prefixes = [row.prefix for row in menu._rows if row.prefix]
            assert any("mod-host: crashed" in p and "<--" in p for p in prefixes)
            assert any("jack: active" in p for p in prefixes)
            assert any("mod-ui: inactive" in p for p in prefixes)
            app2.cleanup()
        finally:
            app.cleanup()
