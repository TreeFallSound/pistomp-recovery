from __future__ import annotations

import json
import logging
from pathlib import Path

from pistomp_recovery.constants import PISTOMP_APT_ORIGIN
from pistomp_recovery.device import DEVICE, DevicePaths
from pistomp_recovery.facet import RollbackTarget
from pistomp_recovery.items import Action, Item
from pistomp_recovery.packages.manager import PackageManager, detect_package_manager

logger = logging.getLogger(__name__)


class PackageFacet:
    """Recovery facet for tracked system packages (distro-agnostic)."""

    name = "packages"

    def __init__(
        self,
        manager: PackageManager,
        packages: tuple[str, ...] | None = None,
        paths: DevicePaths = DEVICE,
    ) -> None:
        self._manager = manager
        self._fixed_packages = packages
        self._factory_file: Path = paths.factory_packages_file

    @property
    def _packages(self) -> tuple[str, ...]:
        # Read each time: a refresh or a channel switch changes what the repo offers.
        if self._fixed_packages is not None:
            return self._fixed_packages
        return self._manager.discover_packages(PISTOMP_APT_ORIGIN)

    def init(self) -> None:
        return None

    def _collect_versions(self) -> dict[str, str]:
        return self._manager.list_installed(self._packages)

    def _read_factory_file(self) -> dict[str, str]:
        path = self._factory_file
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text())  # type: ignore[no-any-return]
        except (json.JSONDecodeError, OSError):
            logger.warning("Could not read factory packages file")
            return {}

    def stamp(self) -> str | None:
        """Packages have no checkpoint: that one ran doesn't show that all of them work."""
        return None

    def unverified_packages(self) -> tuple[str, ...]:
        # Not-installed packages (new OTA rollouts) have no checksum records;
        # dpkg --verify would error on them and flag the device dirty.
        installed = self._collect_versions()
        to_verify = tuple(n for n in self._packages if installed.get(n) != "not-installed")
        return self._manager.verify_packages(to_verify)

    def available_updates(self) -> list[tuple[str, str, str]]:
        return self._manager.check_updates(self._packages)

    @staticmethod
    def _update_item(name: str, old_ver: str, new_ver: str) -> Item:
        """Row for an available update. New packages carry no old version."""
        return Item(
            name=name,
            label=f"{name} {old_ver}" if old_ver != "not-installed" else name,
            dirty=False,
            right=f"\u2191{new_ver}",
            actions=[],
        )

    def remote_updates(self) -> list[Item]:
        updates = self.available_updates()
        items = [self._update_item(name, old_ver, new_ver) for name, old_ver, new_ver in updates]
        if len(items) > 1:
            items.append(
                Item(
                    name="all",
                    label="Update All",
                    dirty=False,
                    right=f"{len(items)} pkgs",
                    actions=[],
                )
            )
        return items

    def list_items(self) -> list[Item]:
        installed = self._collect_versions()
        items: list[Item] = []
        for pkg, version in self._read_factory_file().items():
            if pkg not in installed or version == "not-installed":
                continue
            changed = installed[pkg] != version
            items.append(
                Item(
                    name=pkg,
                    label=pkg + (" *" if changed else ""),
                    dirty=changed,
                    right=version,
                    actions=[
                        Action(
                            "Rollback to factory",
                            lambda p=pkg: self.rollback(p, "factory"),
                            confirm=f"Rollback {pkg}\nto factory?",
                        )
                    ],
                )
            )
        return items

    def rollback(self, name: str, target: RollbackTarget) -> None:
        version = self._read_factory_file().get(name) if target == "factory" else None
        if not version or version == "not-installed":
            logger.warning("No version found for %s in target %s", name, target)
            return
        logger.info("Rolling back %s to %s", name, version)
        self._manager.install_version(name, version)


def make_package_facet(
    manager: PackageManager | None = None,
    packages: tuple[str, ...] | None = None,
    paths: DevicePaths = DEVICE,
) -> PackageFacet:
    """Return a PackageFacet, auto-detecting the distro if manager is not given.

    Without ``packages`` it tracks whatever the pistomp repo offers.
    """
    return PackageFacet(manager or detect_package_manager(paths), packages, paths)


# Public re-exports used by backends and entry points.
def list_package_items() -> list[Item]:
    return make_package_facet().list_items()


def rollback_package(name: str, target: RollbackTarget) -> None:
    make_package_facet().rollback(name, target)


def get_available_updates() -> list[tuple[str, str, str]]:
    return make_package_facet().available_updates()
