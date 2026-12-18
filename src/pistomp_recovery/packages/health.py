from __future__ import annotations

import logging
import re
import subprocess

logger = logging.getLogger(__name__)


def service_status(name: str) -> str:
    """Returns 'active', 'failed', 'inactive', etc."""
    result: subprocess.CompletedProcess[str] = subprocess.run(
        ["systemctl", "is-active", name],
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def service_last_result(name: str) -> str:
    """Return the result of the last run: 'success', 'exit-code', 'signal', etc.

    Unlike ActiveState, Result is only reset when the service is *started* — not
    when it's stopped.  This lets us detect a crash even after systemd transitions
    the unit from 'failed' to 'inactive' (e.g. via Conflicts= in the recovery unit).
    """
    result: subprocess.CompletedProcess[str] = subprocess.run(
        ["systemctl", "show", name, "--property=Result", "--value"],
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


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
