# pyright: reportPrivateUsage=false, reportUnusedFunction=false
"""Test fixtures: snapshot capture, fake input, and a real-backend device harness.

Every non-UI behaviour test runs the REAL implementation (facets, managers,
backends) against a temporary copy of ``tests/fixtures/device``: files captured from a
pedal, with the packages of the released OS 3.3.3 image and what Stable offered
it on 2026-12-26. Subprocesses are served by fixture executables
on PATH, so nothing touches the host or network.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Generator, Iterator
from unittest.mock import MagicMock

import numpy as np
import pytest
from PIL import Image

from pistomp_recovery.app import RecoveryAppCore
from pistomp_recovery.backends import AppBackends, DisplayBackend, InputBackend
from pistomp_recovery.backends_real import make_real_backends
from pistomp_recovery.device import DevicePaths
from pistomp_recovery.facet import clear_facets
from pistomp_recovery.packages import versions
from pistomp_recovery.service import BootMode, CrashInfo
from pistomp_recovery.ui.grid import CELL_H, CELL_W, COLS, ROWS, Grid
from pistomp_recovery.ui.raster import rasterise
from pistomp_recovery.ui.screens.menu_screen import MenuScreen as MS
from pistomp_recovery.ui.widgets.misc import Box, InputEvent

# The day the fixture's packages were captured, on a pedal in Toronto.
NOW = datetime(2026, 12, 26, 11, 0, tzinfo=timezone(timedelta(hours=-5)))

PROJECT_ROOT = Path(__file__).parent.parent
_TESTS_DIR = Path(__file__).parent
_SNAPSHOT_DIR = _TESTS_DIR / "snapshots"
_FIXTURE_DEVICE = _TESTS_DIR / "fixtures" / "device"
_FIXTURE_UNSTABLE = _TESTS_DIR / "fixtures" / "unstable"
_FIXTURE_JOURNALS = _TESTS_DIR / "fixtures" / "journals"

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
# Display stub — captures the panel's pixels without touching hardware
# ---------------------------------------------------------------------------


def screen_text(grid: Grid) -> str:
    """What the screen says, one line per row, with runs of spaces collapsed.

    An open dialog hides the screen behind it: then only its words, as one line.
    """
    rows = ["".join(grid.chars[y * grid.cols : (y + 1) * grid.cols]) for y in range(grid.rows)]
    top = next((y for y, row in enumerate(rows) if "╔" in row), None)
    if top is None:
        return "\n".join(" ".join(row.split()) for row in rows if row.strip())
    left, right = rows[top].index("╔"), rows[top].index("╗")
    inside = (row[left + 1 : right] for row in rows[top + 1 :] if row[left] == "║")
    return " ".join(" ".join(inside).split())


def _rgb565_to_image(data: bytes, size: tuple[int, int]) -> Image.Image:
    px = np.frombuffer(data, dtype=">u2").astype(np.uint16).reshape(size[1], size[0])
    r, g, b = px >> 11, (px >> 5) & 0x3F, px & 0x1F
    rgb = np.stack((r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2), axis=2)
    return Image.fromarray(rgb.astype(np.uint8))


class FakeDisplayBackend:
    """Panel stub: keeps its pixels between pushes, like the LCD, and records each frame."""

    def __init__(self) -> None:
        self._grid: Grid = Grid()
        self._panel: Image.Image = Image.new("RGB", (COLS * CELL_W, ROWS * CELL_H))
        self.frames: list[Image.Image] = []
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
        for box in rects if rects is not None else [Box(0, 0, COLS, ROWS)]:
            tile = _rgb565_to_image(rasterise(self._grid, box), (box.w * CELL_W, box.h * CELL_H))
            self._panel.paste(tile, (box.x * CELL_W, box.y * CELL_H))
        self.frames.append(self._panel.copy())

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
        """Have ``unit`` itself log ``lines``."""
        entries = [{"_SYSTEMD_UNIT": f"{unit}.service", "MESSAGE": line} for line in lines]
        self._write_journal("".join(json.dumps(entry) + "\n" for entry in entries))

    def replay_journal(self, name: str) -> None:
        """Use a journal captured from a pedal with ``journalctl -o json``."""
        self._write_journal((_FIXTURE_JOURNALS / f"{name}.jsonl").read_text())

    def _write_journal(self, text: str) -> None:
        self.write("/opt/pistomp/fixture-apt/journal.jsonl", text)

    def follow_unstable(self) -> None:
        """Move the pedal from Stable to Unstable: sources and indexes, not packages."""
        shutil.copytree(_FIXTURE_UNSTABLE, self.root, dirs_exist_ok=True)

    def _apt_state(self, name: str) -> Path:
        return self.path(f"/opt/pistomp/fixture-state/{name}")

    def hold(self, *steps: str) -> None:
        """Pause ``steps`` (update, download, install, restart) until released."""
        for step in steps:
            self.write(f"/opt/pistomp/fixture-state/hold-{step}", "")

    def release(self, step: str) -> None:
        self._apt_state(f"hold-{step}").unlink()

    def fail(self, step: str, error: str) -> None:
        self.write(f"/opt/pistomp/fixture-state/fail-{step}", error)

    def plan(self, *lines: str) -> None:
        """What apt's dry run says an install would do, such as ``Remv old [1.0]``."""
        self.write("/opt/pistomp/fixture-state/plan", "\n".join(lines) + "\n")

    def lock_packages(self) -> None:
        """Have another package tool hold dpkg's lock, until ``unlock_packages()``."""
        self.write("/opt/pistomp/fixture-state/dpkg-locked", "")

    def unlock_packages(self) -> None:
        self._apt_state("dpkg-locked").unlink()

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

    def _wait_menu(
        self, ready: Callable[[MS], bool], what: str, timeout: float, state: str = "PROGRESS"
    ) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            menu = self._menu()
            if menu is not None and menu._state == state and ready(menu):
                self.redraw()
                return
            time.sleep(0.01)
        raise RuntimeError(f"Progress never showed: {what}")

    def wait_progress(self, title: str, timeout: float = 10.0) -> None:
        """Wait until the progress screen shows ``title``, then draw it."""
        self._wait_menu(lambda m: m._progress_title == title, title, timeout)

    def wait_result(self, title: str = "", timeout: float = 10.0) -> None:
        """Wait until work ends in a popup starting with ``title``, then draw it."""
        self._wait_menu(
            lambda m: m._confirm_dialog is not None and m._confirm_dialog._title.startswith(title),
            f"result {title}",
            timeout,
            state="CONFIRM",
        )

    def wait_status(self, status: str, timeout: float = 10.0) -> None:
        """Wait until the progress screen's status line is ``status``, then draw it."""
        self._wait_menu(lambda m: m._status_text == status, status, timeout)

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

    def text(self) -> str:
        return screen_text(self.display.grid)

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
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[AppHarness, None, None]:
    """The real app with real backends on the device fixture and injected input."""
    device.make_initialised_pedalboards()
    backends = make_real_backends(device.paths, display=fake_display, input=fake_input)
    # Otherwise these ask the machine running the tests.
    monkeypatch.setattr(backends.data, "has_internet", lambda: True)
    monkeypatch.setattr(versions, "_now", lambda: NOW)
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


