# Hardware

`hardware/` follows pi-stomp's drivers: same pins, same bytes to the panel, same encoder decoding. When something misbehaves, compare with pi-stomp first.

We differ on purpose in one way: we call `lgpio` and `spidev` directly, as `lcd-splash` does, where pi-stomp goes through Blinka, `adafruit_rgb_display` and gpiozero. Those are slow to import, and the player is waiting.

| | v2 (Core, Pi 3/4) | v3 (Tre, Pi 5) |
| --- | --- | --- |
| Nav encoder | GPIO 17 and 4 | same |
| Nav switch | GPIO 1 | ADC channel 4 |
| Tweak | knobs, on the ADC channels in `default_config.yml` | encoder, GPIO 12 and 25 |
| LCD orientation (MADCTL) | `0x28` | `0xE8` |

`is_v2()` reads `hardware.version` from `default_config.yml`, and assumes v3 if it can't. The MCP3008 ADC is on SPI bus 0, CE1. The LCD is on CE0, so a wrong chip select talks to the display.

## The LCD

An ILI9341 driven in landscape, at 80 MHz, with D/C on GPIO 6 and reset on GPIO 5. Full and partial updates take the same path: rasterise the cells, then `_block()` writes them in chunks of the kernel's spidev buffer size.

- **Don't reset a panel that is already running.** `/run/lcd.init` means `lcd-splash` has initialised it. We adopt it, so the player sees no white flash.
- **GPIO 5 has no pull-up on v2.** It would float low through a reboot and hold the panel white, so our `postinst` adds `gpio=5=pu` to `config.txt`.
- **`flip` means the opposite of pi-stomp's `LcdIli9341.flip`.** Here `True` mirrors both axes.
- **`cleanup()` frees CS and D/C but not reset.** `lcd-splash` can't draw while we hold the first two. Reset, if we claimed it, would float low on v2.

`ps-record-lcd`, from pi-stomp, can record our screen too: `lcd_capture.py` sends it the frames. It runs on its own thread, and the main loop only hands it a copy of the grid, so no fault in it reaches the menu. It sends what we drew, not what the panel shows, so it can't reveal a fault in the panel.

## Claiming pins

pi-Stomp may still hold its GPIO lines when we start, so every claim retries for ten seconds. Without the panel we exit. Without an input pin we log it and carry on, which looks like a menu that ignores the knob.
