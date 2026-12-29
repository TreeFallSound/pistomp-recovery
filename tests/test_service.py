# pyright: reportPrivateUsage=false
"""Tests for boot-mode detection and crash diagnosis."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from pistomp_recovery.service import (
    BootMode,
    _service_crashed,
    diagnose_crash,
    diagnose_services,
    get_boot_mode,
    is_crash_result,
    restart_jack,
    start_main_app,
)


@pytest.fixture(autouse=True)
def no_journal_triggers() -> Iterator[None]:
    with patch("pistomp_recovery.service.first_onfailure_unit", return_value=None):
        yield


def _units(state: str | Callable[[str], str], result: str | Callable[[str], str]) -> Any:
    def _states(names: list[str]) -> dict[str, tuple[str, str]]:
        return {
            name: (
                state if isinstance(state, str) else state(name),
                result if isinstance(result, str) else result(name),
            )
            for name in names
        }

    return patch("pistomp_recovery.service.unit_states", side_effect=_states)


# ---------------------------------------------------------------------------
# is_crash_result
# ---------------------------------------------------------------------------


def test_is_crash_result_recognises_exit_code() -> None:
    assert is_crash_result("exit-code") is True


def test_is_crash_result_recognises_signal() -> None:
    assert is_crash_result("signal") is True


def test_is_crash_result_rejects_success() -> None:
    assert is_crash_result("success") is False


def test_is_crash_result_rejects_empty() -> None:
    assert is_crash_result("") is False


# ---------------------------------------------------------------------------
# _service_crashed
# ---------------------------------------------------------------------------


def test_service_crashed_failed_state() -> None:
    """ActiveState=failed is always a crash regardless of Result."""
    assert _service_crashed("failed", "success") is True


def test_service_crashed_inactive_with_bad_result() -> None:
    """ActiveState=inactive + Result=exit-code means Conflicts= cleared a failed unit."""
    assert _service_crashed("inactive", "exit-code") is True


def test_service_crashed_inactive_with_signal() -> None:
    assert _service_crashed("inactive", "signal") is True


def test_service_crashed_inactive_clean_stop() -> None:
    """ActiveState=inactive + Result=success means a clean stop, not a crash."""
    assert _service_crashed("inactive", "success") is False


def test_service_crashed_inactive_no_result() -> None:
    """ActiveState=inactive + empty Result means service never ran."""
    assert _service_crashed("inactive", "") is False


def test_service_crashed_active() -> None:
    assert _service_crashed("active", "success") is False


def test_service_crashed_activating_with_exit_code() -> None:
    """The OnFailure race: Restart=always has moved the unit back to
    'activating' but Result still holds 'exit-code' from the crash."""
    assert _service_crashed("activating", "exit-code") is True


def test_service_crashed_active_with_exit_code() -> None:
    """Same race but systemd has already re-entered 'active' on a fast restart."""
    assert _service_crashed("active", "exit-code") is True


def test_service_crashed_activating_with_signal() -> None:
    assert _service_crashed("activating", "signal") is True


def test_service_crashed_activating_clean() -> None:
    """A genuinely booting service (no prior crash) is not a crash."""
    assert _service_crashed("activating", "success") is False


# ---------------------------------------------------------------------------
# diagnose_services
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def crash_journal() -> Iterator[MagicMock]:
    """Empty unless a test fills it, so the crash screen falls back to the whole log."""
    with patch("pistomp_recovery.service.crash_journal", return_value="") as journal:
        yield journal


def test_restart_notes_stay_out_of_the_short_log(crash_journal: MagicMock) -> None:
    crash_journal.return_value = "x42-eq is missing"
    with (
        _units("failed", "exit-code"),
        patch("pistomp_recovery.service.service_journal", return_value="... repeated too quickly"),
    ):
        info = diagnose_services(["mod-ala-pi-stomp"])
    assert info.crash_log == "x42-eq is missing"
    assert info.crash_log_full == "... repeated too quickly"


def test_diagnose_services_picks_first_failed() -> None:
    """The most foundational (earliest in the chain) failed service is reported."""
    def _status(svc: str) -> str:
        return "failed" if svc == "jack" else "inactive"

    with (
        _units(_status, "exit-code"),
        patch("pistomp_recovery.service.service_journal", return_value="audio: no card"),
    ):
        info = diagnose_services(["jack", "mod-host", "mod-ui", "mod-ala-pi-stomp"])

    assert info.boot_mode == BootMode.CRASH_RECOVERY
    assert info.failed_service == "jack"
    assert info.service_states["mod-host"] == "inactive"
    assert info.service_results["jack"] == "exit-code"
    assert info.service_results["mod-host"] == "exit-code"


def test_diagnose_services_detects_crash_via_result() -> None:
    """Crash is detected even when Conflicts= has already cleared ActiveState to inactive."""

    def _status(svc: str) -> str:
        return "inactive"  # Conflicts= stopped everything

    def _result(svc: str) -> str:
        return "exit-code" if svc == "mod-ala-pi-stomp" else "success"

    with (
        _units(_status, _result),
        patch("pistomp_recovery.service.service_journal", return_value=""),
    ):
        info = diagnose_services(["jack", "mod-host", "mod-ui", "mod-ala-pi-stomp"])

    assert info.boot_mode == BootMode.CRASH_RECOVERY
    assert info.failed_service == "mod-ala-pi-stomp"


def test_diagnose_services_no_crash() -> None:
    """All services active → USER_RECOVERY, no failed service."""
    with _units("active", "success"):
        info = diagnose_services(["jack", "mod-host", "mod-ui", "mod-ala-pi-stomp"])

    assert info.boot_mode == BootMode.USER_RECOVERY
    assert info.failed_service is None


def test_diagnose_services_detects_onfailure_race() -> None:
    """The real-world OnFailure race: mod-ala-pi-stomp is back in 'activating'
    (Restart=always already queued the next attempt) but Result='exit-code'
    still holds from the crash that triggered OnFailure=recovery."""
    def _status(svc: str) -> str:
        if svc == "mod-ala-pi-stomp":
            return "activating"
        return "active"

    def _result(svc: str) -> str:
        return "exit-code" if svc == "mod-ala-pi-stomp" else "success"

    with (
        _units(_status, _result),
        patch("pistomp_recovery.service.service_journal", return_value="Traceback ..."),
    ):
        info = diagnose_services(["jack", "mod-host", "mod-ui", "mod-ala-pi-stomp"])

    assert info.boot_mode == BootMode.CRASH_RECOVERY
    assert info.failed_service == "mod-ala-pi-stomp"
    assert info.crash_log == "Traceback ..."
    assert info.service_states["mod-ala-pi-stomp"] == "activating"
    assert info.service_results["mod-ala-pi-stomp"] == "exit-code"
    assert info.service_results["jack"] == "success"


def test_diagnose_services_activating_race_surfaces_as_crashed() -> None:
    """The classic crash-loop shape: jack is up, mod-host crashed and is back
    to 'activating' under Restart=always, mod-ui/pi-stomp are inactive waits.
    The first crashed service in the chain (mod-host) is reported, and its
    Result is captured in service_results so the UI can show 'crashed' instead
    of the misleading 'activating' ActiveState."""
    def _status(svc: str) -> str:
        if svc == "jack":
            return "active"
        if svc == "mod-host":
            return "activating"
        return "inactive"

    def _result(svc: str) -> str:
        if svc == "mod-host":
            return "exit-code"
        return "success"

    with (
        _units(_status, _result),
        patch("pistomp_recovery.service.service_journal", return_value="jack backend gone"),
    ):
        info = diagnose_services(["jack", "mod-host", "mod-ui", "mod-ala-pi-stomp"])

    assert info.boot_mode == BootMode.CRASH_RECOVERY
    assert info.failed_service == "mod-host"
    assert info.service_states["mod-host"] == "activating"
    assert info.service_results["mod-host"] == "exit-code"
    assert info.service_results["jack"] == "success"
    assert info.service_results["mod-ui"] == "success"
    assert info.crash_log == "jack backend gone"


def test_get_boot_mode_crash_when_jack_stopped_after_crash() -> None:
    """get_boot_mode returns CRASH_RECOVERY even if jack is only 'inactive' post-crash."""
    def _result(svc: str) -> str:
        return "exit-code" if svc == "jack" else "success"

    with (
        _units("inactive", _result),
        patch("pistomp_recovery.service.service_journal", return_value=""),
    ):
        assert get_boot_mode() == BootMode.CRASH_RECOVERY


def test_get_boot_mode_user_recovery_when_all_clean() -> None:
    with _units("inactive", "success"):
        assert get_boot_mode() == BootMode.USER_RECOVERY


# ---------------------------------------------------------------------------
# diagnose_crash
# ---------------------------------------------------------------------------


def _log_named(name: str, lines: int = 10) -> str:
    return f"{name} log"


def test_diagnose_crash_names_the_unit_that_failed_first() -> None:
    """mod-host crashed and restarted (Result reset); mod-ui, stopped mid-start, kept 'signal'."""
    results = {
        "jack": "success",
        "mod-host": "success",
        "mod-ui": "signal",
        "mod-ala-pi-stomp": "success",
    }
    with (
        _units("active", results.__getitem__),
        patch("pistomp_recovery.service.first_onfailure_unit", return_value="mod-host"),
        patch("pistomp_recovery.service.service_journal", side_effect=_log_named),
    ):
        info = diagnose_crash()
    assert info.boot_mode is BootMode.CRASH_RECOVERY
    assert info.failed_service == "mod-host"
    assert info.crash_log == "mod-host log"


def test_diagnose_crash_keeps_the_result_when_the_journal_names_nothing() -> None:
    results = {
        "jack": "success",
        "mod-host": "exit-code",
        "mod-ui": "success",
        "mod-ala-pi-stomp": "success",
    }
    with (
        _units("active", results.__getitem__),
        patch("pistomp_recovery.service.service_journal", return_value="log"),
    ):
        info = diagnose_crash()
    assert info.failed_service == "mod-host"


# ---------------------------------------------------------------------------
# restart_jack
# ---------------------------------------------------------------------------


def _restart_calls(success_exit_status: str) -> list[list[str]]:
    calls: list[list[str]] = []

    def _run(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        out = success_exit_status if args[:2] == ["systemctl", "show"] else ""
        return subprocess.CompletedProcess(args, 0, out, "")

    with patch("pistomp_recovery.service.subprocess.run", side_effect=_run):
        assert restart_jack()
    return [c for c in calls if c[0] == "sudo"]


def test_restart_jack_kills_first_when_the_unit_allows_it() -> None:
    assert _restart_calls("KILL\n") == [
        ["sudo", "systemctl", "kill", "-s", "KILL", "jack"],
        ["sudo", "systemctl", "restart", "jack"],
    ]


def test_restart_jack_on_an_old_unit_does_not_kill() -> None:
    assert _restart_calls("\n") == [["sudo", "systemctl", "restart", "jack"]]


# ---------------------------------------------------------------------------
# start_main_app
# ---------------------------------------------------------------------------


def test_start_main_app_queues_the_units_that_stop_us_last() -> None:
    calls: list[list[str]] = []

    def _run(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    with patch("pistomp_recovery.service.subprocess.run", side_effect=_run):
        assert start_main_app()

    reset, start = calls
    assert reset[:3] == ["sudo", "systemctl", "reset-failed"]
    assert start[:4] == ["sudo", "systemctl", "start", "--no-block"]
    assert start[4] == "jack"
    assert start[-2:] == ["mod-ui", "mod-ala-pi-stomp"]
    assert reset[3:] == start[4:]
