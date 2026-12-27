"""Shared recovery application core.

`RecoveryAppCore` owns the LCD menu flow, screen stack, and event loop.
It delegates all side effects (display, input, data, services) to injected
backends via `AppBackends`.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from pistomp_recovery import git_util
from pistomp_recovery.backends import AppBackends
from pistomp_recovery.constants import (
    AUDIO_CARD_OVERLAYS,
    DOMAIN_PLUGINS,
    DOMAIN_SYSTEM,
)
from pistomp_recovery.device import DEVICE, DevicePaths
from pistomp_recovery.items import Item, Row, Target
from pistomp_recovery.packages.channel import CHANNEL_LABELS, CHANNELS
from pistomp_recovery.service import MAIN_APP, BootMode, CrashInfo
from pistomp_recovery.ui.grid import COLS, ROWS, Grid
from pistomp_recovery.ui.screens import Screen
from pistomp_recovery.ui.screens.crash import CrashScreen
from pistomp_recovery.ui.screens.log_view import LogViewScreen
from pistomp_recovery.ui.screens.menu_screen import MenuScreen
from pistomp_recovery.ui.widgets.header import ICON_BACK, ICON_EXIT
from pistomp_recovery.ui.widgets.misc import Box, InputEvent
from pistomp_recovery.util import human_size

_RESTART_MAX_COLS: int = COLS - 2

logger = logging.getLogger(__name__)

POLL_INTERVAL: float = 0.03

MODE_CHECKPOINT: str = "checkpoint"
MODE_FACTORY: str = "factory"
MODE_UPDATES: str = "updates"

_MODE_TITLES: dict[str, str] = {
    MODE_CHECKPOINT: "Reset to Checkpoint",
    MODE_FACTORY: "Factory Reset",
    MODE_UPDATES: "Updates",
}


class RecoveryAppCore:
    """Recovery UI that works with any `AppBackends` implementation."""

    def __init__(
        self,
        backends: AppBackends,
        crash_info: CrashInfo,
        paths: DevicePaths = DEVICE,
    ) -> None:
        self._backends: AppBackends = backends
        self._paths: DevicePaths = paths
        self._crash_info: CrashInfo = crash_info
        self._boot_mode: BootMode = crash_info.boot_mode
        self._running: bool = True
        # Dirty-rect state mirrors pi-stomp's PanelStack:
        #   _lcd_needs_update=False            → clean, nothing to push
        #   _lcd_needs_update=True, clip=None  → full-screen redraw pending
        #   _lcd_needs_update=True, clip=Box   → coalesced partial push pending
        # Starts full-screen-pending so the first frame draws.
        self._lcd_needs_update: bool = True
        self._pending_lcd_clip: Box | None = None
        self._screen_stack: list[Screen] = []
        self._setup: threading.Thread = threading.Thread(target=backends.data.prepare)
        self._main_menu: MenuScreen | None = None
        self._modified_packages: tuple[str, ...] = ()

    def _mark_dirty(self, rect: Box | None = None) -> None:
        """Record a dirty region; drawing and pushing happen on the main loop."""
        if rect is None or (self._lcd_needs_update and self._pending_lcd_clip is None):
            # Full-screen pending (push/pop/thread) — always deferred.
            self._pending_lcd_clip = None
            self._lcd_needs_update = True
            return

        if rect.is_empty():
            return
        if self._pending_lcd_clip is None:
            self._pending_lcd_clip = rect
        else:
            self._pending_lcd_clip = self._pending_lcd_clip.union(rect)
        self._lcd_needs_update = True

    @property
    def grid(self) -> Grid:
        return self._backends.display.grid

    # -- lifecycle ----------------------------------------------------------

    def init(self) -> None:
        # systemd has stopped it already, unless we were launched by hand.
        if self._crash_info.service_states.get(MAIN_APP) not in ("inactive", "failed"):
            self._backends.services.stop_main_app()
        self._backends.display.init()
        self._show_first_screen()
        self._flush_dirty()
        logger.info("First screen up (boot mode: %s)", self._boot_mode.name)

        self._backends.input.start()
        self._setup.start()

    def _show_first_screen(self) -> None:
        if self._boot_mode == BootMode.CRASH_RECOVERY:

            def _show_log() -> None:
                log_lines = self._crash_info.crash_log_full.strip().split("\n")
                log_screen = LogViewScreen(
                    self.grid,
                    log_lines,
                    on_back=self.pop_screen,
                )
                self.push_screen(log_screen)

            screen: CrashScreen = CrashScreen(
                self.grid,
                on_resume=self._resume_main_app,
                on_recovery=self._show_main_menu,
                on_show_log=_show_log,
                crash_info=self._crash_info,
            )
            self.push_screen(screen)
        else:
            self._show_main_menu()

    @property
    def running(self) -> bool:
        return self._running

    def stop(self) -> None:
        self._running = False

    def run(self) -> None:
        while self._running:
            events: list[InputEvent] = self._backends.input.poll()
            for event in events:
                self.handle_event(event)
            self._flush_dirty()
            time.sleep(POLL_INTERVAL)

    def _flush_dirty(self) -> None:
        """Draw the pending region (if any) and push it to the display."""
        if not self._lcd_needs_update:
            return
        clip = self._pending_lcd_clip
        self._pending_lcd_clip = None
        self._lcd_needs_update = False
        if clip is None:
            full = Box(0, 0, COLS, ROWS)
            self.draw_current_screen(full)
            self._backends.display.update([full])
        else:
            self.draw_current_screen(clip)
            self._backends.display.update([clip])

    def cleanup(self) -> None:
        self._backends.input.stop()
        # Killed mid-commit, git leaves an index.lock that blocks every later one.
        if self._setup.is_alive():
            self._setup.join()
        logger.info("Recovery app cleaned up")

    # -- screen stack -------------------------------------------------------

    def push_screen(self, screen: Screen) -> None:
        self._screen_stack.append(screen)
        self._mark_dirty(None)

    def pop_screen(self) -> None:
        if len(self._screen_stack) > 1:
            self._screen_stack.pop()
            self._mark_dirty(None)
            self._refresh_current_screen()

    def current_screen(self) -> Screen | None:
        return self._screen_stack[-1] if self._screen_stack else None

    def handle_event(self, event: InputEvent) -> None:
        screen: Screen | None = self.current_screen()
        if screen is None:
            return
        touched: list[Box] = screen.handle_event(event)
        for rect in touched:
            self._mark_dirty(rect)

    def draw_current_screen(self, clip: Box | None = None) -> None:
        screen: Screen | None = self.current_screen()
        if screen is not None:
            screen.draw(clip)

    # -- menus --------------------------------------------------------------

    def _push_menu(
        self,
        title: str,
        rows: list[Row],
        back: bool,
        *,
        mode: str = "",
        domain: str = "",
        reload_callback: Callable[[], None] | None = None,
        header_icon: Target | None = None,
    ) -> MenuScreen:
        icon: Target = header_icon or (
            Target(ICON_BACK, self.pop_screen)
            if back
            else Target(ICON_EXIT, self._resume_main_app)
        )
        screen: MenuScreen = MenuScreen(
            self.grid,
            title,
            rows,
            icon,
            mode=mode,
            domain=domain,
            reload_callback=reload_callback,
        )
        self.push_screen(screen)
        return screen

    def _build_main_menu_rows(self) -> list[Row]:
        services = self._backends.services
        card = self._backends.data.external_audio_device() or self._backends.data.audio_card()
        rows: list[Row] = [
            Row(
                (
                    Target(
                        "Restart Jack",
                        lambda: self._restart_service("Jack", ["jack"], services.restart_jack),
                    ),
                )
            ),
            Row(
                (
                    Target(
                        "Restart MOD",
                        lambda: self._restart_service("MOD", ["mod-host"], services.restart_mod),
                    ),
                )
            ),
            Row(prefix="---", separator=True),
            Row((Target("Updates", self._show_updates_menu),)),
        ]
        channel = self._backends.data.apt_channel()
        if channel is not None:
            rows.append(
                Row((Target(f"Channel: {CHANNEL_LABELS[channel]}", self._show_channel_menu),))
            )
        rows.append(Row((Target(f"Audio: {card or 'unknown'}", self._show_audio_card_menu),)))
        if channel is not None:
            rows.append(Row((Target("Reset Packages", self._check_modified_packages),)))
        rows += [
            Row(
                (
                    Target(
                        "Reset to Checkpoint",
                        lambda: self._show_domain_picker(MODE_CHECKPOINT),
                    ),
                )
            ),
            Row(
                (
                    Target(
                        "Factory Reset",
                        lambda: self._show_domain_picker(MODE_FACTORY),
                    ),
                )
            ),
            Row(prefix="---", separator=True),
            Row((Target("Reboot", self._reboot, confirm="Reboot now?"),)),
            Row((Target("Power Off", self._power_off, confirm="Power off now?"),)),
        ]
        return rows

    def _show_main_menu(self) -> None:
        self._main_menu = self._push_menu(
            "Recovery and Updates", self._build_main_menu_rows(), back=False
        )

    def _check_modified_packages(self) -> None:
        """Verify every package behind a popup, then list the modified ones."""
        screen: Screen | None = self.current_screen()
        if not isinstance(screen, MenuScreen):
            return
        menu = screen
        menu.open_busy("Checking installed files...")

        def _run() -> None:
            self._modified_packages = self._backends.data.unverified_packages()
            if self._modified_packages:
                menu.close_dialog()
                self._show_reset_packages_menu()
            else:
                menu.open_notice("Nothing to reset.\nNo package files have changed.")
            self._mark_dirty(None)

        threading.Thread(target=_run, daemon=True).start()

    def _show_reset_packages_menu(self) -> None:
        self._push_menu(
            "Reset Packages",
            self._reset_package_rows(),
            back=True,
            reload_callback=self._refresh_reset_packages_menu,
        )

    def _reset_package_rows(self) -> list[Row]:
        expanded = self._pi_stomp_expanded()
        return [
            Row(
                (
                    Target(
                        name,
                        lambda: None,
                        info=(
                            "Cannot reset pi-stomp: using git.\n"
                            "Run util/contract-git.sh to re-enable resets."
                        ),
                    )
                    if expanded and name == "pi-stomp"
                    else Target(
                        name,
                        lambda n=name: self._reinstall_package(n),
                        confirm=f"Reinstall {name}?\nChanges to its files will be lost.",
                    ),
                )
            )
            for name in self._modified_packages
        ]

    def _refresh_reset_packages_menu(self) -> None:
        if not self._modified_packages:
            self.pop_screen()
            return
        screen: Screen | None = self.current_screen()
        if isinstance(screen, MenuScreen):
            screen.set_rows(self._reset_package_rows())

    def _reinstall_package(self, name: str) -> None:
        screen: Screen | None = self.current_screen()
        if isinstance(screen, MenuScreen):
            menu = screen

            def progress(title: str, frac: float, status: str, done: bool) -> None:
                if done and frac >= 1.0:
                    self._modified_packages = tuple(
                        n for n in self._modified_packages if n != name
                    )
                menu.set_progress(title, frac, status, done=done)
                self._mark_dirty(None)

            self._backends.data.reinstall_package(name, progress)

    def _show_audio_card_menu(self) -> None:
        rows: list[Row] = []
        external = self._backends.data.external_audio_device()
        if external:
            rows += [
                Row(
                    (
                        Target(
                            "Reset to internal audio",
                            self._reset_audio_to_hat,
                            confirm=f"Switch from {external} to internal audio now?",
                        ),
                    )
                ),
                Row(prefix="---", separator=True),
            ]
        rows += [
            Row(
                (
                    Target(
                        name,
                        lambda n=name: self._switch_audio_card(n),
                        confirm=f"Switch to {name} and reboot now?",
                    ),
                )
            )
            for name in AUDIO_CARD_OVERLAYS
        ]
        self._push_menu("Audio Card", rows, back=True)

    def _reset_audio_to_hat(self) -> None:
        if self._backends.data.reset_audio_to_hat():
            self._resume_main_app()
            return
        rows: list[Row] = [
            Row(prefix="Could not reset audio."),
            Row(prefix=""),
            Row((Target("BACK", self.pop_screen),)),
        ]
        self._push_menu("Reset Audio Failed", rows, back=True)

    def _switch_audio_card(self, name: str) -> None:
        if self._backends.data.change_audio_card(name):
            self._reboot()
        else:
            logger.warning("Audio card change to %s failed; staying on menu", name)
            rows: list[Row] = [
                Row(prefix=f"Could not switch to {name}."),
                Row(prefix="Nothing was changed."),
                Row(prefix=""),
                Row((Target("BACK", self.pop_screen),)),
            ]
            self._push_menu("Audio Card Failed", rows, back=True)

    def _show_channel_menu(self) -> None:
        self._push_menu(
            "Update Channel",
            self._channel_rows(),
            back=True,
            reload_callback=self._refresh_channel_menu,
        )

    def _channel_rows(self) -> list[Row]:
        current = self._backends.data.apt_channel()
        return [
            Row(
                (
                    Target(
                        CHANNEL_LABELS[name],
                        lambda n=name: self._change_channel(n),
                        confirm=self._channel_confirm(current, name),
                    ),
                ),
                right="current" if name == current else "",
            )
            for name in CHANNELS
        ]

    @staticmethod
    def _channel_confirm(current: str | None, target: str) -> str:
        label = CHANNEL_LABELS[target]
        if current is not None and CHANNELS.index(target) > CHANNELS.index(current):
            risk = (
                "Pre-release packages may have bugs."
                if target == "testing"
                else "Untested builds from main may break things."
            )
            return f"Switch to {label}?\n{risk}"
        ask = f"Re-sync with {label}?" if target == current else f"Switch to {label}?"
        return f"{ask}\nNewer or modified packages will be reverted."

    def _change_channel(self, target: str) -> None:
        screen: Screen | None = self.current_screen()
        if not isinstance(screen, MenuScreen):
            return
        menu = screen

        def progress(title: str, frac: float, status: str, done: bool) -> None:
            menu.set_progress(title, frac, status, done=done)
            self._mark_dirty(None)

        progress(f"Switching to {CHANNEL_LABELS[target]}", 0.0, "", False)
        self._backends.data.change_apt_channel(target, progress)

    def _refresh_channel_menu(self) -> None:
        screen: Screen | None = self.current_screen()
        if isinstance(screen, MenuScreen):
            screen.set_rows(self._channel_rows())
        if self._main_menu is not None:
            self._main_menu.set_rows(self._build_main_menu_rows())

    def _show_domain_picker(self, mode: str) -> None:
        rows: list[Row] = []
        for domain, label in self._backends.data.domains(mode):
            if mode == MODE_FACTORY and domain == DOMAIN_PLUGINS:
                summary = self._backends.data.domain_summary(mode, domain)
                rows.append(
                    Row(
                        (Target(label, self._show_factory_plugins_menu),),
                        right=summary,
                    )
                )
                continue
            items = self._backends.data.domain_items(mode, domain)
            count = sum(1 for it in items if it.name != "all")
            summary = self._backends.data.domain_summary(mode, domain)
            right: str = summary or self.badge(mode, count)
            rows.append(
                Row(
                    (Target(label, lambda m=mode, d=domain: self._show_domain(m, d)),),
                    right=right,
                )
            )
        self._push_menu(
            _MODE_TITLES[mode],
            rows,
            back=True,
            mode=mode,
            reload_callback=lambda m=mode: self._refresh_domain_picker(m),
        )

    def _show_factory_plugins_menu(self) -> None:
        menu = self._push_menu("Factory Plugins", [], back=True)
        menu.set_progress("Factory Plugins", 0.0, "Checking download size...", done=False)
        self._mark_dirty(None)

        def _fetch() -> None:
            size = self._backends.data.factory_plugin_size()
            size_str = human_size(size) if size is not None else "unknown size"
            confirm = f"Reset all factory plugins?\n{size_str} download"

            def _do_reset() -> None:
                def _progress(status: str, frac: float, detail: str, done: bool) -> None:
                    menu.set_progress(status, frac, detail, done=done)
                    self._mark_dirty(None)

                self._backends.data.reset_factory_plugins(_progress)

            menu.set_rows(
                [Row((Target("Reset all factory plugins", _do_reset, confirm=confirm),))]
            )
            menu.clear_progress()
            self._mark_dirty(None)

        threading.Thread(target=_fetch, daemon=True).start()

    def _show_updates_menu(self) -> None:
        """Push the updates list, streaming apt output to a live tail view."""
        cancel_event = threading.Event()
        menu = self._push_menu(
            _MODE_TITLES[MODE_UPDATES],
            [],
            back=True,
            mode=MODE_UPDATES,
            domain=DOMAIN_SYSTEM,
            reload_callback=lambda: self._refresh_domain(MODE_UPDATES, DOMAIN_SYSTEM),
        )
        menu.set_tail(_MODE_TITLES[MODE_UPDATES], lambda: cancel_event.set())
        self._mark_dirty(None)

        def _run() -> None:
            def on_line(line: str) -> None:
                menu.append_tail(line)
                self._mark_dirty(None)

            self._backends.data.refresh_package_db_streaming(on_line, cancel_event)
            if cancel_event.is_set():
                self.pop_screen()
                return
            menu.append_tail("")
            menu.append_tail("Done.")
            self._mark_dirty(None)
            cancel_event.wait(0.5)
            if cancel_event.is_set():
                self.pop_screen()
                return
            items = self._backends.data.domain_items(MODE_UPDATES, DOMAIN_SYSTEM)
            rows = self._build_domain_rows(items, MODE_UPDATES, DOMAIN_SYSTEM)
            menu.set_rows(rows)
            menu.clear_tail()
            self._mark_dirty(None)

        threading.Thread(target=_run, daemon=True).start()

    @staticmethod
    def badge(mode: str, count: int) -> str:
        if count == 0:
            return ""
        return f"{count} available"

    def _build_domain_rows(self, items: list[Item], mode: str, domain: str) -> list[Row]:
        """Build the row list for a domain screen, handling 'all' and special items."""
        if not items:
            empty = "No updates available" if mode == MODE_UPDATES else "Nothing to reset"
            return [Row((Target(empty, lambda: None, enabled=False),))]
        expanded = self._pi_stomp_expanded()
        pkg_names = [
            it.name
            for it in items
            if it.name != "all" and not (expanded and it.name == "pi-stomp")
        ]
        non_all_count: int = len([i for i in items if i.name != "all"])
        rows: list[Row] = []
        for it in items:
            if it.name == "all":
                # The "Update All" badge counts only packages we will actually
                # install — when pi-stomp is filtered out, that is fewer than
                # the total update count.
                all_right: str = (
                    f"{len(pkg_names)} pkgs"
                    if expanded and len(pkg_names) < non_all_count
                    else it.right
                )
                if expanded and len(pkg_names) < non_all_count:
                    all_target = Target(
                        it.label,
                        lambda names=pkg_names: self._install_packages(names),
                        confirm=(
                            f"Update all {len(pkg_names)} packages?"
                            " (pi-stomp skipped: using git)"
                        ),
                    )
                else:
                    all_target = Target(
                        it.label,
                        lambda names=pkg_names: self._install_packages(names),
                        confirm=f"Update all {len(pkg_names)} packages?",
                    )
                target = all_target
                rows.append(Row((target,), right=all_right))
            elif it.name == "pi-stomp" and expanded:
                status = self._pi_stomp_local_status()
                label = (
                    f"pi-stomp {status[0]}{'*' if status[1] else ''}"
                    if status is not None
                    else "pi-stomp"
                )
                target = Target(
                    label,
                    lambda: None,
                    info=(
                        "Cannot update pi-stomp: using git.\n"
                        "Run util/contract-git.sh to re-enable updates."
                    ),
                )
                # The new version cannot be applied; render the badge in red
                # to flag the upgrade as blocked.
                rows.append(Row((target,), right=it.right, right_color="error"))
            elif it.name.startswith("_"):
                # Informational/error items (e.g. "_offline" for no internet)
                target = Target(it.label, lambda: None, enabled=False)
                rows.append(Row((target,), right=it.right))
            else:
                target = self._item_target(it, mode, domain)
                rows.append(Row((target,), right=it.right))
        return rows

    def _show_domain(self, mode: str, domain: str) -> None:
        items: list[Item] = self._backends.data.domain_items(mode, domain)
        domain_label: str = self._domain_label(domain)
        rows = self._build_domain_rows(items, mode, domain)
        self._push_menu(
            domain_label,
            rows,
            back=True,
            mode=mode,
            domain=domain,
            reload_callback=lambda m=mode, d=domain: self._refresh_domain(m, d),
        )

    def _domain_label(self, domain: str) -> str:
        for dom, label in self._backends.data.domains():
            if dom == domain:
                return label
        return domain

    def _item_target(self, item: Item, mode: str, domain: str) -> Target:
        if mode == MODE_UPDATES:
            if item.actions:
                action = item.actions[0]
                return Target(
                    item.label,
                    self._wrap_with_refresh(action.callback, mode, domain),
                    confirm=action.confirm,
                )
            return Target(
                item.label,
                lambda it=item: self._show_package_detail(it, mode, domain),
            )
        if not item.actions:
            return Target(item.label, lambda: None, enabled=False)
        if len(item.actions) == 1:
            action = item.actions[0]
            return Target(
                item.label,
                self._wrap_with_refresh(action.callback, mode, domain),
                confirm=action.confirm,
            )
        return Target(
            item.label,
            lambda: self._show_item_detail(item, mode, domain),
        )

    def _show_package_detail(self, item: Item, mode: str, domain: str) -> None:
        """Push a detail screen showing description/changelog then an Install button."""
        name = item.name
        old_ver = item.label.removeprefix(name).strip()
        new_ver = item.right.lstrip("↑")

        install_target = Target(
            "Install",
            lambda: self._install_packages([name]),
        )

        def reload_cb() -> None:
            self.pop_screen()
            self._refresh_domain(mode, domain)

        menu = self._push_menu(
            name,
            [],
            back=True,
            mode=mode,
            domain=domain,
            reload_callback=reload_cb,
        )
        menu.set_progress(name, 0.0, "Loading...", done=False)
        self._mark_dirty(None)

        def _run() -> None:
            detail = self._backends.data.package_detail(name)
            # New packages (OTA rollouts) carry no installed version.
            version_line = f"{old_ver} → {new_ver}" if old_ver else f"install {new_ver}"
            rows: list[Row] = [
                Row(prefix=version_line),
                Row(prefix="---", separator=True),
            ]
            for line in detail:
                rows.append(Row(prefix=line, selectable=True))
            rows.append(Row(prefix="---", separator=True))
            rows.append(Row((install_target,)))
            menu.set_rows(rows)
            menu.clear_progress()
            self._mark_dirty(None)

        threading.Thread(target=_run, daemon=True).start()

    def _wrap_with_refresh(
        self,
        callback: Callable[[], None],
        mode: str,
        domain: str,
    ) -> Callable[[], None]:
        """Run a destructive action then refresh the current domain list."""

        def _run() -> None:
            callback()
            self._refresh_domain(mode, domain)

        return _run

    def _show_item_detail(self, item: Item, mode: str, domain: str) -> None:
        rows: list[Row] = [
            Row(
                (
                    Target(
                        a.label,
                        self._wrap_with_refresh(a.callback, mode, domain),
                        confirm=a.confirm,
                    ),
                )
            )
            for a in item.actions
        ]
        self._push_menu(
            item.label,
            rows,
            back=True,
            mode=mode,
            domain=domain,
            reload_callback=lambda m=mode, d=domain: self._refresh_domain(m, d),
        )

    # -- refresh ------------------------------------------------------------

    def _refresh_current_screen(self) -> None:
        """Refresh the screen we just landed on (used after popping)."""
        screen: Screen | None = self.current_screen()
        if not isinstance(screen, MenuScreen):
            return
        if screen.mode and screen.domain:
            self._refresh_domain(screen.mode, screen.domain)
        elif screen.mode:
            self._refresh_domain_picker(screen.mode)

    def _refresh_domain(self, mode: str, domain: str) -> None:
        """Rebuild the current domain list from fresh data; pop if empty."""
        items: list[Item] = self._backends.data.domain_items(mode, domain)
        screen: Screen | None = self.current_screen()
        menu: MenuScreen | None = screen if isinstance(screen, MenuScreen) else None
        if menu is None:
            return
        if not items:
            self.pop_screen()
            self._refresh_current_screen()
            return
        rows = self._build_domain_rows(items, mode, domain)
        menu.set_rows(rows)
        # Keep the parent picker badges accurate as well.
        for s in reversed(self._screen_stack[:-1]):
            if isinstance(s, MenuScreen) and s.mode == mode and not s.domain:
                self._refresh_domain_picker(mode, picker=s)
                break

    def _refresh_domain_picker(
        self,
        mode: str,
        picker: MenuScreen | None = None,
    ) -> None:
        """Refresh the domain picker so its right badges stay accurate."""
        if picker is None:
            screen: Screen | None = self.current_screen()
            if not isinstance(screen, MenuScreen):
                return
            picker = screen
        rows: list[Row] = []
        for domain, label in self._backends.data.domains(mode):
            items = self._backends.data.domain_items(mode, domain)
            count: int = sum(1 for it in items if it.name != "all")
            summary: str = self._backends.data.domain_summary(mode, domain)
            right: str = summary or self.badge(mode, count)
            rows.append(
                Row(
                    (Target(label, lambda m=mode, d=domain: self._show_domain(m, d)),),
                    right=right,
                )
            )
        picker.set_rows(rows)

    # -- package install with progress --------------------------------------

    def _pi_stomp_expanded(self) -> bool:
        """True if the pi-stomp source tree has an expanded git repo.

        When set (by util/expand-git.sh), apt upgrades would overwrite the
        developer's git-managed tree; recovery refuses pi-stomp updates.
        """
        return self._paths.pistomp_expanded_marker.exists()

    def _pi_stomp_local_status(self) -> tuple[str, bool] | None:
        """Return ``(short_hash, is_dirty)`` for the pi-stomp source tree."""
        return git_util.local_status(self._paths.pistomp_src_dir)

    def _install_packages(self, packages: list[str]) -> None:
        screen: Screen | None = self.current_screen()
        menu: MenuScreen | None = screen if isinstance(screen, MenuScreen) else None

        def progress(title: str, frac: float, status: str, done: bool) -> None:
            if menu is not None:
                menu.set_progress(title, frac, status, done=done)
                self._mark_dirty(None)

        self._backends.data.install_packages(packages, progress)

    # -- service restarts ---------------------------------------------------

    def _restart_service(
        self,
        label: str,
        service_names: list[str],
        restart_fn: Callable[[], bool],
    ) -> None:
        menu = self.current_screen()
        if not isinstance(menu, MenuScreen):
            return
        menu.set_progress(f"Restarting {label}...", 0.0, f"Restarting {label}...", False)
        self._mark_dirty(None)

        def _run() -> None:
            restart_fn()
            info: CrashInfo = self._backends.services.diagnose_services(service_names)
            if info.failed_service:
                self._push_restart_result(label, service_names, restart_fn, info)
            else:
                menu.set_progress(
                    f"{label} running",
                    1.0,
                    f"{label} restarted OK. Click to continue.",
                    done=True,
                )
            self._mark_dirty(None)

        threading.Thread(target=_run, daemon=True).start()

    def _push_restart_result(
        self,
        label: str,
        service_names: list[str],
        restart_fn: Callable[[], bool],
        info: CrashInfo,
    ) -> None:
        rows: list[Row] = []
        for svc, state in info.service_states.items():
            marker: str = "  <--" if state == "failed" else ""
            rows.append(Row(prefix=f"{svc}: {state}{marker}"[:_RESTART_MAX_COLS]))
        if info.crash_log:
            rows.append(Row(prefix=""))
            for line in info.crash_log.split("\n")[-5:]:
                rows.append(Row(prefix=line[:_RESTART_MAX_COLS]))
        rows.append(Row(prefix=""))

        def _retry() -> None:
            self.pop_screen()
            self._restart_service(label, service_names, restart_fn)

        rows.append(Row((Target("BACK", self.pop_screen), Target("RETRY", _retry))))
        self._push_menu(f"Restart {label} Failed", rows, back=True)

    # -- exit ---------------------------------------------------------------

    def _show_leaving(self, title: str) -> None:
        screen = self.current_screen()
        if isinstance(screen, MenuScreen):
            # done=True: a click returns to the menu if systemd refuses.
            screen.set_progress(title, 0.0, "", done=True)
        self._mark_dirty(None)
        self._flush_dirty()

    def _reboot(self) -> None:
        self._show_leaving("Rebooting...")
        self._backends.services.reboot()

    def _power_off(self) -> None:
        self._show_leaving("Powering off...")
        self._backends.services.power_off()

    def _resume_main_app(self) -> None:
        logger.info("Resuming main app")
        # Release LCD GPIO pins before starting services so mod-ui's
        # ExecStartPre=lcd-splash can claim them without a GPIO-busy error.
        self._backends.display.cleanup()
        self._backends.services.start_main_app()
        self._running = False
