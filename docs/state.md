# Checkpoints and factory state

A **facet** is one kind of state that can be rolled back. Each implements the `Facet` protocol in `facet.py` and offers up to two targets: `stamp`, the last checkpoint, and `factory`. Packages have only `factory`.

| Facet | Menu entry | Tracks | Checkpoint | Factory |
| --- | --- | --- | --- | --- |
| `pedalboards` | Pedalboards | `~/data/.pedalboards` | last commit that touched the board | `pistomp.factory-ref` |
| `plugins` | Plugins | PatchStorage bundles in `~/data/.lv2` | `plugins.stamp`, a list of names | `lv2plugins.tar.gz`, downloaded |
| `config` | Config | `default_config.yml`, `settings.yml` | `config.git`, `HEAD` | `config.git`, `factory` branch |
| `boot` | Config | `config.txt`, `cmdline.txt`, `pistomp.conf`, `/etc/default/jack`, `asound.state` | `system.git`, `HEAD` | `system.git`, `factory` branch |
| `packages` | System | Every package in our apt repo | none | `/etc/pistomp/factory-packages.list` |

The repos and stamp files are in `/home/pistomp/.pistomp-recovery/`. Names to watch: the `boot` facet keeps its history in `system.git`, but appears under **Config**; **System** means packages. `DOMAIN_FACETS` in `constants.py` maps menu entries to facets.

## Two git models

**`FileFacet` (`config`, `boot`) copies.** A stamp copies the live files into the repo and commits; a rollback checks a file out and copies it back. Its `factory` branch is the first snapshot recovery took on that pedal, not something the image ships. A file missing from the target is deleted from the pedal.

**`PedalboardFacet` works in place.** The repo is the live directory. The image clones the factory boards and sets `git config pistomp.factory-ref` to the remote branch. A repo made on the pedal has no such setting and falls back to the `factory` branch. Stamping is skipped when the repo is not on the `device` branch, because someone is working in it.

## Rules specific to a facet

- **`boot` factory reset keeps the fitted audio card.** A factory image doesn't know the hardware, so the current overlay is applied to the factory `config.txt`, and the mixer state comes from `pistomp-audio`'s `seed.sh`. If the card can't be identified, both files are left alone. A checkpoint is restored exactly.
- **`boot` migrates old repos.** Releases up to 0.1.0-32 tracked stubs in `/boot`. `migrate_factory_baseline()` replaces those, and also adopts the live copy of any file added to the list later.
- **`plugins` only ever deletes bundles that carry `patchstorage.json`**, the marker mod-ui writes, and never one named in `/etc/pistomp/factory-lv2-bundles.list`. We can't bring a deleted bundle back, so a missing one is shown but can't be selected.
- **`plugins` factory reset adds, it doesn't replace.** It extracts the tarball over `~/data/.lv2`, skipping bundles that a `.deb` delivers (`factory-lv2-system-bundles.list`). mod-host scans the home directory first, so an old copy there would hide the packaged one.

## Who makes checkpoints

pi-Stomp runs `pistomp-stamp stamp <bundle>` when a pedalboard loads, which checkpoints that board and nothing else. Up to 0.1.0-40 the same command also stamped every other facet. Nothing else stamps by itself: `config`, `boot` and `plugins` move only when someone runs `pistomp-stamp`. TreeFallSound/pi-stomp#284 would make pi-Stomp stamp `boot` and `config`.

**Packages have no checkpoint, on purpose.** Loading a pedalboard shows that pi-Stomp and the audio stack work, but says nothing about Bluetooth, WiFi or USB. A checkpoint that covers every package would need each one to define its own check. Going back is a factory reset, a move down a channel, or the restore after a failed install. `packages.stamp`, which the image still writes, is ignored.

## Adding a facet

1. Implement `Facet`, or give `FileFacet` a list of files. Take paths from `DevicePaths`.
2. Register it in `register_default_facets()`.
3. Add it to `FACET_NAMES` and `DOMAIN_FACETS` in `constants.py`, and, if it has a checkpoint, to `FACET_ORDER` in `stamp.py`. A new menu entry also goes in `RealDataBackend.domains()`.
4. Add its files to `tests/fixtures/device/`, and test a stamp and both rollbacks.

`RealDataBackend.domain_items()` matches actions by label, so use exactly `Rollback to stamp` and `Rollback to factory`.
