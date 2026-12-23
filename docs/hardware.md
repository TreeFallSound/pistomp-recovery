# Hardware

`hardware/` follows pi-stomp's drivers, and uses the same GPIO and SPI libraries. When something misbehaves, compare with pi-stomp first.

| | v2 (Core, Pi 3/4) | v3 (Tre, Pi 5) |
| --- | --- | --- |
| Nav encoder | GPIO 17 and 4 | same |
| Nav switch | GPIO 1 | ADC channel 4 |
| Tweak | knobs, on the ADC channels in `default_config.yml` | encoder, GPIO 12 and 25 |
| LCD orientation (MADCTL) | `0x28` | `0xE8` |

`is_v2()` reads `hardware.version` from `default_config.yml`, and assumes v3 if it can't. The MCP3008 ADC is on SPI bus 0, CE1. The LCD is on CE0, so a wrong chip select talks to the display.

## The LCD

An ILI9341 driven in landscape, at 80 MHz, with D/C on GPIO 6 and reset on GPIO 5. Full and partial updates take the same path: rasterise the cells, then `_block_fast()` writes them under a single lock, in chunks of the kernel's spidev buffer size.

- **Don't reset a panel that is already running.** `/run/lcd.init` means `lcd-splash` has initialised it. We adopt it, so the player sees no white flash.
- **GPIO 5 has no pull-up on v2.** It would float low through a reboot and hold the panel white, so our `postinst` adds `gpio=5=pu` to `config.txt`.
- **`flip` means the opposite of pi-stomp's `LcdIli9341.flip`.** Here `True` mirrors both axes.
- **Release lines with `_free_line()`.** Blinka's `deinit()` keeps the GPIO line claimed until the process exits, and `lcd-splash` then can't draw.

## Claiming pins

pi-Stomp may still hold its GPIO lines when we start. The encoder and the v2 switch retry for about ten seconds. If they never get the pin they log it and carry on, which looks like a menu that ignores the knob.
