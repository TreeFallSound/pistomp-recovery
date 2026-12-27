# pyright: reportPrivateUsage=false, reportUnusedFunction=false
"""Test fixtures: snapshot capture, fake input, and a real-backend device harness.

Every non-UI behaviour test runs the REAL implementation (facets, managers,
backends) against a temporary copy of ``tests/fixtures/device`` — a real
captured pi-Stomp root (config files, pedalboards, package lists, apt lists,
ALSA states, plugin bundles). Subprocesses are served by fixture executables
on PATH, so nothing touches the host or network.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
import time
from pathlib import Path
from typing import Callable, Generator, Iterator
from unittest.mock import MagicMock

import pytest

from pistomp_recovery.app import RecoveryAppCore
from pistomp_recovery.backends import AppBackends, DisplayBackend, InputBackend
from pistomp_recovery.backends_real import RealDataBackend, make_real_backends
from pistomp_recovery.device import DevicePaths
from pistomp_recovery.facet import clear_facets
from pistomp_recovery.service import BootMode, CrashInfo
from pistomp_recovery.ui.grid import Grid
from pistomp_recovery.ui.screens.menu_screen import MenuScreen as MS
from pistomp_recovery.ui.widgets.misc import Box, InputEvent

PROJECT_ROOT = Path(__file__).parent.parent
_TESTS_DIR = Path(__file__).parent
_SNAPSHOT_DIR = _TESTS_DIR / "snapshots"
_FIXTURE_DEVICE = _TESTS_DIR / "fixtures" / "device"

_PI_MODULES: list[str] = [
    "alsaaudio",
    "board",
    "busio",
    "digitalio",
    "gpiozero",
    "lgpio",
    "rpi_lgpio",
    "neopixel",
    "spidev",
    "lilv",
    "adafruit_mcp3xxx",
    "adafruit_mcp3xxx.analog_in",
    "adafruit_mcp3xxx.mcp3008",
    "adafruit_rgb_display",
    "adafruit_rgb_display.ili9341",
    "adafruit_rgb_display.st7789",
    "adafruit_ssd1306",
]

for _mod in _PI_MODULES:
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()


# ---------------------------------------------------------------------------
# Display stub — captures rendered grids as text snapshots
# ---------------------------------------------------------------------------


class FakeDisplayBackend:
    """Display stub that records the grid text at every push."""

    def __init__(self) -> None:
        self._grid: Grid = Grid()
        self.frames: list[str] = []
        self.rects: list[list[Box] | None] = []

    @property
    def grid(self) -> Grid:
        return self._grid

    def init(self) -> None:
        self._grid.clear()

    def cleanup(self) -> None:
        pass

    def update(self, rects: list[Box] | None = None) -> None:
        self.rects.append(rects)
        self.frames.append(self._grid.snapshot())

    def transfer_ms(self, rect: Box | None = None) -> float:
        return 0.0


# ---------------------------------------------------------------------------
# Fake input — injectable encoder/click events for navigation tests
# ---------------------------------------------------------------------------


class FakeEncoder:
    def __init__(self) -> None:
        self._events: list[int] = []

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def poll(self) -> int:
        if self._events:
            return self._events.pop(0)
        return 0

    def inject(self, direction: int) -> None:
        self._events.append(direction)


class FakeInputBackend(InputBackend):
    """Event injector: the only stub in the app harness (hardware can't run in tests)."""

    def __init__(
        self,
        encoder: FakeEncoder | None = None,
        tweak1: FakeEncoder | None = None,
        tweak2: FakeEncoder | None = None,
    ) -> None:
        self._encoder = encoder or FakeEncoder()
        self._tweak1 = tweak1 or FakeEncoder()
        self._tweak2 = tweak2 or FakeEncoder()
        self._click_queue: list[bool] = []

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def inject_click(self, long: bool = False) -> None:
        self._click_queue.append(long)

    def poll(self) -> list[InputEvent]:
        events: list[InputEvent] = []
        direction = self._encoder.poll()
        if direction > 0:
            events.append(InputEvent.RIGHT)
        elif direction < 0:
            events.append(InputEvent.LEFT)
        tweak_dir = self._tweak1.poll()
        if tweak_dir > 0:
            events.append(InputEvent.TWEAK1_RIGHT)
        elif tweak_dir < 0:
            events.append(InputEvent.TWEAK1_LEFT)
        tweak2_dir = self._tweak2.poll()
        if tweak2_dir > 0:
            events.append(InputEvent.TWEAK2_RIGHT)
        elif tweak2_dir < 0:
            events.append(InputEvent.TWEAK2_LEFT)
        if self._click_queue:
            long = self._click_queue.pop(0)
            events.append(InputEvent.LONG_CLICK if long else InputEvent.CLICK)
        return events


# ---------------------------------------------------------------------------
# Device fixture root — real device data + fixture executables on PATH
# ---------------------------------------------------------------------------


class DeviceFixture:
    """A temporary pi-Stomp device root copied from the captured fixture tree."""

    def __init__(self, root: Path) -> None:
        self.root: Path = root
        self.paths: DevicePaths = DevicePaths(root)

    def path(self, rel: str) -> Path:
        return self.root / rel.lstrip("/")

    def write(self, rel: str, text: str) -> Path:
        p = self.path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def set_service(self, unit: str, state: str = "active", result: str = "success") -> None:
        state_dir = self.path("/opt/pistomp/fixture-state")
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / f"{unit}.state").write_text(state + "\n")
        (state_dir / f"{unit}.Result").write_text(result + "\n")

    def set_installed(self, versions: dict[str, str]) -> None:
        """Change the installed version of packages in the captured dpkg state."""
        status = self.path("/apt/dpkg-query.txt")
        rows = [line.split("\t") for line in status.read_text().splitlines()]
        status.write_text(
            "".join("\t".join([n, st, versions.get(n, ver)]) + "\n" for n, st, ver in rows)
        )

    def modify_file(self, package: str, path: str) -> None:
        """Make dpkg --verify report ``path`` of ``package`` as changed."""
        self.write(f"/opt/pistomp/fixture-state/{package}.verify", f"??5??????   {path}\n")

    def set_journal(self, unit: str, lines: list[str]) -> None:
        journal = self.path("/opt/pistomp/fixture-apt/journal")
        journal.mkdir(parents=True, exist_ok=True)
        (journal / f"{unit}.log").write_text("\n".join(lines) + "\n")

    def set_onfailure(self, unit: str, log: list[str]) -> None:
        journal = self.path("/opt/pistomp/fixture-apt/journal")
        journal.mkdir(parents=True, exist_ok=True)
        (journal / "_boot.log").write_text("\n".join(log) + "\n")

    def make_initialised_pedalboards(self) -> None:
        """Turn the captured pedalboards dir into a factory/device git repo."""
        from pistomp_recovery import git_util
        from pistomp_recovery.pedalboards import PedalboardFacet

        pb = self.paths.pedalboards_dir
        git_util.init_repo(pb)
        git_util.add_and_commit(pb, "initial pedalboards state")
        git_util.create_factory_branch(pb)
        git_util.git("config", "--local", "pistomp.factory-ref", "factory", cwd=pb)
        # Modify one board after the factory snapshot and stamp it on device.
        manifest = pb / "Guitar.pedalboard" / "manifest.ttl"
        manifest.write_text("# user preset\n")
        PedalboardFacet(self.paths).stamp_item("Guitar.pedalboard")

    def env(self) -> dict[str, str]:
        bindir = self.path("/opt/pistomp/fixture-bin")
        path = f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}"
        return {**os.environ, "PATH": path, "PISTOMP_FIXTURE_ROOT": str(self.root)}


