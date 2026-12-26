"""Switching the pistomp apt channel: which lists to write, and what to revert."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from pistomp_recovery.packages import debversion
from pistomp_recovery.packages.channel import (
    current_channel,
    plan_revert,
    source_changes,
)
from pistomp_recovery.packages.manager import AptManager, offered_versions

STABLE_LINE = "deb [arch=arm64 trusted=yes] https://example.github.io/pi-gen-pistomp trixie main\n"


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("1.0", "1.0-0", 0),
        ("1.0~", "1.0", -1),
        ("0.1.0-pistomp3", "0.1.0-pistomp10", -1),
        ("1.01", "1.1", 0),
        ("1.0a", "1.0+", -1),
        ("1:0.9", "2.0", 1),
        # The three channels' version shapes for one package.
        ("1.9.22-8", "1.9.22-9~pre1", -1),
        ("1.9.22-9~pre1", "1.9.22-9~pre1+snap202612150517", -1),
        ("1.9.22-9~pre1+snap202612150517", "1.9.22-9", -1),
        ("3.4.0-0+snap202612150517", "3.4.0-0", 1),
    ],
)
def test_compare(a: str, b: str, expected: int) -> None:
    assert debversion.compare(a, b) == expected
    assert debversion.compare(b, a) == -expected


def _sources(tmp_path: Path, *extra: str) -> Path:
    (tmp_path / "pistomp.list").write_text(STABLE_LINE)
    (tmp_path / "debian.sources").write_text("Types: deb\n")
    for name in extra:
        (tmp_path / name).write_text("deb x y z\n")
    return tmp_path


def test_current_channel(tmp_path: Path) -> None:
    assert current_channel(tmp_path) is None
    _sources(tmp_path)
    assert current_channel(tmp_path) == "stable"
    (tmp_path / "pistomp-testing.list").write_text("")
    assert current_channel(tmp_path) == "testing"
    (tmp_path / "pistomp-unstable.list").write_text("")
    assert current_channel(tmp_path) == "unstable"


def test_unstable_writes_both_suites_from_the_stable_line(tmp_path: Path) -> None:
    changes = source_changes(_sources(tmp_path), "unstable")
    assert changes is not None
    assert changes.remove == []
    assert changes.write == {
        tmp_path / "pistomp-testing.list": STABLE_LINE.replace(" trixie ", " trixie-testing "),
        tmp_path / "pistomp-unstable.list": STABLE_LINE.replace(" trixie ", " trixie-unstable "),
    }


def test_stable_removes_only_existing_extra_lists(tmp_path: Path) -> None:
    changes = source_changes(_sources(tmp_path, "pistomp-testing.list"), "stable")
    assert changes is not None
    assert changes.write == {}
    assert changes.remove == [tmp_path / "pistomp-testing.list"]


def test_testing_from_unstable_drops_unstable(tmp_path: Path) -> None:
    sources = _sources(tmp_path, "pistomp-testing.list", "pistomp-unstable.list")
    changes = source_changes(sources, "testing")
    assert changes is not None
    assert list(changes.write) == [tmp_path / "pistomp-testing.list"]
    assert changes.remove == [tmp_path / "pistomp-unstable.list"]


def test_line_without_options(tmp_path: Path) -> None:
    (tmp_path / "pistomp.list").write_text("# mirror\ndeb http://mirror.local/apt trixie main\n")
    changes = source_changes(tmp_path, "testing")
    assert changes is not None
    assert changes.write == {
        tmp_path / "pistomp-testing.list": "deb http://mirror.local/apt trixie-testing main\n"
    }


def test_no_stable_list_means_no_changes(tmp_path: Path) -> None:
    assert source_changes(tmp_path, "testing") is None
    (tmp_path / "pistomp.list").write_text("# nothing here\n")
    assert source_changes(tmp_path, "testing") is None


def test_plan_revert_from_unstable_to_stable() -> None:
    plan = plan_revert(
        installed={
            "jack2-pistomp": "1.9.22-9~pre1+snap202612150517",
            "pi-stomp": "3.4.0-0+snap202612150517",
            "mod-ui": "3.0-17",
            "fresh-pkg": "1.0-1~pre1",
            "absent": "not-installed",
        },
        offered={
            "jack2-pistomp": {"1.9.22-8"},
            "pi-stomp": {"3.4.0-0"},
            "mod-ui": {"3.0-17"},
            "absent": {"1.0-1"},
        },
    )
    assert plan.reinstall == {"jack2-pistomp": "1.9.22-8", "pi-stomp": "3.4.0-0"}
    assert plan.stranded == ("fresh-pkg",)


def test_plan_revert_picks_highest_offered_and_leaves_older_installs() -> None:
    plan = plan_revert(
        installed={"a": "2.0-1~pre3", "b": "1.0-1"},
        offered={"a": {"1.0-1", "2.0-1~pre1", "1.5-1"}, "b": {"1.0-2"}},
    )
    # b is merely behind: that is an update, not a revert.
    assert plan.reinstall == {"a": "2.0-1~pre1"}
    assert plan.stranded == ()


def test_plan_revert_reinstalls_modified_packages() -> None:
    plan = plan_revert(
        installed={"same": "1.0-1", "behind": "1.0-1", "newer": "2.0-1", "gone": "1.0-1"},
        offered={"same": {"1.0-1", "1.0-2"}, "behind": {"1.0-2"}, "newer": {"1.0-1"}},
        modified={"same", "behind", "newer", "gone"},
    )
    assert plan.reinstall == {"same": "1.0-1", "behind": "1.0-2", "newer": "1.0-1"}
    assert plan.stranded == ("gone",)


@pytest.mark.parametrize(
    ("line", "modified"),
    [
        ("??5??????   /opt/pistomp/pi-stomp/modalapistomp.py", True),
        ("missing     /lib/systemd/system/mod-ala-pi-stomp.service", True),
        ("??5?????? c /etc/modprobe.d/rpi-brcmfmac.conf", False),
        ("missing   c /etc/modprobe.d/rpi-brcmfmac.conf", False),
        ("??5??????   /opt/pistomp/venvs/pi-stomp/bin/f2py", False),
        ("missing     /opt/pistomp/venvs/mod-ui/lib/python3.11/__pycache__/six.pyc", False),
        ("missing     /opt/pistomp/venvs/mod-ui/lib/python3.11/__pycache__", False),
        ("missing     /usr/share/man/man1/jackd.1.gz", False),
        ("", False),
    ],
)
def test_verify_ignores_drift_every_device_has(
    line: str, modified: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        out = line if args[0] == "dpkg" else "pi-stomp\tii \t1.0-1\n"
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    assert AptManager().verify_packages(("pi-stomp",)) == (("pi-stomp",) if modified else ())


def _suite(lists: Path, suite: str, origin: str, packages: dict[str, str]) -> None:
    prefix = f"example.github.io_pi-gen-pistomp_dists_{suite}"
    (lists / f"{prefix}_Release").write_text(f"Origin: {origin}\nSuite: {suite}\n")
    body = "".join(f"Package: {n}\nVersion: {v}\n\n" for n, v in packages.items())
    (lists / f"{prefix}_main_binary-arm64_Packages").write_text(body)


def test_offered_versions_spans_every_suite_of_the_origin(tmp_path: Path) -> None:
    _suite(tmp_path, "trixie", "pistomp", {"pi-stomp": "3.4.0-0", "mod-ui": "3.0-17"})
    _suite(tmp_path, "trixie-testing", "pistomp", {"pi-stomp": "3.5.0-0~pre1"})
    _suite(tmp_path, "trixie-debian", "Debian", {"pi-stomp": "9.9-9"})

    assert offered_versions("pistomp", str(tmp_path)) == {
        "pi-stomp": {"3.4.0-0", "3.5.0-0~pre1"},
        "mod-ui": {"3.0-17"},
    }
    assert AptManager().discover_packages("pistomp", str(tmp_path)) == ("mod-ui", "pi-stomp")
