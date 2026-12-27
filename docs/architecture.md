# Architecture

`RecoveryAppCore` (`app.py`) owns the menu flow, a stack of screens and the main loop. It reaches the device only through `AppBackends` (`backends.py`), a container of four protocols:

| Protocol | On the device (`backends_real.py`) | In tests |
| --- | --- | --- |
| `DisplayBackend` | SPI LCD | `FakeDisplayBackend`, records each frame as text |
| `InputBackend` | Encoder, switch and tweak knobs | `FakeInputBackend`, injected events |
| `DataBackend` | Facets, package manager, apt sources, audio card | the real one, on a fixture root |
| `ServiceBackend` | systemd | the real one, with a fake `systemctl` on `PATH` |

`DevicePaths` (`device.py`) holds every device path under one root: `/` on a pedal, a temporary directory in tests.

## Where things live

| Module | Holds |
| --- | --- |
| `__main__.py` | Entry point: diagnose, build backends, run |
| `service.py`, `packages/health.py` | Crash diagnosis; starting, stopping and restarting services |
| `facet.py`, `file_facet.py`, `config.py`, `boot.py`, `pedalboards.py`, `plugins.py` | State that can be rolled back: `state.md` |
| `stamp.py` | The `pistomp-stamp` command |
| `packages/` | apt and pacman, channels, versions: `packages.md` |
| `audio_card.py` | Reading and rewriting the card overlay in `config.txt` |
| `privileged.py` | Writes to files `pistomp` may not own; uses `sudo -n` only when it has to |
| `items.py` | `Item`/`Action` (what facets return), `Row`/`Target` (what menus show) |
| `ui/` | Grid, rasteriser, screens: `ui.md` |
| `hardware/` | LCD, encoder, switch, tweak knobs: `hardware.md` |

## How recovery starts

`jack`, `mod-host`, `mod-ui` and `mod-ala-pi-stomp` each have `OnFailure=pistomp-recovery.service`. pi-Stomp's System Menu starts the same unit. The limits on restarts (`StartLimitBurst`, `StartLimitIntervalSec`) are in those units, in their own repos, and `pistomp-audio` raises some of them with a drop-in.

Our unit has `Conflicts=mod-ala-pi-stomp.service mod-ui.service`, so starting recovery stops pi-Stomp, and starting pi-Stomp stops recovery. Only one of them drives the LCD.

The player is waiting, so the first frame comes before anything that can follow it:

1. `lcd-splash` paints "Starting recovery" before Python runs. Its package adds that to our unit.
2. `main()` starts `diagnose_crash()` on a thread and imports the rest meanwhile. A slow import on this path is a slow start.
3. `init()` claims the panel and draws the crash screen or the menu, then starts the knobs.
4. `DataBackend.prepare()` registers the facets on a worker thread, which runs git. Anything that needs a facet sooner waits for it, and so does our exit: a commit killed halfway leaves an `index.lock` behind.

`diagnose_crash()` decides between the crash screen and the main menu. **It must run first in `main()`**, before anything stops or starts a service and changes the evidence. Three signals, because no single one is reliable:

- `ActiveState` is the state now. `Restart=` has often already moved a crashed unit back to `activating`.
- `Result` is how the last run ended. It survives a stop, and is reset by a successful start.
- The journal's `Triggering OnFailure=` lines from the last 60 seconds name the unit that failed *first*. A dependent that systemd stopped while it was starting also has a failed `Result`, and would otherwise be blamed.

`--force-crash` and `--force-menu` override the choice.

## Handing the LCD back

`_resume_main_app()` has an order that matters:

1. Release the panel's GPIO lines, so `lcd-splash` can claim them while the stack starts.
2. Clear failed states and queue the services with `--no-block`. They conflict with us, so waiting for them would deadlock. The conflicting ones go last, because queueing one stops us.
3. Leave the main loop. Our exit lets the queued services start.

## Loop and threads

`run()` polls input, passes events to the top screen, draws the dirty region and sleeps 30 ms. Screens return the boxes they changed; the core merges them and pushes once per pass. `_mark_dirty(None)` redraws everything.

Package installs and checks, apt refreshes, channel switches and restarts run on daemon threads. They call `set_progress()`, `append_tail()` or `set_rows()` on a menu and then `_mark_dirty(None)`. They never draw. Rollbacks run on the main loop, so the screen freezes until one finishes.
