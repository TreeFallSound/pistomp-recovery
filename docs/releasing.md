# Packaging and releasing

This repo owns its Debian packaging. `pi-gen-pistomp` follows `main`, builds the `.deb` and publishes it. **Merging a new version to `main` releases it to pedals.** `debian/changelog` is the only version that counts; the one in `pyproject.toml` is not used for releases.

## How the package is built

`debian/rules` makes a venv with `--system-site-packages`, so that it can use the GPIO libraries the OS installs, and runs `uv sync --locked`. The build fails if `uv.lock` doesn't match `pyproject.toml`: run `uv lock` and commit both.

- Hardware dependencies go in the `hardware` extra with a `sys_platform == 'linux'` marker.
- When we start using a file or command from another package, depend on the version that added it.
- `debian/pistomp-recovery.pistomp-recovery.service` is the unit. The build doesn't enable or restart it.
- Recovery upgrades itself with this package, so an upgrade must never ask a question.

## Testing a package before release

From `pi-gen-pistomp`, on your working tree, uncommitted changes included:

```bash
./build-package-docker.sh pistomp-recovery --source ../pistomp-recovery        # → overrides/
scp overrides/pistomp-recovery_*_arm64.deb pistomp@pistomp.local:/tmp/
ssh pistomp@pistomp.local "sudo apt-get install -y /tmp/pistomp-recovery_*_arm64.deb && sudo systemctl daemon-reload && sudo systemctl restart pistomp-recovery"
```

CI also builds every PR; the `.deb` is the `deb` artifact of its run. Afterwards empty `overrides/`, or the package ends up in the next image.

## Releasing

1. Add an entry to the top of `debian/changelog`, with `dch` or by hand. `0.1.0-42` goes to every pedal, and `0.1.0-42~pre1` only to testers. Write the bullets for the player.
2. Merge it to `main`. Once CI passes, its **Publish** job starts `pi-gen-pistomp`'s `packages` workflow, which builds the commit that added the version and publishes it.

Merging without a new version releases nothing: it becomes a snapshot on `trixie-unstable`.

**Publish** needs the `PI_GEN_PISTOMP_TOKEN` secret: a fine-grained token with only Actions write access to `pi-gen-pistomp`. Without it, or if the dispatch is lost, `pi-gen-pistomp`'s nightly run publishes instead. That run takes `main` as it is and does not look at CI here.

There is no un-merging a release: apt never downgrades. Fix it with a newer version.
