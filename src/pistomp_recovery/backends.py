"""Backend protocols for the recovery UI.

The recovery application is intentionally a black box around the device:
`RecoveryAppCore` owns the LCD menu flow and delegates every side effect to
injected backends.  Real device code uses SPI/GPIO/apt/systemd
implementations; tests inject fake input and capture the grid.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Callable, Protocol, runtime_checkable

from pistomp_recovery.items import Item
from pistomp_recovery.packages.changelog import PackageNotes
from pistomp_recovery.service import CrashInfo
from pistomp_recovery.ui.grid import Grid
from pistomp_recovery.ui.widgets.misc import Box, InputEvent


@runtime_checkable
class DisplayBackend(Protocol):
    """LCD bridge: a cell :class:`Grid` that can be flushed to hardware.

    ``update`` accepts an optional list of dirty rects (in cell coordinates);
    None pushes the whole panel. ``transfer_ms`` estimates the push cost of a
    cell rect so the core can decide whether to coalesce.
    """

    @property
    def grid(self) -> Grid: ...

    def init(self) -> None: ...

    def cleanup(self) -> None: ...

    def update(self, rects: list[Box] | None = None) -> None: ...

    def transfer_ms(self, rect: Box | None = None) -> float:
        """Estimated milliseconds to push ``rect`` (or the whole panel)."""
        ...


@runtime_checkable
class InputBackend(Protocol):
    """Encoder + switch input source."""

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def poll(self) -> list[InputEvent]: ...


CANCELLED: str = "Cancelled"


class ProgressCallback(Protocol):
    """Reports one step of long work: a title, how far along it is, and a detail line.

    ``done`` ends the work, with ``title`` and ``status`` as its result; a ``frac``
    of 1.0 means it worked. ``output`` is then what the tools printed, for the
    player to read after a failure. Work stopped by its cancel event ends with
    the title :data:`CANCELLED`.
    """

    def __call__(
        self,
        title: str,
        frac: float,
        status: str,
        done: bool,
        *,
        cancellable: bool = False,
        output: Sequence[str] = (),
    ) -> None: ...


@runtime_checkable
class DataBackend(Protocol):
    """Source of recoverable domains and the actions that mutate them."""

    def prepare(self) -> None:
        """Do the slow setup, on a worker thread; other calls wait for it if they must."""
        ...

    def domains(self, mode: str = "") -> tuple[tuple[str, str], ...]:
        """Return (domain_id, domain_label) pairs in menu order.

        ``mode`` is the recovery mode (``checkpoint``/``factory``/``updates``).
        Implementations may omit domains that have no items for a given mode
        (e.g. pedalboards/plugins have no installable updates, so they drop
        out of the Updates picker).  The default ignores mode and returns all.
        """
        ...

    def domain_items(self, mode: str, domain: str) -> list[Item]:
        """Items for a domain in the given mode (checkpoint/factory/updates)."""
        ...

    def domain_summary(self, mode: str, domain: str) -> str:
        """Optional right-aligned badge override for a domain in the picker.

        Returns "" to fall back to the default count badge. Used by the plugins
        domain to surface the on-disk cache size instead of a change count.
        """
        ...

    def has_internet(self) -> bool:
        """Return True if the device can reach the internet.

        Implementations should be fast (TCP probe with a short timeout).
        """
        ...

    def refresh_package_db_streaming(
        self, line_callback: Callable[[str], None], cancel_event: threading.Event
    ) -> bool:
        """Sync only the pistomp repo, streaming output lines via ``line_callback``.

        ``cancel_event`` is checked between lines; when set the operation is
        aborted and the method returns early.  Called from a background thread.
        False means the updates on offer are still those of the last sync.
        """
        ...

    def install_packages(
        self,
        packages: list[str],
        progress: ProgressCallback,
        cancel_event: threading.Event,
    ) -> bool:
        """Download and install the given packages, then restart what they affect.

        Backends may run this on a worker thread; progress() must be safe to
        call from that thread.  ``cancel_event`` works while waiting for another
        install and until the download ends; steps it can stop are reported as
        ``cancellable``.
        """
        ...

    def whats_new(self, packages: list[str]) -> list[PackageNotes]:
        """What each of the offered updates ``packages`` changes, in that order.

        Fetches changelogs, so call it from a background thread.
        """
        ...

    def unverified_packages(self) -> tuple[str, ...]:
        """Return installed pistomp packages whose files differ from what was
        installed by the package manager.  Empty tuple when all are clean or
        no checksum records exist.  May be slow — call from a background thread.
        """
        ...

    def factory_plugin_size(self) -> int | None:
        """HEAD the factory plugin archive; return Content-Length in bytes, or None."""
        ...

    def reset_factory_plugins(self, progress: ProgressCallback) -> bool:
        """Stream-download and untar the factory plugin archive over the LV2 dir.

        Extracts additively. May run on a worker thread; progress() must be safe
        to call from that thread.  Returns True on success.
        """
        ...

    def audio_card(self) -> str | None:
        """Return the audio-card overlay name selected in the live boot
        ``config.txt``, or ``None`` when the selection is absent, ambiguous,
        or unknown to the recovery build.  Purely informational — factory
        rollback uses its own policy in ``audio_card.restore_config_txt``.
        """
        ...

    def change_audio_card(self, name: str) -> bool:
        """Select ``name`` as the next-boot audio card in ``config.txt`` and
        seed the ALSA state for it from the packaged known-good state, so
        the new card boots with a working mixer configuration.  Returns
        True on success.  Does NOT reboot — the caller pairs this with
        :meth:`ServiceBackend.reboot`.
        """
        ...

    def external_audio_device(self) -> str | None:
        """The external interface ``JACK_DEVICE`` selects, by name, when
        ``pistomp-audio-select`` can reset it to the HAT; None when the HAT is selected
        or pistomp-audio has no helper.
        """
        ...

    def reset_audio_to_hat(self) -> bool:
        """Point jack at the HAT (``pistomp-audio-select reset``) and restart it.
        Returns True on success; the caller then resumes the main app.
        """
        ...

    def apt_channel(self) -> str | None:
        """The pistomp apt channel the device follows (``stable``/``testing``/
        ``unstable``), or None when it has no pistomp apt source to change.
        """
        ...

    def change_apt_channel(
        self, target: str, progress: ProgressCallback, cancel_event: threading.Event
    ) -> bool:
        """Point the device's apt sources at channel ``target``, then reinstall, at
        the channel's own version, every package installed above anything the
        channel offers. Unless ``target`` is a less stable channel, packages with
        modified files are reinstalled too. Picking the current channel re-runs
        that revert.

        Runs on a worker thread like :meth:`install_packages`; progress()
        reports each step and ends with ``done=True``. ``cancel_event`` only ends
        a wait for another install.
        """
        ...

    def reinstall_package(
        self, name: str, progress: ProgressCallback, cancel_event: threading.Event
    ) -> bool:
        """Put back the packaged files of ``name``, at its installed version or,
        if the channel no longer offers that, the channel's own.

        Runs on a worker thread like :meth:`change_apt_channel`.
        """
        ...


@runtime_checkable
class ServiceBackend(Protocol):
    """System-level integration: lifecycle, crash info, and recovery build id."""

    def stop_main_app(self) -> bool: ...

    def start_main_app(self) -> bool: ...

    def restart_jack(self) -> bool: ...

    def restart_mod(self) -> bool: ...

    def diagnose_services(self, services: list[str]) -> CrashInfo:
        """Check current health of the given services; used after a restart."""
        ...

    def reboot(self) -> None: ...

    def power_off(self) -> None: ...

    def recovery_sha(self) -> str: ...

    def crash_info(self) -> CrashInfo | None:
        """Crash diagnostics when booting into recovery, or None if unavailable."""
        ...


@dataclass(frozen=True)
class AppBackends:
    """Container so entry points can inject all backends at once."""

    display: DisplayBackend
    input: InputBackend
    data: DataBackend
    services: ServiceBackend
