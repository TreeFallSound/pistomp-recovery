"""Rows for What's New: an install button, then what each update changes."""

from __future__ import annotations

import textwrap
import unicodedata
from collections.abc import Sequence

from pistomp_recovery.items import PackageUpdate, Row, Target
from pistomp_recovery.packages.changelog import PackageNotes
from pistomp_recovery.packages.versions import is_snapshot, version_label
from pistomp_recovery.ui.colors import ColorName
from pistomp_recovery.ui.grid import COLS

_WIDTH: int = COLS - 2
# Taller changes scroll in pieces, so that each piece fits on the screen.
_MAX_BLOCK_ROWS: int = 10

# Punctuation our CP437 font lacks.
_PLAIN = str.maketrans({"—": "-", "–": "-", "‘": "'", "’": "'", "“": '"', "”": '"', "…": "..."})


def notes_rows(notes: Sequence[PackageNotes], install: Target, skipped: str = "") -> list[Row]:
    rows: list[Row] = [Row((install,))]
    if skipped:
        rows.append(Row(prefix=skipped, prefix_color="warning"))
    for note in notes:
        rows.append(_heading(note.update, named=len(notes) > 1))
        rows += _body(note)
    return rows


def _heading(update: PackageUpdate, *, named: bool) -> Row:
    new = version_label(update.new_version)
    if update.old_version:
        old = version_label(update.old_version)
        spans: tuple[tuple[str, ColorName], ...] = (old, (" → ", "text_dim"), new)
    else:
        spans = (("New", "success"), (" ", "text"), new)
    if not named:
        return Row(spans=spans)
    if len(update.name) + 1 + sum(len(text) for text, _ in spans) > _WIDTH:
        spans = (new,)
    return Row(prefix=update.name, prefix_color="accent", spans=spans)


def _body(note: PackageNotes) -> list[Row]:
    new_version = note.update.new_version
    rows: list[Row] = []
    if is_snapshot(new_version):
        rows.append(Row(prefix=new_version, prefix_color="text_dim"))
        rows += _block("Unstable release of main.")
    if note.description:
        return rows + _block(note.description)
    for release in note.releases:
        if release.version != new_version:
            text, color = version_label(release.version)
            rows.append(Row(prefix=text, prefix_color=color))
        for change in release.changes:
            rows += _block(change, bullet="• ")
    if not note.available:
        rows += _block("Could not load the release notes.")
    elif not note.releases:
        rows += _block("No release notes.")
    return rows


def _block(text: str, bullet: str = "") -> list[Row]:
    lines = textwrap.wrap(
        _drawable(text), _WIDTH, initial_indent=bullet, subsequent_indent=" " * len(bullet)
    )
    return [
        Row(prefix=line, selectable=True, continues=i % _MAX_BLOCK_ROWS != 0)
        for i, line in enumerate(lines)
    ]


def _drawable(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.translate(_PLAIN))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))
