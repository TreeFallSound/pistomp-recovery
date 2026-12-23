"""Stamping or rolling back one pedalboard must leave every other board alone."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from pistomp_recovery import git_util
from pistomp_recovery.device import DevicePaths
from pistomp_recovery.facet import RollbackTarget
from pistomp_recovery.pedalboards import PedalboardFacet

A = "A.pedalboard"
B = "B.pedalboard"


@pytest.fixture
def facet(tmp_path: Path) -> PedalboardFacet:
    facet = PedalboardFacet(DevicePaths(tmp_path))
    for name in (A, B):
        _write(facet, name, "factory")
    facet.init()
    for name in (A, B):
        _write(facet, name, "good")
    facet.stamp()
    return facet


def _file(facet: PedalboardFacet, name: str) -> Path:
    return facet.path / name / "manifest.ttl"


def _write(facet: PedalboardFacet, name: str, text: str) -> None:
    _file(facet, name).parent.mkdir(parents=True, exist_ok=True)
    _file(facet, name).write_text(text)


def _dirty(facet: PedalboardFacet) -> set[str]:
    return {item.name for item in facet.list_items() if item.dirty}


@pytest.mark.parametrize("staged", [False, True])
def test_stamping_one_board_keeps_the_checkpoint_of_another(
    facet: PedalboardFacet, staged: bool
) -> None:
    _write(facet, A, "better")
    _write(facet, B, "broken")
    if staged:
        git_util.git("add", "-A", cwd=facet.path)

    assert facet.stamp_item(A) is not None

    assert _dirty(facet) == {B}
    facet.rollback(B, "stamp")
    assert _file(facet, B).read_text() == "good"
    assert _file(facet, A).read_text() == "better"


@pytest.mark.parametrize(("target", "expected"), [("stamp", "good"), ("factory", "factory")])
def test_rolling_back_one_board_keeps_the_checkpoint_of_another(
    facet: PedalboardFacet, target: RollbackTarget, expected: str
) -> None:
    _write(facet, A, "broken")
    _write(facet, B, "unsaved")

    facet.rollback(A, target)

    assert _file(facet, A).read_text() == expected
    assert _file(facet, B).read_text() == "unsaved"
    assert _dirty(facet) == {B}
    facet.rollback(B, "stamp")
    assert _file(facet, B).read_text() == "good"


def test_stamping_a_new_board(facet: PedalboardFacet) -> None:
    _write(facet, "New.pedalboard", "new")
    assert facet.stamp_item("New.pedalboard") is not None
    assert _dirty(facet) == set()


def test_stamping_a_deleted_board(facet: PedalboardFacet) -> None:
    shutil.rmtree(facet.path / A)
    assert facet.stamp_item(A) is not None
    assert git_util.git("status", "--porcelain", cwd=facet.path) == ""


def test_stamping_an_unknown_or_unchanged_board_commits_nothing(facet: PedalboardFacet) -> None:
    _write(facet, B, "unsaved")
    assert facet.stamp_item("Missing.pedalboard") is None
    assert facet.stamp_item(A) is None
    assert _dirty(facet) == {B}
