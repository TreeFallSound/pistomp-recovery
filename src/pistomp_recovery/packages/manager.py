"""Distro-agnostic package manager abstraction.

`PackageManager` is a structural Protocol; `PacmanManager` and `AptManager`
implement it for Arch Linux and Debian/Raspbian respectively.
`detect_package_manager()` picks the right one at runtime.
"""

from __future__ import annotations

import logging
import os
import re
import select
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Protocol

from pistomp_recovery.device import DEVICE, DevicePaths
from pistomp_recovery.packages.apt_progress import AptProgress, Step

logger = logging.getLogger(__name__)
# `apt list` output lines (LANG=C). Three shapes matter:
#   installed, upgradable:  foo/trixie,now 2.0-1 arm64 [upgradable from: 1.0-1]
#   never installed:        foo/trixie 2.0-1 arm64
#   removed, not purged:    foo/trixie,now 2.0-1 arm64 [residual-config]
# The suite field is matched loosely (it may carry a ",now" component) and
# says nothing reliable about installedness -- a "rc" package advertises
# ",now" too. check_updates() asks dpkg instead.
_UPGRADABLE_LINE = re.compile(r"^([^/\s]+)/\S+\s+(\S+)\s+\S+\s+\[upgradable from:\s+([^\]]+)\]")
# `apt-get install -s`: "Inst foo [1.0-1] (2.0-1 ...)", "Inst new (1.0-1 ...)", "Remv old [1.0-1]".
_PLANNED_LINE = re.compile(r"^(?:Inst|Remv) (\S+)")
_REMOVED_LINE = re.compile(r"^Remv (\S+)")
_AVAILABLE_LINE = re.compile(r"^([^/\s]+)/(\S+)\s+(\S+)\s+(\S+)(?:\s+\[[^\]]*\])?$")



def pistomp_apt_source_files(sources_dir: str) -> list[str]:
    """
    Absolute paths of the pistomp apt source lists in `sources_dir`.
    Covers the stable `pistomp.list` plus the opt-in `pistomp-testing.list`
    (trixie-testing) when the device was flashed for the pre-release channel
    """
    d = Path(sources_dir)
    if not d.is_dir():
        return []
    return sorted(str(p) for p in d.glob("pistomp*.list"))


@contextmanager
def _pistomp_scope(
    sources_dir: Path | None = None,
) -> Generator[list[str] | None, None, None]:
    """apt ``-o`` options that see only the pistomp sources; None without any.

    The package caches are kept off disk: a scoped run as root would replace
    the shared pkgcache.bin, and every unscoped apt call after it would rebuild
    the full cache in memory (22 s and 120 MB on a Pi 3A+).
    """
    source_files = pistomp_apt_source_files(str((sources_dir or DEVICE.apt_sources_dir)))
    if not source_files:
        yield None
        return
    parts_dir = tempfile.mkdtemp(prefix="pistomp-apt-src-")
    try:
        for src in source_files:
            os.symlink(src, os.path.join(parts_dir, os.path.basename(src)))
        yield [
            "-o", "Dir::Etc::sourcelist=/dev/null",
            "-o", f"Dir::Etc::SourceParts={parts_dir}",
            "-o", "Dir::Cache::pkgcache=",
            "-o", "Dir::Cache::srcpkgcache=",
        ]
    finally:
        shutil.rmtree(parts_dir, ignore_errors=True)


# How long to wait for another package tool, and how often to look.
_LOCK_WAIT_S: float = 120.0
_LOCK_POLL_S: float = 2.0
_CHANGELOG_TIMEOUT_S: float = 30.0

_NONINTERACTIVE = [
    "sudo",
    "env",
    "DEBIAN_FRONTEND=noninteractive",
    "LC_ALL=C",
    # Each thread buffers a whole 24 MB xz block, which can run a 512 MB Pi out of memory.
    "DPKG_DEB_THREADS_MAX=1",
]
# Nobody can answer dpkg's question about an edited config file: keep the edit.
_KEEP_EDITS = ["--force-confdef", "--force-confold"]


def _apt_install(*args: str) -> list[str]:
    """An ``apt-get install`` that never asks a question or removes a package."""
    return [
        *_NONINTERACTIVE,
        "apt-get",
        "install",
        "-y",
        "--no-remove",
        "-o",
        "DPkg::Lock::Timeout=60",
        "-o",
        "APT::Status-Fd=1",
        *(arg for force in _KEEP_EDITS for arg in ("-o", f"Dpkg::Options::={force}")),
        *args,
    ]


