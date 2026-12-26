# pyright: reportPrivateUsage=false
"""Which sources.list.d files the restricted apt update refreshes.

The restricted update must cover every pistomp channel (`trixie` and, when the
device opted in, `trixie-testing`) while never re-hitting the big Debian/raspi
mirrors. It must ALSO never pull the pre-release suite onto a device that was
not flashed for it — which is guaranteed structurally by the fact that a
non-prerelease image simply never ships `pistomp-testing.list`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pistomp_recovery.packages.manager import pistomp_apt_source_files


def _touch(d: Path, name: str) -> None:
    (d / name).write_text("deb [arch=arm64] https://example/ trixie main\n")


def test_includes_both_pistomp_channels(tmp_path: Path) -> None:
    _touch(tmp_path, "pistomp.list")
    _touch(tmp_path, "pistomp-testing.list")
    _touch(tmp_path, "debian.sources")
    _touch(tmp_path, "raspi.sources")

    files = pistomp_apt_source_files(str(tmp_path))
    names = sorted(Path(f).name for f in files)

    assert names == ["pistomp-testing.list", "pistomp.list"]


def test_non_prerelease_image_excludes_testing(tmp_path: Path) -> None:
    # A production image ships only pistomp.list — no way to pull ~pre packages.
    _touch(tmp_path, "pistomp.list")
    _touch(tmp_path, "debian.sources")

    files = pistomp_apt_source_files(str(tmp_path))
    names = [Path(f).name for f in files]

    assert names == ["pistomp.list"]
    assert all("testing" not in n for n in names)


def test_returns_absolute_paths(tmp_path: Path) -> None:
    _touch(tmp_path, "pistomp.list")
    files = pistomp_apt_source_files(str(tmp_path))
    assert files and all(Path(f).is_absolute() for f in files)


def test_missing_dir_is_empty(tmp_path: Path) -> None:
    assert pistomp_apt_source_files(str(tmp_path / "nope")) == []


def test_restricted_update_keeps_other_sources_indexes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Without List-Cleanup=0 apt deletes the Debian/raspi indexes, since their
    # sources are not part of the restricted run.
    import threading

    from pistomp_recovery.device import DevicePaths
    from pistomp_recovery.packages import manager

    paths = DevicePaths(tmp_path)
    sources = tmp_path / "etc/apt/sources.list.d"
    sources.mkdir(parents=True)
    (sources / "pistomp.list").write_text("deb [arch=arm64] https://example/ trixie main\n")
    commands: list[list[str]] = []

    def fake_stream(cmd: list[str], *_: object) -> bool:
        commands.append(cmd)
        return True

    monkeypatch.setattr(manager, "_stream", fake_stream)
    assert manager.AptManager(paths).sync_db_restricted(lambda _: None, threading.Event())

    [cmd] = commands
    assert cmd[0] == "sudo" and "update" in cmd
    # apt exits 0 by default when it can't reach a server.
    assert "APT::Update::Error-Mode=any" in cmd
    assert "APT::Get::List-Cleanup=0" in cmd
    assert any(arg.startswith("Dir::Etc::SourceParts=") for arg in cmd)


def test_scoped_apt_leaves_the_shared_cache_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A scoped run that writes pkgcache.bin makes every unscoped apt call
    # rebuild the full cache in memory (22 s on a Pi 3A+).
    import subprocess
    import threading

    from pistomp_recovery.device import DevicePaths
    from pistomp_recovery.packages import manager

    paths = DevicePaths(tmp_path)
    sources = tmp_path / "etc/apt/sources.list.d"
    sources.mkdir(parents=True)
    (sources / "pistomp.list").write_text("deb [arch=arm64] https://example/ trixie main\n")
    commands: list[list[str]] = []

    def fake_stream(cmd: list[str], *_: object) -> bool:
        commands.append(cmd)
        return True

    def fake_run(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        commands.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(manager, "_stream", fake_stream)
    monkeypatch.setattr(subprocess, "run", fake_run)
    mgr = manager.AptManager(paths)
    assert mgr.sync_db_restricted(lambda _: None, threading.Event())
    mgr.check_updates(("pi-stomp",))

    update, apt_list = commands[0], commands[1]
    assert apt_list[0] == "apt" and apt_list[-1] == "list"
    for cmd in (update, apt_list):
        assert "Dir::Cache::pkgcache=" in cmd
        assert "Dir::Cache::srcpkgcache=" in cmd
        assert any(arg.startswith("Dir::Etc::SourceParts=") for arg in cmd)
