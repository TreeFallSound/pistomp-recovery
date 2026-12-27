"""What an update changes, from Debian changelogs."""

from __future__ import annotations

import re
from dataclasses import dataclass

from pistomp_recovery.items import PackageUpdate
from pistomp_recovery.packages.debversion import compare

_ENTRY = re.compile(r"^\S+ \((?P<version>[^)]+)\)[^\n]*\n(?P<body>.*?)^ -- ", re.M | re.S)
_BULLET = re.compile(r"^  \* ", re.M)
# The entry the package build adds to a snapshot; it says nothing about the change.
_SNAPSHOT_ENTRY = "Snapshot of pi-gen-pistomp"


@dataclass(frozen=True)
class Release:
    """One changelog entry."""

    version: str
    changes: tuple[str, ...]


@dataclass(frozen=True)
class PackageNotes:
    """What installing one update brings."""

    update: PackageUpdate
    releases: tuple[Release, ...] = ()
    # What a new package is for, since it has no changes to list.
    description: str = ""
    # False when the changelog could not be fetched.
    available: bool = True


def releases_between(text: str, old: str, new: str) -> tuple[Release, ...]:
    """The entries of changelog ``text`` after version ``old``, up to ``new``, newest first."""
    found: list[Release] = []
    for m in _ENTRY.finditer(text):
        if compare(m["version"], new) > 0:
            continue
        if compare(m["version"], old) <= 0:
            break
        changes = tuple(" ".join(change.split()) for change in _BULLET.split(m["body"])[1:])
        if changes and not changes[0].startswith(_SNAPSHOT_ENTRY):
            found.append(Release(m["version"], changes))
    return tuple(found)