def _stream(
    cmd: list[str],
    line_callback: Callable[[str], None],
    cancel_event: threading.Event | None = None,
) -> bool:
    """Run ``cmd``, passing each non-empty output line to ``line_callback``.

    Stops the process and returns False once ``cancel_event`` is set.
    """
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    buf = ""
    while True:
        if cancel_event is not None and cancel_event.is_set():
            # sudo passes SIGTERM on to apt. SIGKILL would leave apt running.
            proc.terminate()
            proc.wait()
            return False
        r, _, _ = select.select([fd], [], [], 0.1)
        if fd in r:
            chunk = os.read(fd, 4096).decode(errors="replace")
            if not chunk:
                break
            buf += chunk
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                stripped = line.rstrip("\r")
                if stripped:
                    line_callback(stripped)
    if buf.rstrip("\r"):
        line_callback(buf.rstrip("\r"))
    proc.wait()
    return proc.returncode == 0


def _origin_packages_files(lists: Path, origin: str) -> list[Path]:
    """apt's Packages index files for every suite whose Release says ``Origin: origin``."""
    # Repos configured with [trusted=yes] only produce a plain Release file
    # (no InRelease), so both are checked.
    release_files = [
        *lists.glob("*_InRelease"),
        *[f for f in lists.glob("*_Release") if not f.name.endswith("_Release.gpg")],
    ]
    found: list[Path] = []
    for release_file in release_files:
        try:
            content = release_file.read_text(errors="replace")
        except OSError:
            continue
        if not any(line.strip() == f"Origin: {origin}" for line in content.splitlines()):
            continue
        # Same URL prefix, different suffix, e.g.
        #   host_pi-gen-pistomp_dists_trixie_InRelease
        #   host_pi-gen-pistomp_dists_trixie_main_binary-arm64_Packages
        suffix = "_InRelease" if release_file.name.endswith("_InRelease") else "_Release"
        prefix = release_file.name[: -len(suffix)]
        found += lists.glob(f"{prefix}_*_Packages")
    return found


def offered_versions(origin: str, lists_dir: str = "/var/lib/apt/lists") -> dict[str, set[str]]:
    """Every version of every package the suites of ``origin`` publish."""
    offered: dict[str, set[str]] = {}
    for pkg_file in _origin_packages_files(Path(lists_dir), origin):
        try:
            text = pkg_file.read_text(errors="replace")
        except OSError:
            continue
        name: str | None = None
        for line in text.splitlines():
            if line.startswith("Package: "):
                name = line[9:].strip()
            elif line.startswith("Version: ") and name is not None:
                offered.setdefault(name, set()).add(line[9:].strip())
            elif not line.strip():
                name = None
    return offered


def changed_versions(before: dict[str, str], now: dict[str, str]) -> list[tuple[str, str]]:
    """The previously installed packages in ``before`` that ``now`` has at another version."""
    return [
        (name, version)
        for name, version in before.items()
        if version not in ("not-installed", now[name])
    ]


