# Packages and channels

Recovery updates only the packages in our own apt repo, found by `Origin: pistomp` in apt's downloaded lists. How that repo is built and published is in `pi-gen-pistomp`, `docs/OTA.md`.

`packages/manager.py` has a `PackageManager` protocol with two implementations. `AptManager` is what pedals use. `PacmanManager` is for an Arch image that nothing builds at present.

## Looking for updates

- `discover_packages()` returns every package the repo offers, installed or not. That is how a brand-new package reaches pedals that are already out there.
- The refresh reads our sources only, through a temporary `SourceParts` directory (`_pistomp_scope()`), because the Debian mirrors are slow. `APT::Get::List-Cleanup=0` stops apt deleting the Debian indexes meanwhile; without them no Debian dependency resolves.
- The scoped run keeps apt's package caches off disk. Otherwise every later apt call rebuilds the full cache: 22 s and 120 MB on a Pi 3A+.
- Whether a package is installed comes from `dpkg-query`, never from `apt list`, which marks a removed package as `now` too.

- A refresh that fails keeps the last list and says so. `APT::Update::Error-Mode=any` is what makes apt report it: by default it exits 0 when it can't reach a server.

**What's New** is the screen between the list and the install, the same for one package and for Update All. `whats_new()` fetches changelogs with `apt-get changelog`, which our repo supports through the `Changelogs:` line in its `Release` files, and shows every entry newer than the installed version. Pre-release entries are included, because the final one doesn't always repeat them. A changelog that can't be fetched never blocks the install.

If `~/pi-stomp` was turned into a git repo with `util/expand-git.sh`, recovery refuses to update `pi-stomp`, and **Update All** skips it.

## Installing

Download, install, then restart the services that `PACKAGE_SERVICES` lists for every package apt touched, if they are running. **When you add a package that a running service loads, add it there.** Dictionary order is restart order. A package that isn't listed takes effect at the next boot. An update to recovery itself restarts recovery last.

`prepare()` runs before anything changes the installed packages. It waits up to two minutes for another package tool; the screen says so, and offers Cancel. Then it finishes an install that lost power: apt refuses to run until `dpkg --configure -a` has, and `--fix-broken` fetches a dependency that never arrived. apt accepts that option only when no package is named.

`_apt_install()` holds the options every install shares. dpkg's question about an edited config file would fail the install, since nobody can answer it, so the player's version stays. `--no-remove` makes apt fail rather than remove a package, and the screen names it. **So a new package can't replace an old one through `Conflicts:`**; pedals would refuse the update.

`APT::Status-Fd` makes apt report its progress in lines that `AptProgress` turns into steps for the screen. Only that wait and the download can be cancelled. Cancelling sends SIGTERM, which sudo passes on; SIGKILL would stop sudo and leave apt running. When something fails, `explain()` turns apt's output into one sentence, and **Details** shows the rest.

If the download fails, `install_packages()` runs a full `apt-get update` and tries once more. The refresh above never fetches the Debian indexes, and recovery before 0.1.0-38 deleted them, so without this a package with a new Debian dependency can never install.

**If the install fails, the old versions come back.** `versions_before()` asks apt which packages the install will touch and notes their versions. `restore()` then reinstalls exactly those from the `.deb`s already on the pedal, in `/opt/pistomp/factory-debs` or apt's cache, so it works offline. It removes a new package that never finished installing, because that would fail every later apt run. A package that was already half-installed before the update is not new, and is never removed. A version with no saved copy can't be restored, and the screen says so. That mostly means a package someone installed by hand from a file.

Restoring uses `dpkg -i`, not apt. apt refuses to work while dependencies are unmet, which is how a failed install leaves them. `dpkg-repack` is not an option: it needs up to 260 MB for `pi-stomp`, and the image has no Debian index to install it from.

There is no health check after an update: one that installs cleanly and then crashes is not undone.

`install_version()` serves rollbacks. It tries `/opt/pistomp/factory-debs`, then apt's cache, then the repo, which no longer has most old versions.

## Channels

A pedal's channel is the set of files in `/etc/apt/sources.list.d/`. Each suite includes the ones above it:

| Channel | Files | Suite |
| --- | --- | --- |
| Stable | `pistomp.list` | `trixie` |
| Testing | + `pistomp-testing.list` | `trixie-testing` |
| Unstable | + `pistomp-unstable.list` | `trixie-unstable` |

The extra files copy the address and options from `pistomp.list`, so a pedal pointed at a fork stays on it.

apt never downgrades by itself. Switching therefore runs a full `apt-get update`, then `plan_revert()` picks each installed package that is newer than everything the channel offers, and `install_exact()` installs the channel's versions in one transaction. A package the channel doesn't have at all is left installed.

Files copied over a package keep its version, so `plan_revert()` also takes the packages that fail verification and reinstalls them. Moving to a less stable channel skips that check and leaves edits alone.

## Modified packages

`verify_packages()` runs `dpkg --verify` on each package. **It exits 0 even when files differ**, so we read its output. `_EXPECTED_DRIFT` lists the paths that differ on every healthy pedal; extend it when a `postinst` or the image build starts changing packaged files. Conffiles are skipped, because a reinstall keeps the user's version.

The check hashes every packaged file, which is too slow for startup on a Pi 3. It runs when the player opens **Reset Packages**, and on a channel switch. `reinstall_package()` puts back the installed version, or the channel's own if that one is gone. A git-expanded `pi-stomp` is never reinstalled for being modified, but a channel switch still downgrades it.

Files that no package owns stay on disk after a reinstall.

## Versions

`version_label()` decides how a version looks on every screen: its text, and its channel's colour. A snapshot of `main` shows when it was built, such as "Yesterday 15:50". lcd-splash uses the same colours, darker, for the channel the pedal follows; here they mark each version, since a pedal on Unstable runs mostly stable packages.

`packages/debversion.py` compares versions as dpkg does, in Python, so that the tests run off a pedal.
