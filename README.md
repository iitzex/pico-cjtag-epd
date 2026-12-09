# pico-cjtag-epd

`pico-cjtag-epd` turns a Raspberry Pi Pico (RP2040) into a 2-wire IEEE 1149.7 (cJTAG) probe for Texas Instruments CC2640R2F / CC2640R2L wireless MCUs, and adds host-driven 2.9" B/W/R e-paper demos on the same target.

## Goal

The goal of this project is to provide a small, hackable debug probe for CC2640 targets that come up in 2-pin cJTAG mode by default. The Pico firmware is intentionally minimal: it only handles low-level bit timing and cJTAG scan packet I/O over USB CDC. All higher-level decisions (TAP / TAP.7 bring-up, OScan handling, ICEPick-C routing, DAP/CPU/memory operations) live in the Python host so debug sequences can be changed without reflashing the firmware.

## Current Status

Validated on real CC2640R2L hardware:

- OScan1/OScan2 bring-up and ICEPick-C / JRC IDCODE read (`0xBB99A02F`)
- ICEPick-C routing and Cortex-M DAP IDCODE read (`0x4BA00477`)
- DP/AHB-AP access (CPU halt/resume, memory/register access)
- SRAM load/run, flash programming flow, and a basic GDB RSP server
- 2.9" SSD1675 B/W/R e-paper examples (SRAM and flash)
- Host-driven "Spotify now playing" EPD demo (`examples/spotify_epd/`, local only)

## Wiring

| Pico | Target | Notes |
|---|---|---|
| GP28 | TCKC | optional 33–100 Ω series resistor |
| GP29 | TMSC | bidirectional; recommended 100–330 Ω series resistor and target-side pull-up |
| GND  | GND  | required |

RP2040 is 3.3 V. Do not connect directly to 1.8 V targets without level shifting. Do not power the target from Pico 3V3 unless current/isolation are confirmed.

## Repository Layout

- `firmware/` - Pico (RP2040) cJTAG timing engine (USB CDC + bit timing). GP25 is the on-board status LED (awake=on, sleep=off); the GP23 WS2812 activity LED was removed.
- `cjtagctl/` - Python host CLI and debug logic (TAP.7, ICEPick, DAP, flash, GDB).
- `examples/` - CC2640 target-side C examples: `led/`, `epaper/` (2.9" SSD1675), and a local-only `spotify_epd/` demo that renders macOS Spotify "now playing" (long titles are shrunk to fit the right column). The Spotify folder is git-ignored.
- `tests/` - offline and hardware tests.
- `docs/` - protocol notes and detailed project documentation.

## Detailed Documentation

The previous detailed READMEs were moved to:

- [docs/README.md](docs/README.md) (English, detailed)
- [docs/README_zh.md](docs/README_zh.md) (Chinese, detailed)

Additional notes:

- [docs/architecture.md](docs/architecture.md)
- [docs/cc2640-cjtag-reference.md](docs/cc2640-cjtag-reference.md)
- [docs/cc2640-flash-programming.md](docs/cc2640-flash-programming.md)
- [docs/jtag-primer.md](docs/jtag-primer.md)

## License

[MIT](LICENSE) © 2026 iitzex.

Scope notes:

- The MIT license covers the source code in this repository (`firmware/`, `cjtagctl/`, `examples/`, `tests/`, `tools/`) and the documentation under `docs/`.
- Vendor material referenced or summarized in `docs/` (TI / SimpleLink / CC2640 and the Pico SDK, plus OpenOCD, SEGGER and XDS110 documentation) stays under its own terms; this repository only summarises public register and timing information and does not redistribute vendor source.
- `docs/epd1.webp`, `docs/epd2.webp` and `docs/epd3.webp` are product photos of the 2.9" e-paper module, taken from the seller's listing and included as hardware reference. They are **not** covered by the MIT license.
- If you use this to debug hardware you own, you are responsible for the target's own firmware licensing and for any vendor terms that apply to it.