class PackageManager(Protocol):
    """Minimal operations needed to query, install, and roll back packages."""

    def list_installed(self, names: tuple[str, ...]) -> dict[str, str]:
        """Return name→version for each tracked package ("not-installed" if absent)."""
        ...

    def sync_db(self, cancel_event: threading.Event | None = None) -> bool:
        """Sync the package DB (apt-get update / pacman -Sy). Returns True on success."""
        ...

    def sync_db_restricted(
        self, line_callback: Callable[[str], None], cancel_event: threading.Event
    ) -> bool:
        """Sync only the pistomp repo, streaming output lines via ``line_callback``.

        ``cancel_event`` is checked between lines; when set the subprocess is
        killed and the method returns False.  Returns True on success.
        """
        ...

    def check_updates(self, names: tuple[str, ...]) -> list[tuple[str, str, str]]:
        """Return (name, old_ver, new_ver) for packages with a newer candidate.

        Packages in `names` that are not installed are reported with
        old_ver "not-installed" when the repo offers them, so OTA rollouts
        of brand-new packages surface here alongside upgrades of installed
        ones.  Reads the index of the last sync.
        """
        ...

    def prepare(self, on_busy: Callable[[], None], cancel_event: threading.Event) -> bool:
        """Finish any interrupted install, first waiting for other package tools.

        Calls ``on_busy`` while it waits. Returns False if they never finished, or
        if ``cancel_event`` ended the wait.
        """
        ...

    def would_remove(self, names: list[str]) -> tuple[str, ...]:
        """The installed packages that installing ``names`` would remove."""
        ...

    def download(
        self,
        names: list[str],
        on_step: Callable[[Step], None],
        on_line: Callable[[str], None],
        cancel_event: threading.Event,
    ) -> bool:
        """Pre-download packages without installing. Returns True on success.

        Progress goes to ``on_step`` and other output to ``on_line``.
        """
        ...

    def install(
        self,
        names: list[str],
        on_step: Callable[[Step], None],
        on_line: Callable[[str], None],
    ) -> bool:
        """Install packages from the remote repo. Returns True on success.

        Fails rather than remove a package, and keeps edited config files.
        """
        ...

    def versions_before(self, names: list[str]) -> dict[str, str]:
        """Installed version of every package that installing ``names`` would touch.

        Taken before an install, for :meth:`restore`. New packages are
        "not-installed", and ones already broken are "half-installed".
        """
        ...

    def restore(self, before: dict[str, str]) -> tuple[str, ...]:
        """Undo a failed install, using only files already on the device.

        Returns the packages that are not back at their version in ``before``.
        """
        ...

    def install_version(self, name: str, version: str) -> bool:
        """Install a specific version of a package (for stamp/factory rollback)."""
        ...

    def description(self, name: str) -> str:
        """What a package is for, or "". Read from the last sync, without internet."""
        ...

    def changelogs(self, versions: dict[str, str]) -> dict[str, str]:
        """Fetch the changelog of each package at the given version.

        Packages whose changelog could not be fetched are left out.
        """
        ...

    def discover_packages(
        self, origin: str, lists_dir: str = "/var/lib/apt/lists"
    ) -> tuple[str, ...]:
        """Return all packages published by the repo identified by `origin`.

        Includes packages not installed on this system: a new package's
        OTA rollout can only reach already-deployed devices if the update
        check tracks it before dpkg knows about it. `lists_dir` is
        injectable for tests.

        `origin` is the repo-specific identifier (apt `Origin:` label or pacman
        repo name). Returns an empty tuple when discovery is not supported or
        the repo is not configured on this system.
        """
        ...

    def verify_packages(self, names: tuple[str, ...]) -> tuple[str, ...]:
        """Return the subset of `names` whose installed files differ from what
        the package manager recorded at install time.

        Uses dpkg --verify (apt) or pacman -Qkk (pacman). Packages with no
        checksum records (e.g. built with dpkg-deb --build without md5sums) are
        silently skipped and will never appear in the result.
        """
        ...


