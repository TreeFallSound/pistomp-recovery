"""The snapshot helpers: what passes, where two frames differ, and what a screen says."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from pistomp_recovery.ui.grid import COLS, ROWS, Canvas
from pistomp_recovery.ui.widgets.misc import Box
from tests.conftest import FakeDisplayBackend, assert_snapshot, screen_text

W, H = 320, 240


@pytest.fixture
def in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tests.conftest._SNAPSHOT_DIR", tmp_path)


def _solid(color: tuple[int, int, int]) -> Image.Image:
    return Image.new("RGB", (W, H), color)


@pytest.mark.usefixtures("in_tmp")
def test_identical_frames_pass() -> None:
    assert_snapshot(_solid((10, 20, 30)), "identical", update=True)
    assert_snapshot(_solid((10, 20, 30)), "identical")


@pytest.mark.usefixtures("in_tmp")
@pytest.mark.parametrize(
    ("box", "message"),
    [
        ((10, 20, 11, 21), "(10, 20)-(10, 20) [1x1px]"),
        ((50, 60, 90, 90), "(50, 60)-(89, 89) [40x30px]"),
        ((0, 0, W, H), "(0, 0)-(319, 239) [320x240px]"),
    ],
)
def test_mismatch_reports_dirty_rect(box: tuple[int, int, int, int], message: str) -> None:
    assert_snapshot(_solid((0, 0, 0)), "dirty", update=True)
    changed = _solid((0, 0, 0))
    changed.paste((255, 0, 0), box)
    with pytest.raises(AssertionError) as exc:
        assert_snapshot(changed, "dirty")
    assert message in str(exc.value)


def test_panel_shows_only_what_was_pushed() -> None:
    display = FakeDisplayBackend()
    display.update(None)
    Canvas(display.grid).fill(Box(0, 0, COLS, ROWS), "█")
    display.update([Box(1, 1, 1, 1)])
    before, after = display.frames
    assert after.getpixel((8, 16)) != before.getpixel((8, 16))
    assert after.getpixel((16, 16)) == before.getpixel((16, 16))


def test_text_of_a_dialog_leaves_out_what_is_behind_it() -> None:
    display = FakeDisplayBackend()
    canvas = Canvas(display.grid)
    canvas.text(Box(0, 0, COLS, 1), "Menu   title")
    assert screen_text(display.grid) == "Menu title"
    canvas.text(Box(0, 3, COLS, 1), "behind")
    canvas.fill(Box(4, 2, 12, 4))
    canvas.frame(Box(4, 2, 12, 4), style="double")
    canvas.text(Box(6, 3, 8, 1), "Are you")
    canvas.text(Box(6, 4, 8, 1), "sure?")
    assert screen_text(display.grid) == "Are you sure?"
