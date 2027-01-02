"""Backends that talk to the real pi-Stomp device.

These wrap SPI/GPIO, pacman, git, and systemd.  The recovery UI core is
oblivious to the implementation; it just receives `Item` lists and calls
progress callbacks.
"""

from __future__ import annotations

import logging
import socket
import subprocess
import threading
from typing import Callable

from pistomp_recovery import audio_card, privileged
from pistomp_recovery.backends import (
    CANCELLED,
    AppBackends,
    DataBackend,
    DisplayBackend,
    InputBackend,
    ProgressCallback,
    ServiceBackend,
)
from pistomp_recovery.constants import (
    DOMAIN_FACETS,
    PISTOMP_APT_ORIGIN,
    services_for_packages,
)
from pistomp_recovery.device import DEVICE, DevicePaths
from pistomp_recovery.facet import Facet, all_facets, register_default_facets
from pistomp_recovery.hardware.encoder import (
    NAV_PIN_CLK,
    NAV_PIN_D,
    TWEAK1_PIN_CLK,
    TWEAK1_PIN_D,
    EncoderInput,
)
from pistomp_recovery.hardware.lcd import LcdSpi
from pistomp_recovery.hardware.switch import AdcSwitch, GpioSwitch, Switch
from pistomp_recovery.hardware.tweak_pot import TweakInput, TweakPot
from pistomp_recovery.hardware.version import is_v2, tweak_adc_channels
from pistomp_recovery.items import Item, PackageUpdate
from pistomp_recovery.lcd_capture import LcdCapture
from pistomp_recovery.packages import channel
from pistomp_recovery.packages.apt_progress import Step
from pistomp_recovery.packages.changelog import PackageNotes, releases_between
from pistomp_recovery.packages.failures import explain
from pistomp_recovery.packages.manager import (
    AptManager,
    PackageManager,
    detect_package_manager,
    offered_versions,
)
from pistomp_recovery.packages.packages import with_update_all
from pistomp_recovery.packages.versions import version_label
from pistomp_recovery.service import (
    CrashInfo,
    diagnose_crash,
    diagnose_services,
    recovery_sha,
    restart_jack,
    restart_mod,
    start_main_app,
    stop_main_app,
)
from pistomp_recovery.ui.grid import Grid
from pistomp_recovery.ui.input import InputManager
from pistomp_recovery.ui.widgets.misc import Box, InputEvent

logger = logging.getLogger(__name__)

# Characters of an apt output line that fit the progress status line.
_STATUS_COLS: int = 38

# How far along an update is when its download ends, and when its install does.
_DOWNLOAD_END: float = 0.5
_INSTALL_END: float = 0.95


def _seed_alsa_state(name: str, paths: DevicePaths = DEVICE) -> bool:
    """Seed /var/lib/alsa/asound.state for overlay ``name`` via seed.sh.

    seed.sh ships in pistomp-audio (>= 1.1.0-1), which this package
    Depends on.
    """
    proc = privileged.seed_alsa_state(name, paths=paths)
    if proc.returncode != 0:
        logger.warning(
            "seed.sh %s failed (rc=%d): %s",
            name, proc.returncode, proc.stderr.strip(),
        )
        return False
    return True


def _apt_status(
    progress: ProgressCallback, title: str, frac: float
) -> Callable[[str], None]:
    """A line callback that logs apt's output and shows it under ``title``."""

    def on_line(line: str) -> None:
        logger.info("apt: %s", line)
        progress(title, frac, line[:_STATUS_COLS], False)

    return on_line


def _step_status(
    progress: ProgressCallback, title: str, start: float, end: float
) -> Callable[[Step], None]:
    """A step callback that shows apt's steps under ``title``, from ``start`` to ``end``."""

    def on_step(step: Step) -> None:
        status = f"{step.title} {step.detail}".strip()
        progress(title, start + (end - start) * step.frac, status[:_STATUS_COLS], False)

    return on_step


def _restart_services(packages: list[str], progress: ProgressCallback) -> bool:
    """Restart the running services ``packages`` affect.

    Restarting pistomp-recovery itself goes last and ends this process;
    returns True when that happened.
    """
    to_restart = [
        svc
        for svc in services_for_packages(packages)
        if svc != "pistomp-recovery"
        and subprocess.run(["systemctl", "is-active", "--quiet", svc], check=False).returncode == 0
    ]
    for svc in to_restart:
        progress("Restarting", 0.95, svc, False)
        subprocess.run(["sudo", "systemctl", "restart", svc], check=False)

    if "pistomp-recovery" in packages:
        progress("Restarting", 1.0, "pistomp-recovery", False)
        subprocess.run(["sudo", "systemctl", "restart", "pistomp-recovery"], check=False)
        return True
    return False


