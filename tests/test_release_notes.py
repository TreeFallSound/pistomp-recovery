# pyright: reportPrivateUsage=false
"""Version labels, changelogs, and what apt's output means."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pistomp_recovery.items import PackageUpdate, Target
from pistomp_recovery.packages import versions
from pistomp_recovery.packages.apt_progress import AptProgress, Step
from pistomp_recovery.packages.changelog import PackageNotes, Release, releases_between
from pistomp_recovery.packages.failures import explain
from pistomp_recovery.packages.versions import version_label
from pistomp_recovery.ui.grid import COLS
from pistomp_recovery.ui.notes import _MAX_BLOCK_ROWS, notes_rows

_TORONTO = timezone(timedelta(hours=-5))


@pytest.mark.parametrize(
    ("version", "label"),
    [
        ("3.4.2-0", ("3.4.2-0", "text_dim")),
        ("1.9.22-10~pre3", ("1.9.22-10~pre3", "testing")),
        ("3.4.2-0+snap202612261516", ("Today 10:16", "unstable")),
        # Built after midnight UTC, still yesterday for the player.
        ("3.4.2-0+snap202612260130", ("Yesterday 20:30", "unstable")),
        ("1.0-3~pre1+snap202612221508", ("Dec 22", "unstable")),
        ("1.0-3+snap202512221508", ("Dec 22 2025", "unstable")),
        # The pedal's clock is behind.
        ("1.0-3+snap202612281508", ("Dec 28", "unstable")),
        ("1.0-3+snap999999999999", ("1.0-3+snap999999999999", "unstable")),
    ],
)
def test_version_label(
    version: str, label: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(versions, "_now", lambda: datetime(2026, 12, 26, 11, 0, tzinfo=_TORONTO))
    assert version_label(version) == label


CHANGELOG = """\
app (3) trixie; urgency=medium

  * Snapshot of pi-gen-pistomp c5e8b9fd716d.

 -- pi-gen-pistomp <noreply@github.com>  Fri, 25 Dec 2026 20:51:00 +0000

app (2) trixie; urgency=medium

  * One change,
    on two lines.
  * Another.

 -- A <a@b>  Thu, 24 Dec 2026 20:51:00 +0000

app (2~pre1) trixie; urgency=medium

  * Only the pre-release said this.

 -- A <a@b>  Wed, 23 Dec 2026 20:51:00 +0000

app (1) trixie; urgency=medium

  * Already installed.

 -- A <a@b>  Tue, 22 Dec 2026 20:51:00 +0000
"""


def test_releases_between_are_those_the_pedal_lacks() -> None:
    pre = Release("2~pre1", ("Only the pre-release said this.",))
    two = Release("2", ("One change, on two lines.", "Another."))
    assert releases_between(CHANGELOG, "1", "3") == (two, pre)
    assert releases_between(CHANGELOG, "2~pre1", "2") == (two,)
    assert releases_between(CHANGELOG, "2", "3") == ()
    assert releases_between("not a changelog", "1", "2") == ()


def _steps(*lines: str) -> tuple[list[Step], list[str]]:
    steps: list[Step] = []
    output: list[str] = []
    progress = AptProgress(steps.append, output.append)
    for line in lines:
        progress(line)
    return steps, output


def test_download_steps() -> None:
    steps, output = _steps(
        "2 upgraded, 1 newly installed, 0 to remove and 5 not upgraded.",
        "Need to get 3150 kB of archives.",
        "dlstatus:2:50.0000:Retrieving file 2 of 3 (8s remaining)",
    )
    assert steps == [Step("Downloading", 0.5, "2 of 3, 3150 kB")]
    assert len(output) == 2


def test_install_counts_each_pass_over_the_packages() -> None:
    steps, output = _steps(
        "2 upgraded, 0 newly installed, 0 to remove and 5 not upgraded.",
        "pmstatus:dpkg-exec:0.0000:Running dpkg",
        "(Reading database ... 5%",
        "pmstatus:app:0.0000:Preparing app (arm64)",
        "pmstatus:app:10.0000:Unpacking app (arm64)",
        "pmstatus:lib:20.0000:Preparing lib (arm64)",
        "Setting up app (2) ...",
        "pmstatus:app:60.0000:Preparing to configure app (arm64)",
        "pmstatus:lib:90.0000:Installed lib (arm64)",
        "pmstatus:man-db:95.0000:Running post-installation trigger man-db",
    )
    assert [(s.title, s.detail) for s in steps] == [
        ("Installing app", "1 of 2"),
        ("Installing app", "1 of 2"),
        ("Installing lib", "2 of 2"),
        ("Setting up app", "1 of 2"),
        ("Setting up lib", "2 of 2"),
        ("Finishing", ""),
    ]
    assert output[-1] == "Setting up app (2) ..."


@pytest.mark.parametrize(
    ("output", "reason"),
    [
        (["E: You don't have enough free space in /var/cache/."], "Not enough space."),
        (["E: Failed to fetch http://x  Could not resolve 'x'"], "Lost the connection."),
        (
            ["Errors were encountered while processing:", " app", "E: Sub-process"],
            "Could not set up app.",
        ),
        (
            [
                "Errors were encountered while processing:",
                " /var/cache/apt/archives/app_2.deb",
                "cannot copy: No space left on device",
            ],
            "Not enough space.",
        ),
        (
            [
                "dpkg-deb: error: <decompress> subprocess was killed by signal (Killed)",
                "Errors were encountered while processing:",
                " /var/cache/apt/archives/app_2.deb",
                "E: Sub-process /usr/bin/dpkg returned an error code (1)",
            ],
            "Ran out of memory.",
        ),
        (["E: Something new"], ""),
        ([], ""),
    ],
)
def test_explain(output: list[str], reason: str) -> None:
    assert explain(output) == reason


def test_notes_fit_the_screen_and_long_changes_scroll_in_pieces() -> None:
    update = PackageUpdate("libfluidsynth2-compat", "2.3.4-3~pre1", "2.3.4-4~pre1")
    long_change = "Déjà “vu” — " + "word " * 120
    notes = [PackageNotes(update, (Release("2.3.4-4~pre1", (long_change,)),))] * 2
    rows = notes_rows(notes, Target("Install", lambda: None))
    # The old version gives way when the name and both versions don't fit.
    assert rows[1].spans == (("2.3.4-4~pre1", "testing"),)
    assert rows[2].prefix.startswith("• Deja \"vu\" - word")
    assert all(len(row.prefix) <= COLS - 2 for row in rows)
    stops = [i for i, row in enumerate(rows) if row.selectable and not row.continues]
    assert len(stops) > 2
    assert all(b - a <= _MAX_BLOCK_ROWS + 1 for a, b in zip(stops, stops[1:]))
