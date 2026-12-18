"""Box unit tests — cell-rect geometry operations."""

from __future__ import annotations

from pistomp_recovery.ui.widgets.misc import Box


class TestBox:
    def test_union(self) -> None:
        a = Box(0, 0, 10, 10)
        b = Box(5, 5, 10, 10)
        assert a.union(b) == Box(0, 0, 15, 15)

    def test_clip(self) -> None:
        a = Box(0, 0, 10, 10)
        b = Box(5, 5, 10, 10)
        assert a.clip(b) == Box(5, 5, 5, 5)
        assert a.clip(Box(20, 20, 10, 10)) is None

    def test_is_empty(self) -> None:
        assert Box(0, 0, 0, 40).is_empty()
        assert Box(0, 0, 40, 0).is_empty()
        assert not Box(0, 0, 1, 1).is_empty()

    def test_right_bottom(self) -> None:
        b = Box(10, 20, 30, 40)
        assert b.right == 40
        assert b.bottom == 60
