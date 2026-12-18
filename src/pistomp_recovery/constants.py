from __future__ import annotations

# Marker file mod-ui writes into every bundle it installs from PatchStorage
# (see mod-ui utils/patchstorage.cpp). Its presence is how recovery tells a
# user-installed plugin apart from a factory one.
PATCHSTORAGE_MARKER: str = "patchstorage.json"
# Soft warning threshold for the plugins cache. Recovery only surfaces this as
# a warning; it does NOT auto-evict. Enforcement (refusing/pruning installs)
# belongs in mod-ui's PatchStorage installer, which owns plugin delivery.
PLUGINS_CACHE_WARN_BYTES: int = 512 * 1024 * 1024
LV2_PLUGINS_URL: str = "https://www.treefallsound.com/downloads/lv2plugins.tar.gz"

# Mutually exclusive in config.txt: exactly one is uncommented. Keep in step
# with pistomp-audio's seed.sh and the config.txt shipped by
# ../pi-gen-pistomp/stage2/05-pistomp/files/.
AUDIO_CARD_OVERLAYS: tuple[str, ...] = (
    "audioinjector-wm8731-audio",
    "iqaudio-codec",
    "hifiberry-dacplusadc",
)


LCD_WIDTH: int = 320
LCD_HEIGHT: int = 240

FACTORY_BRANCH: str = "factory"
DEVICE_BRANCH: str = "device"

FACET_NAMES: tuple[str, ...] = ("config", "pedalboards", "plugins", "packages", "boot")


# apt Release file `Origin:` / `Label:` value for the pi-gen-pistomp custom repo.
# Used by AptManager.discover_packages() to identify which installed packages
# came from the pistomp repo (rather than Debian/Raspbian base).
PISTOMP_APT_ORIGIN: str = "pistomp"

# pacman repo name for the pi-gen-pistomp custom packages (Arch path).
PISTOMP_PACMAN_REPO: str = "pistomp"

# Which recovery domain each package's updates belong to. The four recovery
# domains are pedalboards / plugins / config / system; all currently-tracked
# packages are OS/audio infrastructure, so they map to "system". Per-domain
# plugin/config packages can be reassigned here without touching the UI.
DOMAIN_PEDALBOARDS: str = "pedalboards"
DOMAIN_PLUGINS: str = "plugins"
DOMAIN_CONFIG: str = "config"
DOMAIN_SYSTEM: str = "system"

# Maps each UI domain to the ordered list of facets that back it.
# This is the single source of truth used by all backends (real, emulator).
DOMAIN_FACETS: dict[str, tuple[str, ...]] = {
    DOMAIN_PEDALBOARDS: ("pedalboards",),
    DOMAIN_PLUGINS: ("plugins",),
    DOMAIN_CONFIG: ("config", "boot"),
    DOMAIN_SYSTEM: ("packages",),
}


def domain_for_package(pkg: str) -> str:
    return DOMAIN_SYSTEM


# Maps each package to the services that must be restarted after it is updated.
# Packages not listed here default to no restarts (conservative non-disruptive).
# Dict order determines the restart sequence (jack → mod-host → … → browsepy);
# pistomp_services() derives the full ordered service list from these values.
PACKAGE_SERVICES: dict[str, list[str]] = {
    "jack2-pistomp": ["jack", "mod-host", "mod-ui", "mod-ala-pi-stomp"],
    "mod-host-pistomp": ["mod-host", "mod-ui", "mod-ala-pi-stomp"],
    "mod-ui": ["mod-ui"],
    "pi-stomp": ["mod-ala-pi-stomp"],
    "mod-midi-merger": ["mod-host"],
    "mod-ttymidi": ["mod-host"],
    "amidithru": ["mod-amidithru"],
    "fluidsynth-headless": ["jack"],
    "sfizz-pistomp": ["jack"],
    "jack-capture": ["jack"],
    "hylia": ["jack"],
    "browsepy": ["browsepy"],
    "touchosc2midi": ["mod-touchosc2midi"],
}


def pistomp_services() -> list[str]:
    """All pi-stomp systemd services in restart order, derived from PACKAGE_SERVICES."""
    seen: list[str] = []
    for svcs in PACKAGE_SERVICES.values():
        for s in svcs:
            if s not in seen:
                seen.append(s)
    return seen


def services_for_packages(packages: list[str]) -> list[str]:
    chain = pistomp_services()
    seen: set[str] = set()
    extras: list[str] = []
    for pkg in packages:
        for svc in PACKAGE_SERVICES.get(pkg, []):
            if svc not in seen:
                seen.add(svc)
                if svc not in chain:
                    extras.append(svc)
    return [svc for svc in chain if svc in seen] + extras
