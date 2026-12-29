"""Write debian/changelog, the only version source. Merging a new version to main releases it.

    uv run --no-project tools/release.py revision "Note." ...        # 41 or 42~pre2 -> 42
    uv run --no-project tools/release.py revision --pre "Note." ...  # 41 -> 42~pre1 -> 42~pre2
    uv run --no-project tools/release.py port <ref>                  # copy a hotfix's entries
    uv run --no-project tools/release.py check                       # CI: newest entry first

pi-gen-pistomp/docs/HOTFIX.md says when to use `port`.
"""

from __future__ import annotations

import argparse
import email.utils
import math
import re
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGELOG = ROOT / "debian" / "changelog"

_START = re.compile(r"^(?=pistomp-recovery \()", re.MULTILINE)
_HEADER = re.compile(
    r"pistomp-recovery \((?P<version>(?P<upstream>[\d.]+)-(?P<revision>\d+)"
    r"(?:~pre(?P<pre>\d+))?)\) trixie; urgency=\w+\n"
)

Order = tuple[tuple[int, ...], int, float]


class ReleaseError(Exception):
    pass


def _header(entry: str) -> re.Match[str]:
    m = _HEADER.match(entry)
    if not m:
        raise ReleaseError(f"debian/changelog: bad entry header {entry.splitlines()[:1]}")
    return m


def version(entry: str) -> str:
    return _header(entry)["version"]


def order(entry: str) -> Order:
    m = _header(entry)
    upstream = tuple(int(p) for p in m["upstream"].split("."))
    return upstream, int(m["revision"]), int(m["pre"]) if m["pre"] else math.inf


def split(text: str) -> list[str]:
    head, *entries = _START.split(text)
    if head.strip() or not entries:
        raise ReleaseError("debian/changelog must start with a pistomp-recovery entry")
    return entries


def _git(*argv: str) -> str:
    done = subprocess.run(["git", "-C", str(ROOT), *argv], capture_output=True, text=True)
    if done.returncode != 0:
        raise ReleaseError(done.stderr.strip() or f"git {' '.join(argv)} failed")
    return done.stdout.strip("\n")


def _add(new: str, notes: list[str]) -> str:
    bullets = "\n".join(
        textwrap.fill(
            note, 72, initial_indent="  * ", subsequent_indent="    ", break_on_hyphens=False
        )
        for note in notes
    )
    who = f"{_git('config', 'user.name')} <{_git('config', 'user.email')}>"
    entry = (
        f"pistomp-recovery ({new}) trixie; urgency=medium\n\n{bullets}\n\n"
        f" -- {who}  {email.utils.formatdate()}\n\n"
    )
    CHANGELOG.write_text(entry + CHANGELOG.read_text())
    return new


def revision(notes: list[str], pre: bool) -> str:
    top = _header(split(CHANGELOG.read_text())[0])
    number = int(top["revision"]) + (0 if top["pre"] else 1)
    suffix = f"~pre{int(top['pre'] or 0) + 1}" if pre else ""
    return _add(f"{top['upstream']}-{number}{suffix}", notes)


def port(ref: str) -> tuple[list[str], bool]:
    """The versions copied from ref, newest first, and whether one is now the top entry."""
    entries = split(CHANGELOG.read_text())
    have = {order(e) for e in entries}
    theirs = split(_git("show", f"{ref}:debian/changelog") + "\n\n")
    added = [e for e in theirs if order(e) not in have]
    for entry in added:
        at = next((i for i, e in enumerate(entries) if order(e) < order(entry)), len(entries))
        entries.insert(at, entry)
    CHANGELOG.write_text("".join(entries))
    return [version(e) for e in added], entries[0] in added


def check() -> list[str]:
    entries = split(CHANGELOG.read_text())
    return [
        f"debian/changelog lists {version(newer)} above {version(older)}; newest goes first"
        for newer, older in zip(entries, entries[1:])
        if order(newer) <= order(older)
    ]


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_rev = sub.add_parser("revision", help="add the next version")
    p_rev.add_argument("--pre", action="store_true", help="to testers only")
    p_rev.add_argument("notes", nargs="+")
    sub.add_parser("port", help="copy a published hotfix's entries").add_argument("ref")
    sub.add_parser("check", help="fail unless entries run newest to oldest")
    args = parser.parse_args()

    try:
        if args.command == "check":
            errors = check()
            for e in errors:
                print(f"error: {e}", file=sys.stderr)
            return 1 if errors else 0
        if args.command == "port":
            versions, on_top = port(args.ref)
            print(f"ported: {', '.join(versions) or 'nothing'}")
            if on_top:
                print(f"{versions[0]} is now the top entry. Merge only once it is published, "
                      f"or main ships as {versions[0]}.")
        else:
            print(f"debian/changelog: {revision(args.notes, args.pre)}")
    except ReleaseError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