class PacmanManager:
    """PackageManager backed by pacman (Arch Linux / Arch Linux ARM)."""

    def list_installed(self, names: tuple[str, ...]) -> dict[str, str]:
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["pacman", "-Q"], capture_output=True, text=True, check=False
        )
        all_pkgs: dict[str, str] = {}
        for line in result.stdout.strip().split("\n"):
            parts = line.split(None, 1)
            if len(parts) == 2:
                all_pkgs[parts[0]] = parts[1].strip()
        return {name: all_pkgs.get(name, "not-installed") for name in names}

    def sync_db(self, cancel_event: threading.Event | None = None) -> bool:
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["sudo", "pacman", "-Sy"], capture_output=True, check=False, text=True
        )
        return result.returncode == 0

    def sync_db_restricted(
        self, line_callback: Callable[[str], None], cancel_event: threading.Event
    ) -> bool:
        return _stream(["sudo", "pacman", "-Sy"], line_callback, cancel_event)

    def check_updates(self, names: tuple[str, ...]) -> list[tuple[str, str, str]]:
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["pacman", "-Qu", *names], capture_output=True, text=True, check=False
        )
        updates: list[tuple[str, str, str]] = []
        for line in result.stdout.strip().split("\n"):
            if not line:
                continue
            parts = line.split()
            if len(parts) >= 3:
                updates.append((parts[0], parts[1], parts[2]))
            elif len(parts) == 2:
                updates.append((parts[0], "unknown", parts[1]))
        # Not-installed names produce no pacman -Qu line; report the ones
        # the repo does offer so new-package rollouts surface (see Protocol).
        if result.returncode == 0:
            for name, avail in zip(names, self._available_versions(names)):
                if avail and name not in {u[0] for u in updates}:
                    updates.append((name, "not-installed", avail))
        return updates

    def prepare(self, on_busy: Callable[[], None], cancel_event: threading.Event) -> bool:
        return True

    def would_remove(self, names: list[str]) -> tuple[str, ...]:
        return ()

    def download(
        self,
        names: list[str],
        on_step: Callable[[Step], None],
        on_line: Callable[[str], None],
        cancel_event: threading.Event,
    ) -> bool:
        return _stream(
            ["sudo", "pacman", "-Sw", "--noconfirm", "--needed", *names], on_line, cancel_event
        )

    def install(
        self,
        names: list[str],
        on_step: Callable[[Step], None],
        on_line: Callable[[str], None],
    ) -> bool:
        return _stream(["sudo", "pacman", "-S", "--noconfirm", "--needed", *names], on_line)

    def versions_before(self, names: list[str]) -> dict[str, str]:
        return self.list_installed(tuple(names))

    def restore(self, before: dict[str, str]) -> tuple[str, ...]:
        return tuple(
            name
            for name, version in changed_versions(before, self.list_installed(tuple(before)))
            if not self.install_version(name, version)
        )

    def changelogs(self, versions: dict[str, str]) -> dict[str, str]:
        return {}

    def description(self, name: str) -> str:
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["pacman", "-Si", name], capture_output=True, text=True, check=False
        )
        for line in result.stdout.split("\n"):
            if line.startswith("Description"):
                return line.split(":", 1)[1].strip()
        return ""

    def install_version(self, name: str, version: str) -> bool:
        cache = Path("/var/cache/pacman/pkg")
        matches = sorted(cache.glob(f"{name}-{version}-*.pkg.tar*"))
        if matches:
            result: subprocess.CompletedProcess[str] = subprocess.run(
                ["sudo", "pacman", "-U", "--noconfirm", str(matches[0])],
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                return True
            logger.error("pacman version install failed: %s", result.stderr)
        logger.warning("Version %s for %s not found in cache", version, name)
        return False

    def discover_packages(
        self, origin: str, lists_dir: str = "/var/lib/apt/lists"
    ) -> tuple[str, ...]:
        # lists_dir is apt-specific (path to apt's list files); pacman reads
        # its sync databases directly, so it is accepted and ignored.
        return tuple(sorted(self._repo_packages(origin)))

    def _repo_packages(self, origin: str) -> set[str]:
        """Names of every package published by repo `origin` (installed or not)."""
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["pacman", "-Sl", origin], capture_output=True, text=True, check=False
        )
        if result.returncode != 0:
            logger.warning("pacman -Sl %s failed: %s", origin, result.stderr)
            return set()
        available: set[str] = set()
        for line in result.stdout.splitlines():
            # Format: <repo> <package> <version> [installed]
            parts = line.split()
            if len(parts) >= 3:
                available.add(parts[1])
        return available

    def _available_versions(self, names: tuple[str, ...]) -> tuple[str, ...]:
        """Candidate version per name, or "" when the repo does not offer it."""
        versions: dict[str, str] = {}
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["pacman", "-Si", *names], capture_output=True, text=True, check=False
        )
        if result.returncode == 0:
            current: str | None = None
            for line in result.stdout.splitlines():
                # Multi-record output, records separated by blank lines.
                if line.startswith("Name"):
                    current = line.partition(":")[2].strip()
                elif line.startswith("Version") and current is not None:
                    versions[current] = line.partition(":")[2].strip()
        return tuple(versions.get(n, "") for n in names)

    def verify_packages(self, names: tuple[str, ...]) -> tuple[str, ...]:
        installed = self.list_installed(names)
        dirty: list[str] = []
        for name in names:
            if installed.get(name) == "not-installed":
                continue
            result: subprocess.CompletedProcess[str] = subprocess.run(
                ["pacman", "-Qkk", name], capture_output=True, text=True, check=False
            )
            if result.returncode != 0:
                dirty.append(name)
        return tuple(dirty)


# "??5?????? c /etc/foo" or "missing     /usr/bin/foo"; "c" marks a conffile.
_VERIFY_LINE = re.compile(r"^(?:missing|\S{9,})\s+(?:(?P<attr>[a-z]) )?(?P<path>/.*)$")

# Packaged files that differ on every healthy device: postinst rewrites venv
# shebangs, Python rewrites its caches, and the image build strips the rest.
_EXPECTED_DRIFT = re.compile(
    r"^/opt/pistomp/venvs/[^/]+/bin/|/__pycache__(?:/|$)|^/usr/share/(?:doc|man|locale)/"
)


