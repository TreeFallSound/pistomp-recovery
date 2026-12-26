from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from pistomp_recovery.ui.colors import ColorName


@dataclass
class Action:
    label: str
    callback: Callable[[], None]
    confirm: str | None = None


@dataclass(frozen=True)
class PackageUpdate:
    """An update on offer. ``old_version`` is "" for a package this pedal doesn't have."""

    name: str
    old_version: str
    new_version: str


@dataclass
class Item:
    name: str
    label: str
    dirty: bool
    right: str
    actions: list[Action]
    update: PackageUpdate | None = None


@dataclass(frozen=True)
class Target:
    """One selectable reticule within a :class:`Row`.

    A target is rendered as plain text; when selected it is drawn in reverse
    video (a light box with blue text) instead of literal ``[brackets]``.
    ``confirm`` text, if set, pops a No/Yes modal before ``on_select`` runs.
    ``info`` text, if set, pops an OK-only dismiss modal and then runs
    ``on_select``. ``confirm`` and ``info`` are mutually exclusive.
    Disabled targets render dimmed and are skipped during navigation.
    """

    label: str
    on_select: Callable[[], object]
    confirm: str | None = None
    info: str | None = None
    enabled: bool = True


@dataclass(frozen=True)
class Row:
    """One text line of a menu: optional static ``prefix`` then N targets.

    Targets are joined visually by " | " separators, so a line like
    ``RESTART [JACK] | [MOD]`` is ``Row((Target("JACK", ...),
    Target("MOD", ...)), prefix="RESTART ")``. A plain single-action line is
    just ``Row((Target(...),))``. ``right`` is an optional right-aligned badge.

    ``separator=True`` renders the row dimmed and skips it during navigation.
    ``right_color`` is a key into :data:`pistomp_recovery.ui.colors.COLORS`
    used to render the right badge (defaults to ``"accent"``).

    ``selectable=True`` makes a row of text a navigation stop; rows after it with
    ``continues=True`` belong to the same stop. ``spans`` are pieces of text in
    their own colours, right-aligned after a ``prefix`` and left-aligned without.
    """

    targets: tuple[Target, ...] = field(default_factory=tuple)
    prefix: str = ""
    right: str = ""
    separator: bool = False
    selectable: bool = False
    right_color: ColorName = "accent"
    prefix_color: ColorName = "text"
    spans: tuple[tuple[str, ColorName], ...] = ()
    continues: bool = False
