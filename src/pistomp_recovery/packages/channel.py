"""The pistomp apt channel a device follows, and moving it to another.

A device's channel is the set of pistomp lists in sources.list.d. Each suite
is a superset of the one before it, and a device lists its own suite and every
suite below it:

  stable    pistomp.list                        trixie
  testing   + pistomp-testing.list              trixie-testing
  unstable  + pistomp-unstable.list             trixie-unstable

apt never downgrades on its own, so leaving a channel also means reinstalling
every package whose installed version the new channel does not offer. Files
copied over a package (deploy.sh) leave its version alone, so modified packages
are reinstalled too.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path

from pistomp_recovery.packages import debversion

CHANNELS: tuple[str, ...] = ("stable", "testing", "unstable")
CHANNEL_LABELS: dict[str, str] = {"stable": "Stable", "testing": "Testing", "unstable": "Unstable"}

STABLE_LIST: str = "pistomp.list"
_SUITE_LISTS: dict[str, str] = {
    "testing": "pistomp-testing.list",
    "unstable": "pistomp-unstable.list",
}

# deb [options] URI SUITE COMPONENT...
_DEB_LINE = re.compile(r"^(\s*deb\s+(?:\[[^\]]*\]\s+)?\S+\s+)(\S+)(\s+.*)$")


def current_channel(sources_dir: Path) -> str | None:
    """The channel the lists in ``sources_dir`` select, or None without pistomp.list."""
    if not (sources_dir / STABLE_LIST).exists():
        return None
    if (sources_dir / _SUITE_LISTS["unstable"]).exists():
        return "unstable"
    if (sources_dir / _SUITE_LISTS["testing"]).exists():
        return "testing"
    return "stable"


def _suite_line(stable_list: str, suffix: str) -> str | None:
    for line in stable_list.splitlines():
        m = _DEB_LINE.match(line)
        if m:
            return f"{m.group(1)}{m.group(2)}-{suffix}{m.group(3)}\n"
    return None


@dataclass(frozen=True)
class SourceChanges:
    write: dict[Path, str]
    remove: list[Path]


def source_changes(sources_dir: Path, channel: str) -> SourceChanges | None:
    """The list files to write and remove so ``sources_dir`` selects ``channel``.

    The extra suites reuse pistomp.list's URI, options and component, so a
    device pointed at a fork or mirror stays on it. None when pistomp.list is
    missing or has no deb line to derive from.
    """
    try:
        stable = (sources_dir / STABLE_LIST).read_text()
    except OSError:
        return None
    wanted = CHANNELS[1 : CHANNELS.index(channel) + 1]
    write: dict[Path, str] = {}
    remove: list[Path] = []
    for suite, name in _SUITE_LISTS.items():
        path = sources_dir / name
        if suite in wanted:
            line = _suite_line(stable, suite)
            if line is None:
                return None
            write[path] = line
        elif path.exists():
            remove.append(path)
    return SourceChanges(write, remove)


@dataclass(frozen=True)
class RevertPlan:
    # name -> version to install: the highest the channel offers.
    reinstall: dict[str, str] = field(default_factory=dict[str, str])
    # Installed, but the channel offers no version at all; left as is, since
    # removing one could take its dependents with it.
    stranded: tuple[str, ...] = ()


def plan_revert(
    installed: dict[str, str],
    offered: dict[str, set[str]],
    modified: Collection[str] = (),
) -> RevertPlan:
    """Which installed packages sit above everything the channel offers, or are
    in ``modified``: their files no longer match the version dpkg records.
    """
    reinstall: dict[str, str] = {}
    stranded: list[str] = []
    for name, version in sorted(installed.items()):
        if version == "not-installed":
            continue
        versions = offered.get(name)
        if not versions:
            stranded.append(name)
            continue
        if version in versions:
            if name in modified:
                reinstall[name] = version
            continue
        best = debversion.highest(versions)
        if name in modified or debversion.compare(version, best) > 0:
            reinstall[name] = best
    return RevertPlan(reinstall, tuple(stranded))