@pytest.fixture
def device(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[DeviceFixture]:
    """A fresh copy of the captured device root; subprocesses resolve fixture shims."""
    root = tmp_path / "device"
    shutil.copytree(_FIXTURE_DEVICE, root, symlinks=True)
    for script in (root / "opt" / "pistomp" / "fixture-bin").iterdir():
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
    fixture = DeviceFixture(root)
    monkeypatch.setenv(
        "PATH",
        f"{fixture.path('/opt/pistomp/fixture-bin')}:{os.environ.get('PATH', '')}",
    )
    yield fixture
    clear_facets()


# ---------------------------------------------------------------------------
# App harness — real backends + fake display/input
# ---------------------------------------------------------------------------


class AppHarness:
    """Wraps a RecoveryAppCore with event injection and snapshot capture."""

    def __init__(
        self,
        app: RecoveryAppCore,
        display: DisplayBackend,
        input_backend: InputBackend,
    ) -> None:
        self.app = app
        self.display = display
        self.input = input_backend

    def inject(self, *events: InputEvent) -> None:
        for ev in events:
            self.app.handle_event(ev)
        self._flush()

    def _flush(self) -> None:
        if self.app._lcd_needs_update:
            self.app._flush_dirty()

    def drain(self, timeout: float = 3.0) -> None:
        """Wait for background work to finish and flush the resulting frames."""
        deadline = time.monotonic() + timeout
        waited = False
        while time.monotonic() < deadline:
            screen = self.app.current_screen()
            if not isinstance(screen, MS) or screen._state not in ("PROGRESS", "TAIL"):
                break
            self._flush()
            waited = True
            time.sleep(0.02)
        self._flush()
        if waited:
            self._flush()

    def redraw(self) -> None:
        self.app._lcd_needs_update = True
        self.app._pending_lcd_clip = None
        self._flush()

    def scroll_to(self, label: str) -> None:
        menu = self._menu()
        if menu is None:
            return
        for _ in range(len(menu._nav) * 2):
            target = menu._target_at(menu._nav[menu._sel])
            if target is not None and label in target.label:
                return
            self.inject(InputEvent.RIGHT)
        raise RuntimeError(f"Could not find target: {label}")

    def select(self, label: str) -> None:
        self.scroll_to(label)
        self.inject(InputEvent.CLICK)

    def long_press(self) -> None:
        self.inject(InputEvent.LONG_CLICK)

    def nav_labels(self) -> list[str]:
        menu = self._menu()
        if menu is None:
            return []
        labels: list[str] = []
        for pos in menu._nav:
            t = menu._target_at(pos)
            if t is not None:
                labels.append(t.label)
        return labels

    def row_labels(self) -> list[str]:
        menu = self._menu()
        if menu is None:
            return []
        return [t.label for row in menu._rows for t in row.targets]

    def _menu(self) -> MS | None:
        screen = self.app.current_screen()
        return screen if isinstance(screen, MS) else None


@pytest.fixture
def fake_encoder() -> FakeEncoder:
    return FakeEncoder()


@pytest.fixture
def fake_input(fake_encoder: FakeEncoder) -> FakeInputBackend:
    return FakeInputBackend(fake_encoder)


@pytest.fixture
def _fake_display() -> FakeDisplayBackend:
    return FakeDisplayBackend()


@pytest.fixture
def fake_display(_fake_display: FakeDisplayBackend) -> FakeDisplayBackend:
    return _fake_display


@pytest.fixture
def fake_lcd(fake_display: FakeDisplayBackend) -> FakeDisplayBackend:
    return fake_display


@pytest.fixture
def harness(
    device: DeviceFixture,
    fake_display: FakeDisplayBackend,
    fake_input: FakeInputBackend,
) -> Generator[AppHarness, None, None]:
    """The real app with real backends on the device fixture and injected input."""
    device.make_initialised_pedalboards()
    backends = make_real_backends(device.paths, display=fake_display, input=fake_input)
    # The device's repos already hold a known-good stamp and factory baseline.
    from pistomp_recovery.facet import all_facets

    backends.data.prepare()
    facets = all_facets()
    facets["config"].stamp()
    facets["boot"].stamp()
    crash_info = CrashInfo(
        boot_mode=BootMode.USER_RECOVERY,
        failed_service=None,
        crash_log="",
        crash_log_full="",
        service_states={},
    )
    app = RecoveryAppCore(backends, crash_info, device.paths)
    app.init()
    app._flush_dirty()
    yield AppHarness(app, fake_display, fake_input)
    app.cleanup()


import subprocess  # noqa: E402


def run_fixture(cmd: list[str], device: DeviceFixture) -> subprocess.CompletedProcess[str]:
    """Run a real program with the device fixture's PATH (fixture shims)."""
    return subprocess.run(cmd, capture_output=True, text=True, env=device.env())


# ---------------------------------------------------------------------------
# Snapshot helpers
# ---------------------------------------------------------------------------


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--snapshot-update",
        action="store_true",
        default=False,
        help="Overwrite stored snapshots with current output",
    )


