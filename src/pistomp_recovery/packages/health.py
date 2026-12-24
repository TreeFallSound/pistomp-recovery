from __future__ import annotations

import logging
import re
import subprocess

logger = logging.getLogger(__name__)


def unit_states(names: list[str]) -> dict[str, tuple[str, str]]:
    """Each unit's (ActiveState, Result). Only a start resets Result, so it outlives a stop."""
    result: subprocess.CompletedProcess[str] = subprocess.run(
        ["systemctl", "show", "--property=ActiveState,Result", *names],
        capture_output=True,
        text=True,
    )
    states: dict[str, tuple[str, str]] = {}
    for name, block in zip(names, result.stdout.strip().split("\n\n")):
        props = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        states[name] = (props.get("ActiveState", ""), props.get("Result", ""))
    return {name: states.get(name, ("", "")) for name in names}


def service_journal(name: str, lines: int = 10) -> str:
    """Returns recent journal lines for a service."""
    # sudo required: we run as `pistomp`, which cannot read /run/log/journal.
    result: subprocess.CompletedProcess[str] = subprocess.run(
        ["sudo", "journalctl", "-u", name, "-n", str(lines), "--no-pager", "--output=cat"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        logger.warning("journalctl failed for %s: %s", name, result.stderr.strip())
        return ""
    return result.stdout.strip()


_ONFAILURE = re.compile(r"^(\S+)\.service: Triggering OnFailure= dependencies", re.M)
_RECOVERY_EXIT = re.compile(
    r"^pistomp-recovery\.service: (?:Deactivated successfully|Failed with result)", re.M
)


def first_onfailure_unit(services: list[str], since: str = "-60s") -> str | None:
    """The unit in ``services`` that triggered ``OnFailure=`` first within ``since``.

    A unit that Restart= brought back has its Result reset to success, but a
    dependent stopped while it was still starting keeps a failed one. systemd's
    log names the unit that failed first.

    A trigger logged before recovery's own last exit belongs to that session,
    which may have caused it (restarting jack aborts mod-host). Journal order,
    not timestamps: the device has no RTC and its clock jumps at boot.
    """
    args = ["sudo", "journalctl", "-b", "--since", since, "--no-pager", "--output=cat"]
    for svc in [*services, "pistomp-recovery"]:
        args += ["-u", f"{svc}.service"]
    result: subprocess.CompletedProcess[str] = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        logger.warning("journalctl failed: %s", result.stderr.strip())
        return None
    start = max((m.end() for m in _RECOVERY_EXIT.finditer(result.stdout)), default=0)
    for match in _ONFAILURE.finditer(result.stdout, start):
        if match.group(1) in services:
            return match.group(1)
    return None
