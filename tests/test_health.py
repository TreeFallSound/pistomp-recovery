"""Tests for service health probes."""

from __future__ import annotations

import subprocess
from typing import Any
from unittest.mock import patch

import pytest

from pistomp_recovery.packages.health import (
    crash_journal,
    first_onfailure_unit,
    service_journal,
    unit_states,
)

_PERMISSION_ERROR: str = "No journal files were opened due to insufficient permissions."


def _completed(
    returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=[], returncode=returncode, stdout=stdout, stderr=stderr
    )


def test_service_journal_runs_under_sudo() -> None:
    """`pistomp` cannot read /run/log/journal, so the read must be privileged."""
    with patch("subprocess.run", return_value=_completed(stdout="boom\n")) as mock_run:
        service_journal("jack", lines=5)

    argv: list[str] = mock_run.call_args.args[0]
    assert argv[0] == "sudo"
    assert argv[1] == "journalctl"
    assert "jack" in argv


def test_service_journal_returns_log_lines() -> None:
    with patch("subprocess.run", return_value=_completed(stdout="Unknown PCM hw:0\n")):
        assert service_journal("jack") == "Unknown PCM hw:0"


def test_service_journal_returns_empty_when_journalctl_fails() -> None:
    """A permissions failure writes to stderr and leaves stdout empty."""
    with patch("subprocess.run", return_value=_completed(returncode=1, stderr=_PERMISSION_ERROR)):
        assert service_journal("jack") == ""


def test_service_journal_logs_stderr_on_failure(caplog: pytest.LogCaptureFixture) -> None:
    """The failure must be visible; silently swallowing it is the bug we fixed."""
    with patch("subprocess.run", return_value=_completed(returncode=1, stderr=_PERMISSION_ERROR)):
        with caplog.at_level("WARNING"):
            service_journal("jack")

    assert _PERMISSION_ERROR in caplog.text


def test_service_journal_does_not_return_stdout_on_failure() -> None:
    """Never surface partial stdout from a failed read as if it were the log."""
    with patch(
        "subprocess.run",
        return_value=_completed(returncode=1, stdout="partial", stderr=_PERMISSION_ERROR),
    ):
        assert service_journal("jack") == ""


@pytest.mark.parametrize("lines", [1, 10, 100])
def test_service_journal_passes_line_count(lines: int) -> None:
    with patch("subprocess.run", return_value=_completed(stdout="x")) as mock_run:
        service_journal("jack", lines=lines)

    argv: list[Any] = mock_run.call_args.args[0]
    assert str(lines) in argv


def test_crash_journal_asks_for_the_services_own_lines_and_its_exit() -> None:
    with patch("subprocess.run", return_value=_completed(stdout="boom\n")) as mock_run:
        assert crash_journal("jack") == "boom"
    argv: list[str] = mock_run.call_args.args[0]
    assert argv[:3] == ["sudo", "journalctl", "_SYSTEMD_UNIT=jack.service"]
    assert "-u" not in argv
    alternatives = " ".join(argv).split(" + ")[1:]
    assert len(alternatives) == 2
    assert all(a.startswith("UNIT=jack.service MESSAGE_ID=") for a in alternatives)


# psdev, mod-host killed while mod-ui was still in its ExecStartPost wait.
_TRIGGERS: str = """\
mod-host.service: Main process exited, code=killed, status=9/KILL
mod-host.service: Failed with result 'signal'.
mod-host.service: Triggering OnFailure= dependencies.
mod-ui.service: Control process exited, code=killed, status=15/TERM
mod-ui.service: Failed with result 'signal'.
mod-ui.service: Triggering OnFailure= dependencies.
"""
_CHAIN: list[str] = ["jack", "mod-host", "mod-ui", "mod-ala-pi-stomp"]


def test_first_onfailure_unit_is_the_earliest_trigger() -> None:
    with patch("subprocess.run", return_value=_completed(stdout=_TRIGGERS)):
        assert first_onfailure_unit(_CHAIN) == "mod-host"


def test_first_onfailure_unit_skips_units_outside_the_chain() -> None:
    log = "pistomp-pcm-check.service: Triggering OnFailure= dependencies.\n" + _TRIGGERS
    with patch("subprocess.run", return_value=_completed(stdout=log)):
        assert first_onfailure_unit(_CHAIN) == "mod-host"


def test_first_onfailure_unit_reads_the_journal_under_sudo() -> None:
    with patch("subprocess.run", return_value=_completed()) as mock_run:
        assert first_onfailure_unit(_CHAIN) is None
    argv: list[str] = mock_run.call_args.args[0]
    assert argv[:2] == ["sudo", "journalctl"]


def test_first_onfailure_unit_is_none_when_journalctl_fails() -> None:
    failed = _completed(returncode=1, stdout=_TRIGGERS, stderr=_PERMISSION_ERROR)
    with patch("subprocess.run", return_value=failed):
        assert first_onfailure_unit(_CHAIN) is None


# Recovery restarted jack; mod-host aborted in teardown; the user re-entered recovery.
_SESSION_CAUSED: str = """\
mod-host.service: Main process exited, code=killed, status=6/ABRT
mod-host.service: Failed with result 'signal'.
mod-host.service: Triggering OnFailure= dependencies.
pistomp-recovery.service: Deactivated successfully.
"""


def test_first_onfailure_unit_ignores_triggers_before_recovery_exited() -> None:
    with patch("subprocess.run", return_value=_completed(stdout=_SESSION_CAUSED)):
        assert first_onfailure_unit(_CHAIN) is None


def test_first_onfailure_unit_ignores_triggers_before_a_failed_recovery() -> None:
    log = _TRIGGERS + "pistomp-recovery.service: Failed with result 'exit-code'.\n"
    with patch("subprocess.run", return_value=_completed(stdout=log)):
        assert first_onfailure_unit(_CHAIN) is None


def test_first_onfailure_unit_sees_a_crash_after_recovery_exited() -> None:
    log = _SESSION_CAUSED + "mod-ala-pi-stomp.service: Triggering OnFailure= dependencies.\n"
    with patch("subprocess.run", return_value=_completed(stdout=log)):
        assert first_onfailure_unit(_CHAIN) == "mod-ala-pi-stomp"


def test_first_onfailure_unit_reads_recovery_exits_from_the_journal() -> None:
    with patch("subprocess.run", return_value=_completed()) as mock_run:
        first_onfailure_unit(_CHAIN)
    argv: list[str] = mock_run.call_args.args[0]
    assert "pistomp-recovery.service" in argv


def test_unit_states_matches_blocks_to_units_in_order() -> None:
    out = "Result=success\nActiveState=active\n\nResult=exit-code\nActiveState=activating\n"
    with patch("subprocess.run", return_value=_completed(stdout=out)) as mock_run:
        states = unit_states(["jack", "mod-host"])
    assert states == {"jack": ("active", "success"), "mod-host": ("activating", "exit-code")}
    assert mock_run.call_count == 1
