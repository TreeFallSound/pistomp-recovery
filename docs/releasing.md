# Packaging and releasing

This repo owns its Debian packaging. `pi-gen-pistomp` pins it as the submodule `debpkgs/pistomp-recovery`, builds the `.deb` and publishes it. `debian/changelog` is the only version that counts; the one in `pyproject.toml` is not used for releases.

## How the package is built

`debian/rules` makes a venv with `--system-site-packages`, so that it can use the GPIO libraries the OS installs, and runs `uv sync --locked`. The build fails if `uv.lock` doesn't match `pyproject.toml`: run `uv lock` and commit both.

- Hardware dependencies go in the `hardware` extra with a `sys_platform == 'linux'` marker.
- When we start using a file or command from another package, depend on the version that added it.
- `debian/pistomp-recovery.pistomp-recovery.service` is the unit. The build doesn't enable or restart it.
- Recovery upgrades itself with this package, so an upgrade must never ask a question.

## Testing a package before release

In a `pi-gen-pistomp` checkout, with your commit pushed here:

```bash
./scripts/update-submodules.sh debpkgs/pistomp-recovery <branch or SHA>
./build-package-docker.sh pistomp-recovery        # → overrides/
scp overrides/pistomp-recovery_*_arm64.deb pistomp@pistomp.local:/tmp/
ssh pistomp@pistomp.local "sudo apt-get install -y /tmp/pistomp-recovery_*_arm64.deb && sudo systemctl daemon-reload && sudo systemctl restart pistomp-recovery"
```

Afterwards empty `overrides/` and restore the pin, or both end up in the next image.

## Releasing

1. Add an entry to the top of `debian/changelog`, in a PR of its own. `0.1.0-42` goes to every pedal, and `0.1.0-42~pre1` only to testers. Write the bullets for the player. `scripts/bump-version.sh` in `pi-gen-pistomp` writes the entry for you, in its submodule checkout.
2. Merge it to `main` here.
3. In `pi-gen-pistomp`, open a PR that moves the pin: `./scripts/update-submodules.sh debpkgs/pistomp-recovery <SHA of that merge>`. Merging it publishes to pedals.

`pi-gen-pistomp` follows our `main`. **Its daily `chore/update-submodules` PR also moves the pin**, and releases if the changelog has a new version. Merging here without a bump releases nothing: it becomes a snapshot on `trixie-unstable`.