class LcdDisplayBackend(DisplayBackend):
    """SPI LCD driven from a cell grid."""

    def __init__(self, lcd: LcdSpi | None = None, paths: DevicePaths = DEVICE) -> None:
        # Recovery's flip convention is inverted from pi-stomp's:
        #   flip=True  → 0xE8 (v3/Tre orientation, mirrors both axes)
        #   flip=False → 0x28 (v2/Core orientation, no mirror)
        # Detect v2 so the panel isn't upside-down on pi-Stomp Core.
        self._lcd: LcdSpi = lcd or LcdSpi(flip=not LcdSpi.is_v2())
        self._capture: LcdCapture = LcdCapture(paths.lcd_capture_socket)
        self._grid: Grid = Grid()
        self._initialized: bool = False

    @property
    def grid(self) -> Grid:
        return self._grid

    def init(self) -> None:
        self._grid.clear()
        self._lcd.init()
        self._capture.start()
        self._initialized = True

    def cleanup(self) -> None:
        if self._initialized:
            self._lcd.cleanup()
            self._initialized = False

    def update(self, rects: list[Box] | None = None) -> None:
        self._lcd.update(self._grid, rects)
        self._capture.show(self._grid)

    def transfer_ms(self, rect: Box | None = None) -> float:
        return self._lcd.transfer_ms(rect)


class GpioInputBackend(InputBackend):
    """Rotary encoder + switch on real GPIO/ADC."""

    def __init__(self) -> None:
        self._encoder: EncoderInput = EncoderInput(pin_d=NAV_PIN_D, pin_clk=NAV_PIN_CLK)
        # v2/Core wires the nav switch to a plain GPIO pin; v3/Tre reads it off
        # the MCP3008 ADC. See hardware/switch.py for the pi-stomp cross-reference.
        self._switch: Switch = GpioSwitch() if is_v2() else AdcSwitch()
        # v2/Core's Tweak knob(s) are potentiometers on config-defined ADC
        # channels (0, 1, or 2, whichever the builder wired/populated); v3/Tre
        # has one fixed-pin tweak encoder. See hardware/tweak_pot.py.
        self._tweaks: list[TweakInput] = (
            [TweakPot(channel) for channel in tweak_adc_channels()]
            if is_v2()
            else [EncoderInput(pin_d=TWEAK1_PIN_D, pin_clk=TWEAK1_PIN_CLK)]
        )
        self._input: InputManager = InputManager(self._encoder, self._switch, tweaks=self._tweaks)

    def start(self) -> None:
        # InputManager owns starting/stopping the encoder and switch; calling
        # them here too would double-claim the GPIO pins (GPIOPinInUse).
        self._input.start()

    def stop(self) -> None:
        self._input.stop()

    def poll(self) -> list[InputEvent]:
        return self._input.poll()


