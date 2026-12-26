from __future__ import annotations

import argparse
from pathlib import Path
from typing import Protocol, runtime_checkable

from pistomp_recovery.facet import Facet, all_facets, register_default_facets

# Every facet with a checkpoint; packages have none.
FACET_ORDER: tuple[str, ...] = ("pedalboards", "plugins", "config", "boot")


@runtime_checkable
class _ItemStamp(Protocol):
    def stamp_item(self, name: str) -> str | None: ...


def _stamp_item(facets: dict[str, Facet], facet_name: str, item: str) -> None:
    facet = facets.get(facet_name)
    if not isinstance(facet, _ItemStamp):
        return
    tag = facet.stamp_item(item)
    print(f"stamped {facet_name}/{item}" + (f": {tag[:8]}" if tag else ""))


def cmd_stamp(args: argparse.Namespace) -> None:
    """Stamp current state as known-good.

    ``<bundle>`` or ``--pedalboard`` stamps only that pedalboard, and ``--plugin`` only
    that plugin bundle. ``--facet`` (repeatable) stamps only the named facets; pi-stomp
    stamps boot and config once it runs on the current audio setup. With no argument,
    every facet is stamped.
    """
    facets = all_facets()
    pedalboard: str | None = args.pedalboard or args.bundle
    if pedalboard:
        _stamp_item(facets, "pedalboards", Path(pedalboard).name)
        return
    if args.plugin:
        _stamp_item(facets, "plugins", args.plugin)
        return
    wanted: list[str] = args.facet or list(FACET_ORDER)
    for name in FACET_ORDER:
        facet = facets.get(name)
        if name not in wanted or facet is None:
            continue
        tag = facet.stamp()
        print(f"stamped {name}" + (f": {tag[:8]}" if tag else ""))


def cmd_status(args: argparse.Namespace) -> None:
    """Show dirty state across all facets."""
    facets = all_facets()
    for name in FACET_ORDER:
        facet = facets.get(name)
        if facet is None:
            continue
        items = facet.list_items()
        if any(i.dirty for i in items):
            print(f"{name}:")
            for item in items:
                marker = " *" if item.dirty else ""
                print(f"  {item.label}{marker}  {item.right}")
        else:
            print(f"{name}: clean")


def main(args: list[str] | None = None) -> None:
    parser: argparse.ArgumentParser = argparse.ArgumentParser(description="pistomp stamp utility")
    sub = parser.add_subparsers(dest="command", required=True)

    stamp_parser = sub.add_parser("stamp", help="Stamp current state as known-good")
    stamp_parser.add_argument(
        "bundle",
        nargs="?",
        default=None,
        help="Pedalboard bundle path to stamp individually (positional form of --pedalboard)",
    )
    stamp_parser.add_argument(
        "--pedalboard",
        type=str,
        default=None,
        help="Pedalboard bundle path to stamp individually",
    )
    stamp_parser.add_argument(
        "--plugin",
        type=str,
        default=None,
        help="Plugin bundle dir name to stamp individually (appends to known-good set)",
    )
    stamp_parser.add_argument(
        "--facet",
        action="append",
        choices=FACET_ORDER,
        help="Stamp only this facet (repeatable)",
    )

    sub.add_parser("status", help="Show dirty state across all facets")

    parsed = parser.parse_args(args)

    register_default_facets()

    if parsed.command == "stamp":
        cmd_stamp(parsed)
    elif parsed.command == "status":
        cmd_status(parsed)


if __name__ == "__main__":
    main()
