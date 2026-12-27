# pyright: reportPrivateUsage=false
"""Undoing a failed install from the .debs already on the device."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path

import pytest

from pistomp_recovery.backends_real import RealDataBackend
from pistomp_recovery.device import DevicePaths
from pistomp_recovery.packages import manager as manager_module
from pistomp_recovery.packages.manager import AptManager

NEW = "not-installed"


class _Dpkg:
    """A scripted dpkg database: name -> (status, version). Installs update it from filenames."""

    def __init__(self, db: dict[str, tuple[str, str]], simulate: str = "") -> None:
        self.db = db
        self.simulate = simulate
        self.installed_debs: list[Path] = []
        self.removed: list[str] = []

    def run(self, cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        out = ""
        if cmd[0] == "dpkg-query":
            out = "".join(f"{n}\t{st} \t{v}\n" for n, (st, v) in self.db.items())
        elif "-s" in cmd:
            out = self.simulate
        elif "--remove" in cmd:
            self.removed = cmd[cmd.index("--remove") + 1 :]
            for name in self.removed:
                del self.db[name]
        elif "-i" in cmd:
            self.installed_debs = [Path(a) for a in cmd if a.endswith(".deb")]
            for deb in self.installed_debs:
                name, version, _arch = deb.name.split("_")
                self.db[name] = ("ii", version.replace("%3a", ":"))
        return subprocess.CompletedProcess(cmd, 0, out, "")


@pytest.fixture
def paths(tmp_path: Path) -> DevicePaths:
    paths = DevicePaths(tmp_path)
    paths.factory_debs_dir.mkdir(parents=True)
    paths.apt_cache_dir.mkdir(parents=True)
    return paths


def _use(monkeypatch: pytest.MonkeyPatch, dpkg: _Dpkg) -> _Dpkg:
    monkeypatch.setattr(subprocess, "run", dpkg.run)
    return dpkg


def test_versions_before_covers_everything_apt_would_touch(
    paths: DevicePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use(
        monkeypatch,
        _Dpkg(
            {"pi-stomp": ("ii", "1"), "jack2-pistomp": ("ii", "4"), "old": ("ii", "7")},
            "Reading package lists...\n"
            "Remv old [7]\n"
            "Inst jack2-pistomp [4] (5 pistomp:trixie [arm64])\n"
            "Inst brand-new (1 pistomp:trixie [arm64])\n"
            "Inst pi-stomp [1] (2 pistomp:trixie [arm64])\n"
            "Conf pi-stomp (2 pistomp:trixie [arm64])\n",
        ),
    )
    assert AptManager(paths).versions_before(["pi-stomp"]) == {
        "brand-new": NEW,
        "jack2-pistomp": "4",
        "old": "7",
        "pi-stomp": "1",
    }


def test_restores_the_old_version_not_the_newest_download(
    paths: DevicePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    for version in ("1.0-1", "1.0-1~pre1", "1.0-2"):
        (paths.apt_cache_dir / f"foo_{version}_arm64.deb").touch()
    dpkg = _use(monkeypatch, _Dpkg({"foo": ("iF", "1.0-2")}))

    assert AptManager(paths).restore({"foo": "1.0-1"}) == ()
    assert dpkg.installed_debs == [paths.apt_cache_dir / "foo_1.0-1_arm64.deb"]


def test_restores_changed_packages_together_from_either_folder(
    paths: DevicePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    (paths.factory_debs_dir / "foo_1_arm64.deb").touch()
    (paths.apt_cache_dir / "bar_1%3a1_all.deb").touch()
    (paths.apt_cache_dir / "same_1_all.deb").touch()
    dpkg = _use(
        monkeypatch, _Dpkg({"foo": ("iF", "2"), "bar": ("ii", "1:2"), "same": ("ii", "1")})
    )

    assert AptManager(paths).restore({"foo": "1", "bar": "1:1", "same": "1"}) == ()
    assert {deb.name for deb in dpkg.installed_debs} == {"foo_1_arm64.deb", "bar_1%3a1_all.deb"}


def test_reports_a_package_with_no_saved_copy(
    paths: DevicePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    (paths.apt_cache_dir / "foo_2_arm64.deb").touch()
    dpkg = _use(monkeypatch, _Dpkg({"foo": ("iF", "2")}))

    assert AptManager(paths).restore({"foo": "1"}) == ("foo",)
    assert dpkg.installed_debs == []


def test_removes_a_new_package_only_if_it_is_broken(
    paths: DevicePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    dpkg = _use(monkeypatch, _Dpkg({"broken": ("iF", "1"), "fine": ("ii", "1")}))

    assert AptManager(paths).restore({"broken": NEW, "fine": NEW, "never": NEW}) == ()
    assert dpkg.removed == ["broken"]


def test_keeps_a_package_that_was_already_broken(
    paths: DevicePaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    dpkg = _use(
        monkeypatch,
        _Dpkg({"pi-stomp": ("iF", "2")}, "Conf pi-stomp (2 pistomp:trixie [arm64])\n"),
    )
    manager = AptManager(paths)

    assert manager.restore(manager.versions_before(["pi-stomp"])) == ("pi-stomp",)
    assert dpkg.removed == []


@pytest.mark.parametrize(
    ("failed", "message"),
    [
        ((), "Old versions restored."),
        (("pi-stomp",), "Could not restore pi-stomp."),
        (("mod-ui", "pi-stomp"), "Could not restore 2 packages."),
    ],
)
def test_the_screen_says_whether_the_restore_worked(
    paths: DevicePaths, monkeypatch: pytest.MonkeyPatch, failed: tuple[str, ...], message: str
) -> None:
    manager = AptManager(paths)
    restored: list[dict[str, str]] = []

    def restore(before: dict[str, str]) -> tuple[str, ...]:
        restored.append(before)
        return failed

    def versions_before(names: list[str]) -> dict[str, str]:
        return {"pi-stomp": "1"}

    def succeed(*_: object) -> bool:
        return True

    def fail(*_: object) -> bool:
        return False

    def ready(*_: object) -> bool:
        return True

    monkeypatch.setattr(manager, "prepare", ready)
    monkeypatch.setattr(manager, "versions_before", versions_before)
    monkeypatch.setattr(manager, "download", succeed)
    monkeypatch.setattr(manager, "install", fail)
    monkeypatch.setattr(manager, "restore", restore)
    finished = threading.Event()
    last: list[tuple[str, str]] = []

    def progress(title: str, frac: float, status: str, done: bool, **_: object) -> None:
        if done:
            last.append((title, status))
            finished.set()

    RealDataBackend(manager, paths).install_packages(["pi-stomp"], progress, threading.Event())

    assert finished.wait(5)
    assert restored == [{"pi-stomp": "1"}]
    assert last == [("Install failed.", message)]


def test_installs_never_ask_or_remove(paths: DevicePaths, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[list[str]] = []

    def run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def stream(cmd: list[str], *_: object) -> bool:
        ran.append(cmd)
        return True

    def ignore(_: object) -> None:
        pass

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(manager_module, "_stream", stream)
    manager = AptManager(paths)
    manager.download(["foo"], ignore, ignore, threading.Event())
    manager.install(["foo"], ignore, ignore)
    manager.install_exact({"foo": "1"}, ignore, ignore)
    manager.install_version("foo", "1")
    assert len(ran) == 4
    for cmd in ran:
        assert "DEBIAN_FRONTEND=noninteractive" in cmd
        assert "DPKG_DEB_THREADS_MAX=1" in cmd
        assert "--no-remove" in cmd
        assert "Dpkg::Options::=--force-confold" in cmd


@pytest.mark.parametrize(("status", "repairs"), [("ii", False), ("iU", True)])
def test_prepare_repairs_only_what_an_interrupted_install_broke(
    paths: DevicePaths, monkeypatch: pytest.MonkeyPatch, status: str, repairs: bool
) -> None:
    dpkg = _Dpkg({"foo": (status, "1")})
    ran: list[list[str]] = []

    def run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        ran.append(cmd)
        return dpkg.run(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    assert AptManager(paths).prepare(lambda: None, threading.Event())
    assert any("--configure" in cmd for cmd in ran)
    assert any("--fix-broken" in cmd for cmd in ran) is repairs


def test_cancelling_lets_sudo_stop_apt() -> None:
    # SIGKILL would stop sudo and leave apt running behind it.
    script = "trap 'echo stopped; exit 1' TERM; echo ready; while :; do sleep 0.01; done"
    cancel = threading.Event()
    lines: list[str] = []

    def on_line(line: str) -> None:
        lines.append(line)
        cancel.set()

    assert not manager_module._stream(["sh", "-c", script], on_line, cancel)
    assert lines == ["ready"]
