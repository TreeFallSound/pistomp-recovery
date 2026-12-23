# pistomp-recovery

The update and recovery service for [pi-Stomp](https://github.com/TreeFallSound/pi-stomp). It takes over the pedal's LCD when pi-Stomp keeps crashing, or when you pick **Recovery** from the System Menu.

> Status: alpha. This application is 100% vibe coded, so expect bugs and poor code quality 🤖

## What it does

- **Crash screen**: shows which service failed first and its log, and lets you resume or open the recovery menu.
- **Restart Jack / Restart MOD**: restarts the audio stack without a reboot.
- **Updates**: installs new versions of the pi-Stomp packages, one at a time or all together.
- **Channel**: follows stable, testing or unstable packages. Moving down a channel, or choosing the current one again, reinstalls the older versions and any package whose files were changed.
- **Audio**: selects the fitted audio card, or goes back from an external interface to the internal one.
- **Reset Packages**: looks for packages whose files were changed, for example by a `deploy.sh`, and reinstalls the one you pick.
- **Reset to Checkpoint**: puts back pedalboards, plugins, config files or packages as they were when last marked good. Plugins you added since then are removed.
- **Factory Reset**: puts them back as they were when the card was flashed.

Turn the encoder to move and click to select. The icon at the top right goes back, or exits to pi-Stomp.

## `pistomp-stamp`

A checkpoint is made with `pistomp-stamp`. pi-Stomp calls it when a pedalboard loads. You can also run it yourself over SSH:

```bash
pistomp-stamp status                          # what has changed since the last checkpoint
pistomp-stamp stamp                           # checkpoint everything
pistomp-stamp stamp --facet config            # only this: pedalboards, plugins, packages, config or boot
```

## Development

Needs [uv](https://docs.astral.sh/uv/). No Pi hardware is required for the tests.

```bash
uv sync --group dev
uv run pytest
uv run pyright
uv run ruff check .
./deploy.sh            # try it on a pedal at pistomp.local
```

`AGENTS.md` is the front page for contributors, human or not. It lists the rules and says which page in `docs/` covers each area.

The `.deb` packaging is in `debian/`. [pi-gen-pistomp](https://github.com/TreeFallSound/pi-gen-pistomp) builds it, publishes it to pedals and puts it in the OS image.
