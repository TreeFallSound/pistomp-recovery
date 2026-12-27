"""apt's errors, in words for the player."""

from __future__ import annotations

import re
from collections.abc import Sequence

_REASONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"enough free space|No space left on device"), "Not enough space."),
    (re.compile(r"killed by signal \(Killed\)"), "Ran out of memory."),
    (re.compile(r"Could not get lock|Unable to acquire the dpkg"), "Another install is running."),
    (
        re.compile(
            r"Could not (?:resolve|connect)|Temporary failure|Connection (?:failed|timed out)"
            r"|Network is unreachable|Unable to connect|timed out"
        ),
        "Lost the connection.",
    ),
    (re.compile(r"Hash Sum mismatch|unexpected size"), "The download was damaged."),
    (re.compile(r"404 +Not Found"), "The update list is out of date."),
    (re.compile(r"unmet dependencies|Unmet dependencies"), "Something it needs is missing."),
)


def explain(output: Sequence[str]) -> str:
    """Why apt failed, or "" when its output holds no reason we know."""
    for i, line in enumerate(output):
        if line.startswith("Errors were encountered while processing:"):
            names = [name.strip() for name in output[i + 1 :] if name.startswith(" ")]
            # dpkg names the .deb when unpacking fails, and the package otherwise.
            if names and "/" not in names[0]:
                return f"Could not set up {names[0].split(':')[0]}."
    for pattern, reason in _REASONS:
        if any(pattern.search(line) for line in output):
            return reason
    return ""
