from __future__ import annotations

from pistomp_recovery.device import DEVICE, DevicePaths
from pistomp_recovery.file_facet import FileFacet, TrackedFile


def make_config_facet(paths: DevicePaths = DEVICE) -> FileFacet:
    """Return a config FileFacet for registration by an entry point."""
    repo_dir = paths.recovery_dir / "config.git"
    # The repo too, for a file deleted since the checkpoint.
    found = {path.name for folder in (paths.config_dir, repo_dir) for path in folder.glob("*.yml")}
    names = sorted(found | {"default_config.yml", "settings.yml"})
    files = tuple(TrackedFile(name, paths.config_dir / name) for name in names)
    return FileFacet(name="config", repo_dir=repo_dir, files=files)
