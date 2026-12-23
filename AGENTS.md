# pistomp-recovery

The updater and safety net of a guitar pedal: Python on a Raspberry Pi that takes over the 320x240 LCD when pi-Stomp crash-loops, or when the player picks Recovery from the System Menu. It restarts services, installs updates, switches update channel and audio card, and puts the pedal back to a checkpoint or to factory state.

It runs when other things are broken, so it depends on as little as possible: systemd, apt, git and a few bundled fonts. The UI core knows only four backend protocols; everything that touches the device sits behind them.

| Neighbour | Role | Source |
| --- | --- | --- |
| pi-stomp | The main app; owns the LCD when we don't, and calls `pistomp-stamp` | `TreeFallSound/pi-stomp` |
| mod-ui, mod-host, jack2 | The audio stack we restart, diagnose and update | `TreeFallSound/*` |
| pistomp-audio | `seed.sh` and `pistomp-audio-select`, which we call to change the audio device | `pi-gen-pistomp/debpkgs` |
| lcd-splash | Owns the LCD at boot; hands us an initialised panel | `pi-gen-pistomp/debpkgs` |
| pi-gen-pistomp | Builds the OS image and its factory state; builds and publishes our `.deb` | `TreeFallSound/pi-gen-pistomp` |

When a change could live here or in `pi-stomp`, make it here. If the cause is in a neighbour, say so instead of working around it.

## Commands

```bash
uv sync --group dev              # ALWAYS run after touching uv.lock
uv run pytest                    # all tests; about two minutes
uv run pytest --snapshot-update  # accept changed screen snapshots
uv run pyright                   # must be clean; strict, covers src and tests
uv run ruff check .              # must be clean
./deploy.sh                      # push this working tree to pistomp.local and restart recovery
```

`deploy.sh` stops pi-Stomp and puts recovery on the LCD. It skips dependencies and `debian/`; `docs/deploying.md` says how to ship those. There is no emulator: tests run the real backends against a captured device.

## Read before you touch

| Touching | Read |
| --- | --- |
| Anything unfamiliar; startup, crash detection, handing over the LCD, threads | `docs/architecture.md` |
| Checkpoints, factory reset, facets, `pistomp-stamp` | `docs/state.md` |
| Updates, channels, `packages/`, service restarts | `docs/packages.md` |
| Screens, menus, drawing, colours, glyphs, snapshots | `docs/ui.md` |
| `hardware/`, SPI, GPIO, v2 and v3 differences | `docs/hardware.md` |
| A device: deploying, logs, forcing the crash screen | `docs/deploying.md` |
| `debian/`, dependencies, versions | `docs/releasing.md` |

Verify docs by reading code. Paths into `pi-stomp` and `pi-gen-pistomp` are separate repos.

## Rules

- **Never make the pedal worse.** We are the last resort. When you can't tell what state the device is in, change nothing and say so: `audio_card.active_card()` returns `None` rather than guess the card.
- **Degrade, don't crash.** A backend that fails logs and returns empty. Hardware imports stay inside `try/except ImportError`.
- **Keep the core behind `AppBackends`.** `app.py` and `ui/` never call systemd, apt or GPIO.
- **Take paths from `DevicePaths`, never a literal.** Tests depend on it to run against a fixture root.
- **Write root-owned files through `privileged.py`.** We run as `pistomp`.
- **One owner of the LCD.** Release the panel before you start any service that draws on it.
- **Slow work goes on a worker thread.** Report progress through the menu and mark the screen dirty; the main loop draws.
- **Hardware code follows pi-stomp.** Its drivers are the proven reference. Say so where we differ on purpose.
- **pyright zero, strict.** No new errors, and no broad `# pyright: ignore`.
- **Keep the lists in step.** `AUDIO_CARD_OVERLAYS` is repeated in pi-gen-pistomp and pi-stomp; the comment beside it names the files.

Out of scope: WiFi, editing pedalboards, installing plugins, audio processing, the web UI.

## Agent behaviour

- **Stay consistent with the existing architecture.** Extend what's there before adding something new.
- **When the design space is ambiguous, ask; don't guess.**
- **Start from the player's experience**: someone whose pedal just stopped working, with one knob and a small screen.

**Comments and docstrings must be earned, terse, and evergreen.** Write one only to state a constraint the code cannot show: a hardware quirk, an ordering requirement, a why-not-the-obvious-thing. Never narrate the next line or justify a change to the reviewer.

Same for prose. In Markdown, never wrap lines by hand: one paragraph or bullet per line.

## Pull requests

Under 250 words. Focus on motivation; don't restate the code.

- `## Why`: the problem as the player or developer meets it, and why this approach.
- `## Reviewers`: what to try on a pedal, what was and wasn't tested, and any risk the diff doesn't show.
- UI changes show up as text snapshots in the diff. Add a photo only when colour or glyphs matter.

## Releasing

Only release when asked; read `docs/releasing.md` first. A new `debian/changelog` version is a release: it reaches pedals when `pi-gen-pistomp` moves its pin past it, which a daily PR there does. Never bump it as part of another change.
