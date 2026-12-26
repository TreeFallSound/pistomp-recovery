"""apt's machine-readable progress (``APT::Status-Fd``), as steps for the screen."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable

_DOWNLOAD = re.compile(
    r"^dlstatus:\d+:(?P<percent>[\d.]+):(?:Retrieving file (?P<count>\d+ of \d+))?"
)
_INSTALL = re.compile(r"^pmstatus:(?P<package>.+?):(?P<percent>[\d.]+):(?P<doing>.*)$")
_TOTAL = re.compile(r"(\d+) (?:upgraded|newly installed|reinstalled|downgraded)")
_SIZE = re.compile(r"^Need to get (?P<amount>[\d.,]+) (?P<unit>[kMG]B)")


@dataclass(frozen=True)
class Step:
    """What apt is doing, and how far through that download or install it is."""

    title: str
    frac: float
    detail: str = ""


class AptProgress:
    """Line callback for apt: steps go to ``on_step``, everything else to ``on_line``."""

    def __init__(self, on_step: Callable[[Step], None], on_line: Callable[[str], None]) -> None:
        self._on_step = on_step
        self._on_line = on_line
        self._total: int = 0
        self._size: str = ""
        # dpkg unpacks a batch of packages, then sets them up: two passes over the list.
        self._seen: dict[str, list[str]] = {"Installing": [], "Setting up": []}

    def __call__(self, line: str) -> None:
        if m := _DOWNLOAD.match(line):
            count = "" if self._total <= 1 else m["count"] or ""
            detail = ", ".join(part for part in (count, self._size) if part)
            self._on_step(Step("Downloading", float(m["percent"]) / 100, detail))
        elif m := _INSTALL.match(line):
            self._install_step(m["package"].split(":")[0], float(m["percent"]) / 100, m["doing"])
        elif not line.startswith("(Reading database"):
            if m := _SIZE.match(line):
                self._size = _size_label(m["amount"], m["unit"])
            elif " to remove" in line:
                self._total = sum(int(n) for n in _TOTAL.findall(line))
            self._on_line(line)

    def _install_step(self, package: str, frac: float, doing: str) -> None:
        if package == "dpkg-exec":
            return
        if "trigger" in doing:
            self._on_step(Step("Finishing", frac))
            return
        setting_up = "onfigur" in doing or doing.startswith("Installed")
        title = "Setting up" if setting_up else "Installing"
        seen = self._seen[title]
        if package not in seen:
            seen.append(package)
        detail = f"{len(seen)} of {self._total}" if self._total > 1 else ""
        self._on_step(Step(f"{title} {package}", frac, detail))


def _size_label(amount: str, unit: str) -> str:
    """``98.4 MB`` as ``98 MB``."""
    return f"{amount.replace(',', '').split('.')[0]} {unit}"