class RealDataBackend(DataBackend):
    """Pedalboards, config, system files, and packages backed by git/package-manager."""

    def __init__(self, manager: PackageManager, paths: DevicePaths = DEVICE) -> None:
        self._manager = manager
        self._paths: DevicePaths = paths
        self._update_items: list[Item] | None = None
        self._setup_lock: threading.Lock = threading.Lock()
        self._registered: bool = False

    def _all_facets(self) -> dict[str, Facet]:
        with self._setup_lock:
            if not self._registered:
                try:
                    register_default_facets(self._manager, self._paths)
                    self._registered = True
                except Exception:
                    logger.exception("Could not set up every facet")
            return all_facets()

    def prepare(self) -> None:
        self._all_facets()

    def has_internet(self) -> bool:
        try:
            socket.create_connection(("8.8.8.8", 53), timeout=2.0).close()
        except OSError:
            return False
        return True

    def _fetch_update_items(self) -> list[Item]:
        """Run check_updates() and return the resulting Item list (no cache read/write)."""
        out: list[Item] = []
        for facet in self._facets_for("system"):
            try:
                out += facet.remote_updates()
            except Exception:
                logger.debug("Could not query system updates", exc_info=True)
        return out

    def refresh_package_db_streaming(
        self, line_callback: Callable[[str], None], cancel_event: threading.Event
    ) -> bool:
        if not self.has_internet():
            line_callback("No internet connection.")
            return False
        ok = self._manager.sync_db_restricted(line_callback, cancel_event)
        if cancel_event.is_set():
            return False
        self._update_items = self._fetch_update_items()
        return ok

    def _offered(self, packages: list[str]) -> list[PackageUpdate]:
        offered = {it.name: it.update for it in self._update_items or [] if it.update}
        return [offered[name] for name in packages if name in offered]

    def whats_new(self, packages: list[str]) -> list[PackageNotes]:
        updates = self._offered(packages)
        upgrades = {u.name: u.new_version for u in updates if u.old_version}
        logs = self._manager.changelogs(upgrades) if upgrades and self.has_internet() else {}
        notes: list[PackageNotes] = []
        for u in updates:
            if not u.old_version:
                notes.append(PackageNotes(u, description=self._manager.description(u.name)))
            elif u.name in logs:
                releases = releases_between(logs[u.name], u.old_version, u.new_version)
                notes.append(PackageNotes(u, releases))
            else:
                notes.append(PackageNotes(u, available=False))
        return notes

    def unverified_packages(self) -> tuple[str, ...]:
        from pistomp_recovery.packages.packages import make_package_facet

        try:
            return make_package_facet(self._manager, None, self._paths).unverified_packages()
        except Exception:
            logger.debug("Could not verify packages", exc_info=True)
            return ()

    def _remove_from_update_cache(self, packages: list[str]) -> None:
        """Drop installed packages from the cached update list."""
        if self._update_items is None:
            return
        self._update_items = with_update_all(
            [it.update for it in self._update_items if it.update and it.name not in packages]
        )

    def domains(self, mode: str = "") -> tuple[tuple[str, str], ...]:
        all_domains: tuple[tuple[str, str], ...] = (
            ("pedalboards", "Pedalboards"),
            ("plugins", "Plugins"),
            ("config", "Config"),
            ("system", "System"),
        )
        if mode == "updates":
            # Only system (packages) has installable updates.
            return (("system", "System"),)
        if mode == "checkpoint":
            return tuple(d for d in all_domains if d[0] != "system")
        return all_domains

    def _facets_for(self, domain: str) -> list[Facet]:
        facets = self._all_facets()
        return [f for key in DOMAIN_FACETS.get(domain, ()) if (f := facets.get(key)) is not None]

    def domain_items(self, mode: str, domain: str) -> list[Item]:
        if mode == "updates":
            if domain == "system":
                if self._update_items is not None:
                    return self._update_items
                result = self._fetch_update_items()
                self._update_items = result
                return result
            return []
        out: list[Item] = []
        for facet in self._facets_for(domain):
            try:
                raw: list[Item] = facet.list_items()
            except Exception:
                logger.debug("Could not list %s items", facet.name, exc_info=True)
                continue
            wanted: str = "Rollback to stamp" if mode == "checkpoint" else "Rollback to factory"
            for it in raw:
                actions = [a for a in it.actions if a.label == wanted]
                if not actions:
                    # Keep clean no-action items (e.g. missing plugin bundles)
                    # as informational rows in checkpoint mode.
                    if mode == "checkpoint" and not it.dirty:
                        out.append(Item(it.name, it.label, it.dirty, it.right, actions))
                    continue
                if mode == "checkpoint" and not it.dirty:
                    continue
                out.append(Item(it.name, it.label, it.dirty, it.right, actions))
        return out

    def domain_summary(self, mode: str, domain: str) -> str:
        if domain != "plugins" or mode != "factory":
            return ""
        facet = self._all_facets().get("plugins")
        if facet is None:
            return ""
        try:
            count: int = facet.factory_plugin_count()  # type: ignore[attr-defined]
            return str(count) if count else ""  # type: ignore[arg-type]
        except Exception:
            logger.debug("Could not compute factory plugin count", exc_info=True)
            return ""

    def audio_card(self) -> str | None:
        try:
            text = (self._paths.boot_firmware_dir / "config.txt").read_text()
        except OSError:
            logger.debug("Could not read boot config.txt for audio-card display", exc_info=True)
            return None
        return audio_card.active_card(text)

    def change_audio_card(self, name: str) -> bool:
        self._all_facets()  # records the factory config.txt, if nothing has yet
        config = self._paths.boot_firmware_dir / "config.txt"
        try:
            text = config.read_text()
        except OSError:
            logger.warning("Could not read %s for audio-card change", config, exc_info=True)
            return False
        rewritten = audio_card.select_card(text, name)
        if rewritten is None:
            logger.warning("Audio card %s is not a known overlay in config.txt", name)
            return False
        # Seed the ALSA state for the new card first: if config.txt writing
        # then fails, the worst case is a stale overlay line with the old
        # card's state — no worse than before the operation started.
        if not _seed_alsa_state(name, self._paths):
            return False
        try:
            privileged.write_text(config, rewritten)
        except OSError:
            logger.warning("Could not write %s for audio-card change", config, exc_info=True)
            return False
        return True

    def external_audio_device(self) -> str | None:
        if not self._paths.audio_select.exists():
            return None
        try:
            jack = self._paths.jack_defaults.read_text()
            states = [p.read_text() for p in self._paths.hat_states_dir.glob("*.state")]
        except OSError:
            logger.debug("Could not read the audio device", exc_info=True)
            return None
        card_id = audio_card.external_device(jack, audio_card.hat_ids(states))
        if card_id is None:
            return None
        try:
            lines = (self._paths.jack_card_cache / card_id).read_text().splitlines()
        except OSError:
            return card_id
        cached = dict(line.split("=", 1) for line in lines if "=" in line)
        return cached.get("NAME") or card_id

    def reset_audio_to_hat(self) -> bool:
        self._all_facets()  # records the factory /etc/default/jack, if nothing has yet
        proc = subprocess.run(
            ["sudo", "-n", str(self._paths.audio_select), "reset"], capture_output=True, text=True
        )
        if proc.returncode != 0:
            logger.warning(
                "pistomp-audio-select reset failed (rc=%d): %s",
                proc.returncode,
                proc.stderr.strip(),
            )
        return proc.returncode == 0

    def apt_channel(self) -> str | None:
        if not isinstance(self._manager, AptManager):
            return None
        return channel.current_channel(self._paths.apt_sources_dir)

    def change_apt_channel(
        self, target: str, progress: ProgressCallback, cancel_event: threading.Event
    ) -> bool:
        manager = self._manager
        if not isinstance(manager, AptManager):
            return False
        sources_dir = self._paths.apt_sources_dir
        label = channel.CHANNEL_LABELS[target]
        current = self.apt_channel()
        moving_up = current is not None and channel.CHANNELS.index(
            target
        ) > channel.CHANNELS.index(current)

        def _run() -> None:
            if not self.has_internet():
                progress("No internet", 0.0, "Channel unchanged.", True)
                return
            if not self._prepare(progress, cancel_event):
                return
            changes = channel.source_changes(sources_dir, target)
            if changes is None:
                progress("Failed", 0.0, "Could not read pistomp.list.", True)
                return
            # Read before switching: a package only the old channel offers
            # leaves the index along with its list.
            installed = manager.list_installed(manager.discover_packages(PISTOMP_APT_ORIGIN))

            progress(f"Switching to {label}", 0.05, "Writing apt sources", False)
            try:
                for path, text in changes.write.items():
                    privileged.write_text(path, text)
                for path in changes.remove:
                    privileged.remove(path)
            except OSError:
                logger.warning("Could not write apt sources for %s", target, exc_info=True)
                progress("Failed", 0.0, "Could not write apt sources.", True)
                return
            self._update_items = None

            on_sync = _apt_status(progress, "Updating package lists", 0.1)
            if not manager.sync_all_streaming(on_sync):
                progress("Update failed", 0.1, f"Pick {label} again to retry.", True)
                return

            # Moving up promises only newer packages, so it leaves edits alone.
            modified: set[str] = set()
            if not moving_up:
                progress("Checking installed files", 0.4, "", False)
                modified.update(manager.verify_packages(tuple(installed)))
            # A git-expanded tree is the developer's; updates refuse it too.
            kept_git = "pi-stomp" in modified and self._paths.pistomp_expanded_marker.exists()
            if kept_git:
                logger.info("pi-stomp is modified but uses git; not reinstalling it")
                modified.discard("pi-stomp")

            plan = channel.plan_revert(
                installed,
                offered_versions(PISTOMP_APT_ORIGIN, str(self._paths.apt_lists_dir)),
                modified,
            )
            for name in plan.stranded:
                logger.info("%s is not on %s; left installed", name, target)
            if plan.reinstall:
                n = len(plan.reinstall)
                logger.info("Reverting for %s: %s", target, plan.reinstall)
                title = f"Reverting {n} package{'s' if n != 1 else ''}"
                output: list[str] = []
                on_step = _step_status(progress, title, 0.5, 0.95)
                if not manager.install_exact(plan.reinstall, on_step, output.append):
                    logger.error("apt: %s", "\n".join(output))
                    reason = explain(output) or "Revert failed."
                    retry = f"Pick {label} again to retry."
                    progress(reason, 0.5, retry, True, output=output)
                    return
                if _restart_services(list(plan.reinstall), progress):
                    return
                progress(f"On {label}", 1.0, f"{n} reverted.", True)
            elif kept_git:
                progress(f"On {label}", 1.0, "pi-stomp kept: using git.", True)
            else:
                progress(f"On {label}", 1.0, "", True)

        threading.Thread(target=_run, daemon=True).start()
        return True

    def reinstall_package(
        self, name: str, progress: ProgressCallback, cancel_event: threading.Event
    ) -> bool:
        manager = self._manager
        if not isinstance(manager, AptManager):
            return False

        def _run() -> None:
            title = f"Reinstalling {name}"
            progress(title, 0.0, "", False)
            if not self.has_internet():
                progress("No internet", 0.0, f"{name} unchanged.", True)
                return
            if not self._prepare(progress, cancel_event):
                return
            # The repo keeps only the newest version, so a stale index may name
            # one that is gone.
            if not manager.sync_all_streaming(_apt_status(progress, title, 0.1)):
                progress("Reinstall failed", 0.1, "Could not update package lists.", True)
                return
            plan = channel.plan_revert(
                manager.list_installed((name,)),
                offered_versions(PISTOMP_APT_ORIGIN, str(self._paths.apt_lists_dir)),
                {name},
            )
            if not plan.reinstall:
                progress("Reinstall failed", 0.1, "Not offered on this channel.", True)
                return
            output: list[str] = []
            on_step = _step_status(progress, title, 0.5, 0.95)
            if not manager.install_exact(plan.reinstall, on_step, output.append):
                logger.error("apt: %s", "\n".join(output))
                progress("Reinstall failed", 0.5, explain(output), True, output=output)
                return
            self._update_items = None
            if _restart_services([name], progress):
                return
            progress(f"Reinstalled {name}.", 1.0, "Its files are restored.", True)

        threading.Thread(target=_run, daemon=True).start()
        return True

    def factory_plugin_size(self) -> int | None:
        facet = self._all_facets().get("plugins")
        if facet is None:
            return None
        try:
            return facet.fetch_factory_size()  # type: ignore[attr-defined]
        except Exception:
            logger.debug("Could not fetch factory plugin size", exc_info=True)
            return None

    def reset_factory_plugins(self, progress: ProgressCallback) -> bool:
        facet = self._all_facets().get("plugins")
        if facet is None:
            progress("Failed", 0.0, "Plugin facet not available.", True)
            return False

        def _run() -> None:
            facet.reset_factory_plugins(progress)  # type: ignore[attr-defined]

        threading.Thread(target=_run, daemon=True).start()
        return True

    def _pkg_label(self, packages: list[str]) -> str:
        """Short description of the package(s) being installed, for status lines."""
        if len(packages) != 1:
            return f"{len(packages)} packages"
        name = packages[0]
        offered = self._offered(packages)
        return f"{name} → {version_label(offered[0].new_version)[0]}" if offered else name

    def _prepare(self, progress: ProgressCallback, cancel_event: threading.Event) -> bool:
        """Get the package system ready, or say why not and return False."""

        def on_busy() -> None:
            progress("Waiting", 0.0, "Another install is running.", False, cancellable=True)

        progress("Preparing", 0.0, "", False)
        ready = self._manager.prepare(on_busy, cancel_event)
        if cancel_event.is_set():
            progress(CANCELLED, 0.0, "", True)
            return False
        if ready:
            return True
        progress("Try again later", 0.0, "Another install is still running.", True)
        return False

    def _download(
        self,
        packages: list[str],
        label: str,
        progress: ProgressCallback,
        cancel_event: threading.Event,
    ) -> bool:
        """Download ``packages``, or say why not and return False."""
        output: list[str] = []

        def on_step(step: Step) -> None:
            frac = _DOWNLOAD_END * step.frac
            progress(step.title, frac, step.detail or label, False, cancellable=True)

        def download() -> bool:
            output.clear()
            progress("Downloading", 0.0, label, False, cancellable=True)
            return self._manager.download(packages, on_step, output.append, cancel_event)

        ok = download()
        removed = () if ok or cancel_event.is_set() else self._manager.would_remove(packages)
        if not ok and not removed and not cancel_event.is_set():
            # Updates refreshes only our repo, so Debian's index can be missing (recovery
            # before 0.1.0-38 deleted it) or name versions the mirrors have dropped.
            progress(
                "Updating package lists", 0.0, "This can take a minute.", False, cancellable=True
            )
            self._manager.sync_db(cancel_event)
            if not cancel_event.is_set():
                ok = download()
            if not ok and not cancel_event.is_set():
                removed = self._manager.would_remove(packages)
        if cancel_event.is_set():
            progress(CANCELLED, 0.0, "", True)
            return False
        if ok:
            return True
        logger.error("apt: %s", "\n".join(output))
        if removed:
            logger.error("not installing %s: it would remove %s", packages, removed)
            what = removed[0] if len(removed) == 1 else f"{len(removed)} packages"
            progress("Not installed", 0.0, f"It would remove {what}.", True, output=output)
        else:
            reason = explain(output) or "Download failed."
            progress(reason, 0.0, "Nothing was changed.", True, output=output)
        return False

    def install_packages(
        self,
        packages: list[str],
        progress: ProgressCallback,
        cancel_event: threading.Event,
    ) -> bool:
        """Run download/install on a worker thread and report progress."""

        def _run() -> None:
            label = self._pkg_label(packages)
            if not self._prepare(progress, cancel_event):
                return
            if not self._download(packages, label, progress, cancel_event):
                return

            before = self._manager.versions_before(packages)
            output: list[str] = []

            def on_step(step: Step) -> None:
                frac = _DOWNLOAD_END + (_INSTALL_END - _DOWNLOAD_END) * step.frac
                progress(step.title, frac, step.detail, False)

            progress("Installing", _DOWNLOAD_END, label, False)
            if not self._manager.install(packages, on_step, output.append):
                logger.error("apt: %s", "\n".join(output))
                progress("Install failed", _DOWNLOAD_END, "Restoring old versions...", False)
                failed = self._manager.restore(before)
                if len(failed) > 1:
                    status = f"Could not restore {len(failed)} packages."
                elif failed:
                    status = f"Could not restore {failed[0]}."
                else:
                    status = "Old versions restored."
                progress(explain(output) or "Install failed.", 0.0, status, True, output=output)
                return

            # Installing one package can upgrade others.
            touched = list(dict.fromkeys([*packages, *before]))
            if _restart_services(touched, progress):
                return

            self._remove_from_update_cache(touched)
            progress("Installed", 1.0, label, True)

        threading.Thread(target=_run, daemon=True).start()
        return True


class RealServiceBackend(ServiceBackend):
    """systemd lifecycle and crash diagnostics."""

    def stop_main_app(self) -> bool:
        return stop_main_app()

    def start_main_app(self) -> bool:
        return start_main_app()

    def restart_jack(self) -> bool:
        return restart_jack()

    def restart_mod(self) -> bool:
        return restart_mod()

    def diagnose_services(self, services: list[str]) -> CrashInfo:
        return diagnose_services(services)

    def reboot(self) -> None:
        import subprocess

        subprocess.run(["sudo", "systemctl", "reboot"], check=False)

    def power_off(self) -> None:
        import subprocess

        subprocess.run(["sudo", "systemctl", "poweroff"], check=False)

    def recovery_sha(self) -> str:
        return recovery_sha()

    def crash_info(self) -> CrashInfo | None:
        return diagnose_crash()


def make_real_backends(
    paths: DevicePaths = DEVICE,
    display: DisplayBackend | None = None,
    input: InputBackend | None = None,
) -> AppBackends:
    manager = detect_package_manager(paths)
    return AppBackends(
        display=display or LcdDisplayBackend(paths=paths),
        input=input or GpioInputBackend(),
        data=RealDataBackend(manager, paths),
        services=RealServiceBackend(),
    )
