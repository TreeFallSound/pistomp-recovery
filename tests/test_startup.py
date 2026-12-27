# pyright: reportPrivateUsage=false
from __future__ import annotations

import threading
from typing import Callable

import pytest

from pistomp_recovery import git_util
from pistomp_recovery.app import RecoveryAppCore
from pistomp_recovery.backends_real import make_real_backends
from pistomp_recovery.service import BootMode, CrashInfo
from tests.conftest import DeviceFixture, FakeDisplayBackend, FakeInputBackend


def test_menu_is_up_during_setup_and_exit_waits_for_it(
    device: DeviceFixture,
    fake_display: FakeDisplayBackend,
    snapshot: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    finish = threading.Event()

    def _slow_setup(*_: object) -> None:
        finish.wait(10)

    monkeypatch.setattr("pistomp_recovery.backends_real.register_default_facets", _slow_setup)
    app = RecoveryAppCore(
        make_real_backends(device.paths, display=fake_display, input=FakeInputBackend()),
        CrashInfo(BootMode.USER_RECOVERY, None, "", "", {}),
        device.paths,
    )
    app.init()
    assert len(fake_display.frames) == 1
    snapshot("first_frame")

    leaving = threading.Thread(target=app.cleanup)
    leaving.start()
    leaving.join(0.1)
    assert leaving.is_alive()
    finish.set()
    leaving.join(10)
    assert not leaving.is_alive()


def test_changing_the_audio_card_first_still_records_the_factory_one(
    device: DeviceFixture,
) -> None:
    config = device.paths.boot_firmware_dir / "config.txt"
    before = config.read_text()
    device.write("/usr/lib/pistomp/alsa/seed.sh", "#!/bin/sh\n").chmod(0o755)
    data = make_real_backends(device.paths, input=FakeInputBackend()).data
    assert data.change_audio_card("hifiberry-dacplusadc")
    assert config.read_text() != before
    repo = device.paths.recovery_dir / "system.git"
    assert git_util.git("show", "factory:config.txt", cwd=repo) == before.strip()