@pytest.fixture
def snapshot_update(request: pytest.FixtureRequest) -> bool:
    return bool(request.config.getoption("--snapshot-update"))


def assert_snapshot(text: str, name: str, *, update: bool = False) -> None:
    path = _SNAPSHOT_DIR / f"{name}.txt"
    if update or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return
    expected = path.read_text()
    assert text == expected, (
        f"Snapshot mismatch: {name} (re-run with --snapshot-update to accept)"
    )


@pytest.fixture
def snapshot(
    request: pytest.FixtureRequest,
    fake_display: FakeDisplayBackend,
    snapshot_update: bool,
) -> Callable[..., None]:
    """Assert the latest pushed grid matches a stored text snapshot."""
    counter = [0]
    rel = Path(request.path).relative_to(_TESTS_DIR)
    module: str = str(rel.with_suffix(""))
    test: str = str(request.node.name)  # type: ignore[union-attr]

    def _assert(suffix: str | None = None) -> None:
        if suffix is None:
            suffix = str(counter[0])
            counter[0] += 1
        assert_snapshot(
            fake_display.frames[-1],
            f"{module}/{test}/{suffix}",
            update=snapshot_update,
        )

    return _assert


__all__ = [
    "AppHarness",
    "AppBackends",
    "DeviceFixture",
    "FakeDisplayBackend",
    "FakeEncoder",
    "FakeInputBackend",
    "RealDataBackend",
    "assert_snapshot",
    "run_fixture",
]
