"""How a package version is shown, everywhere it is shown."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from pistomp_recovery.ui.colors import ColorName

_SNAPSHOT = re.compile(r"\+snap(\d{12})")


def _now() -> datetime:
    return datetime.now().astimezone()


def is_snapshot(version: str) -> bool:
    return _SNAPSHOT.search(version) is not None


def version_label(version: str) -> tuple[str, ColorName]:
    """Text and colour for ``version``. A snapshot of main shows when it was built.

    The colour is the channel the version came from, as on the boot splash.
    """
    m = _SNAPSHOT.search(version)
    if m is None:
        return version, "testing" if "~" in version else "text_dim"
    try:
        built = datetime.strptime(m[1], "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
    except ValueError:
        return version, "unstable"
    now = _now()
    built = built.astimezone(now.tzinfo)
    days = (now.date() - built.date()).days
    if days == 0:
        text = f"Today {built:%H:%M}"
    elif days == 1:
        text = f"Yesterday {built:%H:%M}"
    elif built.year == now.year:
        text = f"{built:%b} {built.day}"
    else:
        text = f"{built:%b} {built.day} {built.year}"
    return text, "unstable"
