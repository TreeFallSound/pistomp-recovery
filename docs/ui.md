# UI

The LCD is a grid of 40x15 cells, each an 8x16 character with a foreground and a background colour. All coordinates are cells. Pixels exist only in `ui/raster.py`, which turns cells into RGB565 for the panel.

The look is a DOS text screen: one font, one size, emphasis by reverse video or colour.

## Drawing

Draw through a `Canvas` (`ui/grid.py`), which clips. It has five primitives: `fill`, `text`, `frame`, `shadow` and `scrollbar`. Colours are names from `ui/colors.py`; add one to both `ColorName` and `COLORS`.

A character with no glyph is drawn as `?`. Glyphs come from `cp437-8x16.bin` and `extras-8x16.bin` in `ui/fonts/`; `extras-8x16.txt` lists the second. Only the PNG snapshot catches a missing glyph: the text a test asserts is the character, not its pixels.

`draw(clip)` must repaint the whole region it is given. `handle_event()` returns the boxes that changed, and an empty list means nothing did.

## Menus

Nearly everything is a `MenuScreen` with a list of `Row`s, each holding zero or more `Target`s. Build rows and push a menu before you consider a new screen class. `CrashScreen` extends it, and `LogViewScreen` is the full-screen log.

- **Selection is reverse video**, so labels never contain brackets.
- **Anything destructive or that reboots sets `Target.confirm`.** The menu shows the No/Yes box. `Target.info` shows a box with only OK.
- **More than one action on an item** opens a child menu.
- **Capture state in the closure**, with a default argument inside a loop: `lambda n=name: ...`.
- **Every menu has a header icon**: back, or exit on the main menu. That is how a player leaves. A long press is not a way back, except in the log view.
- **After an action, refresh in place** with a `reload_callback`. A list that is now empty closes itself.

A menu is in one of four states: `LIST`, `CONFIRM`, `PROGRESS` (a bar while something runs, with Cancel when it can be stopped) or `TAIL` (live command output that can be cancelled). `set_progress()` and `set_tail()` enter the last two. `show_result()` ends a `PROGRESS` with a popup, and dismissing it reloads the menu. When Cancel goes away nothing takes its focus, so a late click does nothing. For short work that needs no bar, `open_busy()` shows a box with no button; end it with `close_dialog()`, or with `open_notice()` for a result with OK.

Tweak knobs scroll long text sideways. Text that wraps, such as release notes, is one stop per paragraph: the first `Row` is `selectable` and the rest are `continues`.

## Tests

`tests/conftest.py` copies `tests/fixtures/device/`, a pedal on Stable with OS 3.3.3's packages and real updates waiting, to a temporary root and puts fake `apt`, `dpkg`, `systemctl` and others on `PATH`. The `harness` fixture runs the real app on it: `harness.select("Updates")` moves to a row and clicks, and `harness.drain()` waits for worker threads. When a command is new or its output changes, edit the script in `opt/pistomp/fixture-bin/`; don't mock the Python. `device.hold("download")` pauses a fake command, so that a test can snapshot the screen a player sees meanwhile, and `device.fail("install", "E: ...")` makes it fail. `device.replay_journal("crash-loop")` serves a journal captured from a pedal, in `tests/fixtures/journals/`; the fake `journalctl` filters it as the real one does. `device.follow_unstable()` moves the pedal to Unstable.

**Every screen test does both:** it asserts the words with `harness.text()`, and calls `snapshot()`, which compares the panel's pixels with a PNG in `tests/snapshots/`. The assertion says what the screen must tell the player; the PNG lets a reviewer see it. `harness.text()` returns only the dialog's words while one is open.

`snapshot()` auto-numbers, `snapshot("label")` names, and reusing a name asserts that the screen returned to that state, as in pi-stomp. The fake panel keeps its pixels between pushes, so a region the app forgot to mark dirty shows up stale. A missing snapshot is written and the test passes, so check that new files are committed.

Don't snapshot a screen that is known to be wrong. The PNG would make the bug the expected result.

On a mismatch, **fix real failures first.** When only snapshot differences remain, run `--snapshot-update` and look at the changed PNGs.