def _dirty_rect(a: Image.Image, b: Image.Image) -> str:
    """Human-readable bounding box of the pixels where two RGB frames differ."""
    if a.size != b.size:
        return f"size {a.size} != {b.size}"
    ys, xs = np.where(np.any(np.asarray(a) != np.asarray(b), axis=2))
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())
    return f"({x0}, {y0})-({x1}, {y1}) [{x1 - x0 + 1}x{y1 - y0 + 1}px]"


def assert_snapshot(image: Image.Image, name: str, *, update: bool = False) -> None:
    path = _SNAPSHOT_DIR / f"{name}.png"
    rgb = image.convert("RGB")
    if update or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        rgb.save(path)
        return
    expected = Image.open(path).convert("RGB")
    if rgb.size == expected.size and rgb.tobytes() == expected.tobytes():
        return
    raise AssertionError(
        f"Snapshot mismatch: {name} - dirty rect {_dirty_rect(rgb, expected)} "
        f"(re-run with --snapshot-update to accept)"
    )


@pytest.fixture
def snapshot(
    request: pytest.FixtureRequest,
    fake_display: FakeDisplayBackend,
    snapshot_update: bool,
) -> Callable[..., None]:
    """Assert the latest LCD frame matches a stored PNG snapshot.

    Path is auto-derived from the test file and function name.
    """
    counter = [0]
    rel = Path(request.path).relative_to(_TESTS_DIR)
    module: str = str(rel.with_suffix(""))
    test: str = str(request.node.name)  # type: ignore[union-attr]
    captured: dict[str, Image.Image] = {}

    def _assert(suffix: str | None = None) -> None:
        if suffix is None:
            suffix = str(counter[0])
            counter[0] += 1
        frame = fake_display.frames[-1]
        name = f"{module}/{test}/{suffix}"

        prior = captured.get(name)
        if prior is not None and prior.tobytes() != frame.tobytes():
            raise AssertionError(
                f"Snapshot changed: '{name}' was captured earlier in this test with a "
                f"different frame — the screen did not return to its prior state. "
                f"Dirty rect {_dirty_rect(frame, prior)}."
            )
        captured[name] = frame

        assert_snapshot(frame, name, update=snapshot_update)

    return _assert


__all__ = [
    "AppHarness",
    "AppBackends",
    "DeviceFixture",
    "FakeDisplayBackend",
    "FakeEncoder",
    "FakeInputBackend",
    "assert_snapshot",
    "run_fixture",
    "screen_text",
]
