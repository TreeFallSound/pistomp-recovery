from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tools import release


def _entries(*versions: str) -> str:
    return "".join(
        f"pistomp-recovery ({v}) trixie; urgency=medium\n\n  * Note.\n\n"
        " -- A <a@b.c>  Thu, 01 Jan 2026 00:00:00 +0000\n\n"
        for v in versions
    )


def _versions() -> list[str]:
    return [release.version(e) for e in release.split(release.CHANGELOG.read_text())]


@pytest.fixture
def changelog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "debian" / "changelog"
    path.parent.mkdir()
    monkeypatch.setattr(release, "ROOT", tmp_path)
    monkeypatch.setattr(release, "CHANGELOG", path)
    for argv in (
        ["init", "-q"],
        ["config", "user.name", "T"],
        ["config", "user.email", "t@example.com"],
        ["config", "commit.gpgsign", "false"],
    ):
        subprocess.run(["git", "-C", str(tmp_path), *argv], check=True)
    return path


@pytest.mark.parametrize(
    ("top", "pre", "new"),
    [
        ("0.1.0-41", False, "0.1.0-42"),
        ("0.1.0-41", True, "0.1.0-42~pre1"),
        ("0.1.0-42~pre2", True, "0.1.0-42~pre3"),
        ("0.1.0-42~pre2", False, "0.1.0-42"),
    ],
)
def test_cut(changelog: Path, top: str, pre: bool, new: str) -> None:
    changelog.write_text(_entries(top))
    assert release.cut(["Note."], pre) == new
    assert _versions() == [new, top]
    assert release.check() == []


def test_port(changelog: Path) -> None:
    changelog.write_text(_entries("0.1.0-41"))
    release.cut(["Fix."], pre=False)
    for argv in (["add", "-A"], ["commit", "-qm", "c"]):
        subprocess.run(["git", "-C", str(release.ROOT), *argv], check=True)

    changelog.write_text(_entries("0.1.0-42~pre1", "0.1.0-41"))
    assert release.port("HEAD") == (["0.1.0-42"], True)
    assert _versions() == ["0.1.0-42", "0.1.0-42~pre1", "0.1.0-41"]
    assert release.port("HEAD") == ([], False)
    assert release.cut(["Next."], pre=True) == "0.1.0-43~pre1"

    changelog.write_text(_entries("0.1.0-43~pre1", "0.1.0-41"))
    assert release.port("HEAD") == (["0.1.0-42"], False)
    assert _versions() == ["0.1.0-43~pre1", "0.1.0-42", "0.1.0-41"]


def test_check_rejects_entries_out_of_order(changelog: Path) -> None:
    changelog.write_text(_entries("0.1.0-41", "0.1.0-42~pre1"))
    assert release.check() != []
