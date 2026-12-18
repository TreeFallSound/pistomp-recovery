from __future__ import annotations

from pistomp_recovery.device import DEVICE, DevicePaths
from pistomp_recovery.file_facet import FileFacet, TrackedFile


def make_config_facet(paths: DevicePaths = DEVICE) -> FileFacet:
    """Return a config FileFacet for registration by an entry point."""
    files: tuple[TrackedFile, ...] = (
        TrackedFile("default_config.yml", paths.config_dir / "default_config.yml"),
        TrackedFile("settings.yml", paths.config_dir / "settings.yml"),
    )
    return FileFacet(name="config", repo_dir=paths.recovery_dir / "config.git", files=files)