def _is_modified_file(line: str) -> bool:
    """True if a ``dpkg --verify`` line reports drift a reinstall should undo.

    Conffiles are the user's to edit, and a reinstall keeps them.
    """
    m = _VERIFY_LINE.match(line)
    return m is not None and m["attr"] != "c" and not _EXPECTED_DRIFT.search(m["path"])


class AptManager:
    """PackageManager backed by apt/dpkg (Debian, Raspbian, Ubuntu)."""

    def __init__(self, paths: DevicePaths = DEVICE) -> None:
        self._paths: DevicePaths = paths

    def list_installed(self, names: tuple[str, ...]) -> dict[str, str]:
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["dpkg-query", "-W", "-f=${Package}\t${db:Status-Abbrev}\t${Version}\n"],
            capture_output=True,
            text=True,
            check=False,
        )
        installed: dict[str, str] = {}
        name_set = set(names)
        for line in result.stdout.strip().split("\n"):
            parts = line.split("\t")
            if len(parts) == 3:
                pkg, status, version = parts[0], parts[1], parts[2].strip()
                if pkg in name_set and status.startswith("ii"):
                    installed[pkg] = version
        return {name: installed.get(name, "not-installed") for name in names}

    def sync_db(self, cancel_event: threading.Event | None = None) -> bool:
        return _stream([*_NONINTERACTIVE, "apt-get", "update"], logger.debug, cancel_event)

    def sync_db_restricted(
        self, line_callback: Callable[[str], None], cancel_event: threading.Event
    ) -> bool:
        # The scope skips the slow Debian/raspi mirrors. List-Cleanup=0 is
        # what keeps their indexes: by default apt deletes every index of a
        # source not in this run, leaving apt unable to resolve any Debian
        # dependency until a full update. The cost is that a pistomp list
        # removed by hand keeps its suite's index until then;
        # change_apt_channel runs a full update for exactly that reason.
        with _pistomp_scope(self._paths.apt_sources_dir) as scope:
            if scope is None:
                line_callback("No pistomp apt sources found.")
                return False
            # By default apt exits 0 when it can't reach a server.
            return _stream(
                [
                    *_NONINTERACTIVE,
                    "apt-get",
                    "update",
                    *scope,
                    "-o",
                    "APT::Get::List-Cleanup=0",
                    "-o",
                    "APT::Update::Error-Mode=any",
                ],
                line_callback,
                cancel_event,
            )

    def sync_all_streaming(self, line_callback: Callable[[str], None]) -> bool:
        """``apt-get update`` over every source, streaming its output.

        Unlike sync_db_restricted, this drops the index files of a suite
        whose list was removed, so apt stops offering its versions.
        """
        return _stream([*_NONINTERACTIVE, "apt-get", "update"], line_callback)

    def install_exact(
        self,
        versions: dict[str, str],
        on_step: Callable[[Step], None],
        on_line: Callable[[str], None],
    ) -> bool:
        """Install each package at exactly the given version, downgrading or
        reinstalling as needed, in one transaction so their dependencies on
        each other hold.
        """
        return _stream(
            _apt_install(
                "--reinstall",
                "--allow-downgrades",
                *(f"{name}={version}" for name, version in sorted(versions.items())),
            ),
            AptProgress(on_step, on_line),
        )

    def check_updates(self, names: tuple[str, ...]) -> list[tuple[str, str, str]]:
        # `apt list` (not --upgradeable) also reports available-but-not-
        # installed packages, which is how a brand-new repo package reaches
        # already-deployed devices. Both shapes are matched in one pass.
        # Scoped, so a Raspberry Pi archive build of a package pistomp forks
        # (rpi-preseed) is not offered as its update.
        with _pistomp_scope(self._paths.apt_sources_dir) as scope:
            result: subprocess.CompletedProcess[str] = subprocess.run(
                ["apt", *(scope or []), "list"],
                capture_output=True,
                text=True,
                check=False,
                env={**os.environ, "LANG": "C", "LC_ALL": "C"},
            )
        name_set = set(names)
        # Installedness comes from dpkg, never from the `apt list` line: a
        # package removed-but-not-purged (dpkg state "rc") still prints a
        # ",now" suite component, and reading that as "installed" hides the
        # package from updates forever.
        installed = self.list_installed(names)
        updates: list[tuple[str, str, str]] = []
        for line in result.stdout.split("\n"):
            m = _UPGRADABLE_LINE.match(line)
            if m and m.group(1) in name_set:
                updates.append((m.group(1), m.group(3), m.group(2)))
                continue
            m = _AVAILABLE_LINE.match(line)
            if m and m.group(1) in name_set and installed[m.group(1)] == "not-installed":
                updates.append((m.group(1), "not-installed", m.group(3)))
        return updates

    def prepare(self, on_busy: Callable[[], None], cancel_event: threading.Event) -> bool:
        # apt refuses to run at all until dpkg has finished an interrupted install.
        cmd = [*_NONINTERACTIVE, "dpkg", *_KEEP_EDITS, "--configure", "-a"]
        deadline = time.monotonic() + _LOCK_WAIT_S
        while True:
            result: subprocess.CompletedProcess[str] = subprocess.run(
                cmd, capture_output=True, text=True, check=False
            )
            if "lock was locked by" not in result.stderr:
                if result.returncode != 0:
                    logger.error("dpkg --configure -a failed: %s", result.stderr.strip())
                break
            if time.monotonic() >= deadline:
                logger.error("gave up waiting: %s", result.stderr.strip())
                return False
            on_busy()
            if cancel_event.wait(_LOCK_POLL_S):
                return False
        # Power lost while unpacking can leave a package half-copied or missing a
        # dependency. apt repairs that only when asked for no package by name.
        if self._half_installed():
            self._run_logged(_apt_install("--fix-broken"))
        return True

    def would_remove(self, names: list[str]) -> tuple[str, ...]:
        return tuple(m[1] for m in map(_REMOVED_LINE.match, self._simulate(names)) if m)

    def _simulate(self, names: list[str]) -> list[str]:
        """apt's plan for installing ``names``, removals included."""
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["apt-get", "install", "-s", *names],
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "LANG": "C", "LC_ALL": "C"},
        )
        return result.stdout.splitlines()

    def download(
        self,
        names: list[str],
        on_step: Callable[[Step], None],
        on_line: Callable[[str], None],
        cancel_event: threading.Event,
    ) -> bool:
        return _stream(
            _apt_install("--reinstall", "--download-only", *names),
            AptProgress(on_step, on_line),
            cancel_event,
        )

    def install(
        self,
        names: list[str],
        on_step: Callable[[Step], None],
        on_line: Callable[[str], None],
    ) -> bool:
        # A new package cut off mid-copy already counts as this version to apt.
        return _stream(_apt_install("--reinstall", *names), AptProgress(on_step, on_line))

    def versions_before(self, names: list[str]) -> dict[str, str]:
        # Simulated, because installing one package can upgrade others.
        planned = {m[1] for m in map(_PLANNED_LINE.match, self._simulate(names)) if m}
        before = self.list_installed(tuple(sorted({*names, *planned})))
        # Already broken is not new: restore() removes new packages that fail.
        before.update(dict.fromkeys(self._half_installed(tuple(before)), "half-installed"))
        return before

    def restore(self, before: dict[str, str]) -> tuple[str, ...]:
        names = tuple(before)
        debs: list[str] = []
        for name, version in changed_versions(before, self.list_installed(names)):
            saved = self._saved_debs(name, version)
            if saved:
                debs.append(str(saved[0]))
            else:
                logger.error("no saved .deb of %s %s to restore", name, version)
        # dpkg, because apt also retries every half-installed package and gives up
        # when dependencies are unmet, which is the state a failed install leaves.
        dpkg = [*_NONINTERACTIVE, "dpkg"]
        if debs:
            self._run_logged([*dpkg, *_KEEP_EDITS, "-i", *debs])

        # A new package that never configured would fail every later apt run.
        broken = [n for n in self._half_installed(names) if before[n] == "not-installed"]
        if broken:
            self._run_logged([*dpkg, "--remove", *broken])

        failed = {name for name, _ in changed_versions(before, self.list_installed(names))}
        failed.update(self._half_installed(names))
        return tuple(sorted(failed))

    def _half_installed(self, names: tuple[str, ...] | None = None) -> list[str]:
        """The packages, of ``names`` or of all, that dpkg started but did not finish."""
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["dpkg-query", "-W", "-f=${Package}\t${db:Status-Abbrev}\t${Version}\n"],
            capture_output=True,
            text=True,
            check=False,
        )
        rows = [line.split("\t") for line in result.stdout.splitlines()]
        # Second letter of the status: n = not installed, c = only conffiles left, i = installed.
        return [
            row[0]
            for row in rows
            if (names is None or row[0] in names) and row[1][1] not in "nci"
        ]

    def _saved_debs(self, name: str, version: str) -> list[Path]:
        """Copies of exactly this version already on the device.

        The image stashes the factory .debs, and apt-get keeps what it downloads.
        """
        # Debian encodes ":" as "%3a" in .deb filenames.
        pattern = f"{name}_{version.replace(':', '%3a')}_*.deb"
        return [
            deb
            for directory in (self._paths.factory_debs_dir, self._paths.apt_cache_dir)
            for deb in sorted(directory.glob(pattern))
        ]

    @staticmethod
    def _run_logged(cmd: list[str]) -> None:
        result: subprocess.CompletedProcess[str] = subprocess.run(
            cmd, capture_output=True, text=True, check=False
        )
        if result.returncode != 0:
            logger.error("%s failed: %s", " ".join(cmd), result.stderr.strip())

    def install_version(self, name: str, version: str) -> bool:
        # Saved copies first: the repo keeps only the latest version.
        for deb in self._saved_debs(name, version):
            res: subprocess.CompletedProcess[str] = subprocess.run(
                [*_NONINTERACTIVE, "dpkg", *_KEEP_EDITS, "-i", str(deb)],
                capture_output=True,
                text=True,
            )
            if res.returncode == 0:
                return True
            logger.warning("dpkg install of %s failed: %s", deb, res.stderr)

        result: subprocess.CompletedProcess[str] = subprocess.run(
            _apt_install("--allow-downgrades", f"{name}={version}"),
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            logger.error("apt version install failed: %s", result.stderr)
            return False
        return True

    def description(self, name: str) -> str:
        result: subprocess.CompletedProcess[str] = subprocess.run(
            ["apt-cache", "show", "--no-all-versions", name],
            capture_output=True,
            text=True,
            check=False,
        )
        for line in result.stdout.splitlines():
            if line.startswith("Description"):
                return line.split(":", 1)[1].strip()
        return ""

    def changelogs(self, versions: dict[str, str]) -> dict[str, str]:
        with tempfile.TemporaryDirectory(prefix="pistomp-changelogs-") as tmp:
            try:
                subprocess.run(
                    [
                        "apt-get",
                        "changelog",
                        "--download-only",
                        "-o",
                        "Acquire::Retries=0",
                        *(f"{name}={version}" for name, version in versions.items()),
                    ],
                    cwd=tmp,
                    capture_output=True,
                    timeout=_CHANGELOG_TIMEOUT_S,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                logger.warning("Fetching changelogs timed out")
            found = {name: Path(tmp) / f"{name}.changelog" for name in versions}
            return {
                name: path.read_text(errors="replace")
                for name, path in found.items()
                if path.exists()
            }

    def discover_packages(
        self, origin: str, lists_dir: str | None = None
    ) -> tuple[str, ...]:
        available = set(offered_versions(origin, lists_dir or str(self._paths.apt_lists_dir)))
        if not available:
            logger.warning("No packages found for apt origin %r", origin)
            return ()

        # Deliberately NOT filtered to installed packages: check_updates()
        # needs the full repo set so a brand-new package can roll out to
        # already-deployed devices over OTA.
        return tuple(sorted(available))

    def verify_packages(self, names: tuple[str, ...]) -> tuple[str, ...]:
        installed = self.list_installed(names)
        dirty: list[str] = []
        for name in names:
            if installed.get(name) == "not-installed":
                # dpkg --verify errors on packages dpkg has never installed.
                continue
            result: subprocess.CompletedProcess[str] = subprocess.run(
                ["dpkg", "--verify", name], capture_output=True, text=True, check=False
            )
            # dpkg --verify exits 0 even when files differ.
            if any(_is_modified_file(line) for line in result.stdout.splitlines()):
                dirty.append(name)
        return tuple(dirty)


def detect_package_manager(paths: DevicePaths = DEVICE) -> PacmanManager | AptManager:
    """Return the appropriate PackageManager for this system."""
    if shutil.which("pacman"):
        return PacmanManager()
    if shutil.which("apt-get"):
        return AptManager(paths)
    raise RuntimeError("No supported package manager found (expected pacman or apt-get)")
