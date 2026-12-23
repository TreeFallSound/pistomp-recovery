"""Tests for pistomp-stamp: which facets each form of ``stamp`` touches."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import patch

import pytest

from pistomp_recovery import stamp
from pistomp_recovery.facet import RollbackTarget, clear_facets, register_facet
from pistomp_recovery.items import Item


class _Facet:
    def __init__(self, name: str, log: list[str]) -> None:
        self.name = name
        self._log = log

    def init(self) -> None: ...

    def list_items(self) -> list[Item]:
        return []

    def stamp(self) -> str | None:
        self._log.append(self.name)
        return None

    def rollback(self, name: str, target: RollbackTarget) -> None: ...

    def remote_updates(self) -> list[Item]:
        return []


class _ItemFacet(_Facet):
    def stamp_item(self, name: str) -> str | None:
        self._log.append(f"{self.name}/{name}")
        return None


@pytest.fixture
def log() -> Generator[list[str], None, None]:
    calls: list[str] = []
    clear_facets()
    for name in stamp.FACET_ORDER:
        cls = _ItemFacet if name in ("pedalboards", "plugins") else _Facet
        register_facet(name, cls(name, calls))
    with patch.object(stamp, "register_default_facets"):
        yield calls
    clear_facets()


def test_no_argument_stamps_every_facet(log: list[str]) -> None:
    stamp.main(["stamp"])
    assert log == list(stamp.FACET_ORDER)


def test_facet_stamps_only_the_named_facets(log: list[str]) -> None:
    stamp.main(["stamp", "--facet", "config", "--facet", "boot"])
    assert log == ["config", "boot"]


def test_a_bundle_stamps_only_that_pedalboard(log: list[str]) -> None:
    stamp.main(["stamp", "/home/pistomp/data/.pedalboards/Beths.pedalboard"])
    assert log == ["pedalboards/Beths.pedalboard"]
    log.clear()
    stamp.main(["stamp", "--pedalboard", "Guitar.pedalboard"])
    assert log == ["pedalboards/Guitar.pedalboard"]


def test_a_plugin_stamps_only_that_plugin(log: list[str]) -> None:
    stamp.main(["stamp", "--plugin", "gx_amp.lv2"])
    assert log == ["plugins/gx_amp.lv2"]


def test_an_unknown_facet_is_refused(log: list[str]) -> None:
    for name in ("nope", "packages"):
        with pytest.raises(SystemExit):
            stamp.main(["stamp", "--facet", name])
    assert log == []
