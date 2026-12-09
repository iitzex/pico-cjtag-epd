# cjtagctl

Use a Raspberry Pi Pico (RP2040) as an IEEE 1149.7 (cJTAG) 2-wire probe for TI CC2640R2F / CC2640R2L-class wireless MCUs (which default to 2-pin cJTAG at power-up).

- Fixed pins: **GP28 = TCKC**, **GP29 = TMSC** (bidirectional)
- Pico firmware handles only precise bit timing, cJTAG scan packet formatting, and executing host-provided batch/script op lists
- All TAP / TAP.7 / ICEPick decisions are implemented in the Python host (no firmware reflash needed when changing sequences)

> Status: **validated on real CC2640R2L hardware** for Cortex-M DAP access, AHB-AP memory access, CPU halt, and GPIO pulse. Both OScan1 and OScan2 can:
>
> - Read ICEPick-C / JRC IDCODE `0xBB99A02F`
> - Complete ICEPick-C routing and read CPU DAP IDCODE `0x4BA00477`
> - Read DP CTRL/STAT `0xF0000000` (power-up ACK)
> - Read AHB-AP IDR `0x24770011`
> - Read CPUID `0x412FC231` and ROM table via AHB-AP
> - Halt Cortex-M3, pulse DIO6 / DIO7 as GPIO outputs, then resume
>
> Firmware has no TAP / TAP.7 / ICEPick / DAP semantics; those remain in the Python host.

---

## Repository Layout

- `firmware/`: Pico (RP2040) firmware, the **cJTAG timing engine**.
  - Handles bit timing / scan packets / USB CDC command I/O only (no TAP/ICEPick decisions).
  - Main files: `main.c` (startup entry), `cli.c` (USB CDC command parsing + GP25 status LED), `cjtag.c` (cJTAG timing), `tap.c` (low-level TAP state machine).
  - GP25 is the on-board status LED (awake=on, sleep=off); the GP23 WS2812 activity LED was removed.
- `cjtagctl/`: Python host package (CLI + protocol/debug logic). **Main control side**.
  - `cli.py`: `python -m cjtagctl` CLI entry/args.
  - `link.py`: USB CDC packet/command transport (single, batch `B`, combo `Q`).
  - `tap.py` / `bringup.py` / `route.py`: TAP.7 bring-up, OScan format switching, ICEPick-C routing, AP scan scripts.
  - `core.py` / `mem.py`: Cortex-M/DAP/AHB-AP register and memory access (single word via `Q`, blocks via `B`; halt/resume/peek/poke/reset).
  - `sram.py` / `sram_bin.py`: SRAM test program and arbitrary `.bin` load+run.
  - `flash.py` / `flash_prog.S` / `image.py`: CC2640 flash ROM API stub, image parsing (bin/hex), flash programming flow.
  - `gdb_*.py`: GDB RSP server (attach/step/breakpoint/flash write etc.).
  - `__init__.py`: re-exports for compatibility (`import cjtagctl as cjtag`).
- `examples/`: CC2640 target-side C examples (loaded by `cjtagctl` into SRAM/Flash).
  - `examples/common/`: shared linker scripts / headers (`sram.ld`, `flash.ld`, `cc2640r2.h`, `epd29_ssd1675.h`).
  - `examples/led/`: LED examples (SRAM / Flash).
  - `examples/epaper/`: 2.9" e-paper examples (SSD1675 flow).
- `tests/`: offline unit tests (no hardware).
- `tests/hw/`: hardware integration tests (require Pico + CC2640 target).
- `docs/`: cJTAG/CC2640/flash/GDB architecture and protocol notes.
  - `architecture.md`: module layering, dependency rules, and where new code belongs.
  - `performance-roadmap.md`: measured baselines, before/after results, and remaining optimizations.
- `tests/hw/fixtures/gpram_dio_1hz/`: GPRAM DIO 1Hz fixture used by `tests/hw/test_gdb_source_hw.py`.
- `build/`: local build outputs (Pico firmware / example ELF+BIN), rebuildable.

## 1. Wiring

| Pico | Direction | Target | Notes |
|---|---|---|---|
| GP28 | output | TCKC | Optional 33–100 Ω series resistor |
| GP29 | bidirectional | TMSC | Recommended 100–330 Ω series resistor; 10k pull-up to target VDD on target side |
| GND | — | GND | Required |

- RP2040 is 3.3 V. CC2640R2F LaunchPad JTAG pins are 3.3 V and can be connected directly.
- If the target is 1.8 V, both TMSC/TCKC require bidirectional level shifting (do not connect directly).
- GP29 uses RP2040 internal pull-up (~50 kΩ) to avoid floating when released; a target-side keeper/pull-up is also good.
- Do not power the target from Pico 3V3 unless current/isolation are confirmed.

### CC2640R2F / CC2640R2L (cJTAG)

- Target uses 2-pin cJTAG: `TCKC`, `TMSC` (bidirectional), `GND`.
- Power the target separately (USB or battery). Pico connects only `TCKC/TMSC/GND` (no target power).
- If the target was previously switched to a non-default format by another debugger, power-cycle the target before connecting so it returns to default 2-pin cJTAG (JScan0).

### BLOZI / E290 E-ink (physical confirmation pending)

A verifiable **BLOZI EDO290** spec/pinout was not found. A similar public reference is **Heltec Vision Master E290 (HT-VME290)**, whose 2.9" B/W panel is marked `DEPG0290BNS800F6 V2.1` (SSD1680, 296x128). This is the Heltec board wiring, not necessarily the same as BLOZI FPC pin order.

If the physical panel is confirmed as `DEPG0290BNS800F6`, the HT-VME290 signal mapping may be a reference. GPIO numbers below are **Heltec ESP32-S3 board GPIOs**, not CC2640 DIO numbers:

| Panel signal | HT-VME290 GPIO | When connected to CC2640 |
|---|---:|---|
| MOSI / DIN | GPIO1 | SPI MOSI |
| SCK / CLK | GPIO2 | SPI CLK |
| CS | GPIO3 | GPIO output, active low |
| DC | GPIO4 | GPIO output |
| RES / RST | GPIO5 | GPIO output, active low |
| BUSY | GPIO6 | GPIO input; high means busy |
| MISO | not connected | not needed |

The same e-paper interface is commonly labeled `DIN/SCLK/CS/DC/RST/BUSY`, sometimes with `CS` named `ECS` and `DC` named `D/C`. `3.3V` and `GND` should be verified by multimeter before wiring.

For a specific FPC version with matching marks, this mapping was recorded:

| FPC pin | Signal | Notes |
|---:|---|---|
| 9 | BUSY | Low while busy (per record); connect to CC2640 GPIO input |
| 10 | RST | panel reset |
| 11 | DC | command/data select |
| 12 | CS | SPI chip select |
| 13 | SCLK | SPI clock |
| 14 | SDI / MOSI | SPI data; no MISO used |
| 15,16 | VDDIO, VCI | connected together in measured sample, 3.0–3.3 V |
| 17 | GND | ground |

These FPC numbers were counted on the component side (MCU up, screen connector down) as pins 1–24 from right to left (excluding mechanical tabs); mirrored photos reverse left/right. This is the panel FPC pinout, not the debug/programming pads on the price-tag board. Verify labels/orientation and confirm GND with a multimeter before wiring. Do not reuse this mapping for differently marked EDO290/Heltec panels.

---

## 2. Build and Flash

Requires Pico SDK 2.x and Arm GNU toolchain (this project was built with SDK 2.3.1).

```sh
export PICO_SDK_PATH=$HOME/Code/pico-sdk
cmake -S . -B build -G Ninja -DPICO_BOARD=pico
ninja -C build
```

Flash (hold BOOTSEL while plugging USB, or replug if target is already running):

```sh
picotool load -f -x build/cjtagctl.uf2
```

`-f` is required because the firmware enumerates as USB CDC; `-x` reboots after flashing.

For Pico 2 (RP2350), change `-DPICO_BOARD=pico` to `-DPICO_BOARD=pico2`.
Only RP2040 build has been validated so far.

---

## 3. `cjtagctl` (Python Host)

`cjtagctl` is the Python control side (runs on the computer and controls Pico firmware over USB CDC):
- Handles cJTAG/TAP.7 bring-up, OScan1/OScan2 switching, ICEPick-C routing
- Uses DAP/AHB-AP for memory access, CPU halt/resume/reset
- Provides SRAM `.bin` load+run, Flash image programming/verify, and GDB RSP server
- Pico firmware does low-level timing only; protocol/debug flow lives in this package

### Pico USB low-power (optional)

`tools/pico_sleep.py` controls Pico firmware cooperative low-power mode (`U` command, USB-suspend driven):

```sh
.venv/bin/python tools/pico_sleep.py --port /dev/tty.usbmodemXXXX status
.venv/bin/python tools/pico_sleep.py --port /dev/tty.usbmodemXXXX arm
.venv/bin/python tools/pico_sleep.py --port /dev/tty.usbmodemXXXX force
.venv/bin/python tools/pico_sleep.py --port /dev/tty.usbmodemXXXX off
```

Notes (verified in this project on macOS USB CDC):
- `status` replies `OK usb_suspended=<0|1> armed=<0|1> force=<0|1> gp25=<0|1>`; `gp25` is the on-board status LED (`1` = on/awake, `0` = off/sleeping).
- `arm` (`U sleep`) enters `__wfi()` only when the host actually USB-suspends the device. `force` (`U force`) enters it immediately (test mode; wake by reopening the serial port or replugging USB). `off` (`U off`) clears both modes.
- Requires Pico firmware that supports `U`; older firmware returns `ERR unknown command 'U'`.
- This is **USB-suspend driven** cooperative low power (`__wfi()` while USB is suspended), not RP2040 dormant.
- In our macOS test, after arming and closing the port `usb_suspended` stayed `0` and ioreg power state did not drop, so **no power saving was observed** without an actual USB suspend event.
- Reopening the serial port wakes/keeps it active; for guaranteed 0 mA unplug USB.

## 3.1 Host Setup

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

> Examples below use `python3`; in this project the tested environment is the project venv, so replace `python3` with `.venv/bin/python` if needed.

Find USB CDC device (macOS):

```sh
ls /dev/tty.usbmodem*
```

Read IDCODE (runs full 2-wire cJTAG bring-up first):

```sh
python3 -m cjtagctl --port /dev/tty.usbmodemXXXX
```

If the firmware is fresh but the target was previously left in a non-standard state by another debugger, power-cycle the target and retry. If needed, increase `--settle-us` (default 1000 us, i.e. 1000 clocks).

ICEPick bring-up (TAP.7 scan formats can auto-switch during negotiation):

```sh
python3 -m cjtagctl --port /dev/tty.usbmodemXXXX --icepick
```

OScan2:

```sh
python3 -m cjtagctl --port /dev/tty.usbmodemXXXX --format oscan2 --icepick
```

IR scan (example `IR=0x3F`, BYPASS, 1-bit DR, LSB-first):

```sh
python3 -m cjtagctl --port /dev/cu.usbmodemXXXX --ir 0x3f --ir-len 6 --dr-len 1
```

Two adjacent IR scans (check whether IR capture is `[1,0]`):

```sh
python3 -m cjtagctl --port /dev/cu.usbmodemXXXX --ir 0x3f --ir-len 6 --dr-len 1 --repeat 2
```

Read `CONNECT` register back (CP1, 9-bit path):

```sh
python3 -m cjtagctl --port /dev/cu.usbmodemXXXX --read-connect
```

Connect CPU DAP (`debug_enabled | powerup_cpu | powerup_system`, then switch to 4-bit IR router):

```sh
python3 -m cjtagctl --port /dev/cu.usbmodemXXXX --connect-cpu
```

Read CPU DAP DP IDCODE (default `DPACC, addr=0`):

```sh
python3 -m cjtagctl --port /dev/cu.usbmodemXXXX --dp-idcode
```

Read DP CTRL/STAT (checks CDBGPWRUPACK/CSYSPWRUPACK):

```sh
python3 -m cjtagctl --port /dev/cu.usbmodemXXXX --dp-ctrl
```

Read AHB-AP IDR (`AP 0`, `APACC 0xFC`):

```sh
python3 -m cjtagctl --port /dev/cu.usbmodemXXXX --ap-idr
```

Read a 32-bit word via AHB-AP (default CPUID `0xE000ED00`):

```sh
python3 -m cjtagctl --port /dev/cu.usbmodemXXXX --mem-read 0xE000ED00
```

Read CC26xx ROM table pointer (default `0x40014018`):

```sh
python3 -m cjtagctl --port /dev/cu.usbmodemXXXX --rom-table
```

Halt Cortex-M3 and print core registers:

```sh
python3 -m cjtagctl --port /dev/tty.usbmodemXXXX --halt
```

Blink DIO6 / DIO7 as GPIO outputs (halts CPU, restores and resumes afterward):

```sh
python3 -m cjtagctl --port /dev/tty.usbmodemXXXX --blink 20
```

Load a Thumb test program into SRAM, run it, and verify result (halting; restores CPU/SRAM/GPIO/interrupt state):

```sh
python3 -m cjtagctl --port /dev/tty.usbmodemXXXX --sram-test
```

### SRAM Run / Flash Programming

Load any raw `.bin` into target SRAM and run it (**does not restore target state**; useful for continuous demos; lost on power cycle):

```sh
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodem1101 \
  --sram-bin build/examples/led/led_breath2.bin
```

Program a flash image into target flash (**persists across power cycles**; image must contain a Cortex-M vector table; see `examples/led/led_breath2_flash.c`):

```sh
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodem1101 \
  --flash-write build/examples/led/led_breath2_flash.bin --flash-base 0 --reset
```

- `--sram-bin` defaults: load address `0x20000000`, entry `PC=base|1` (Thumb), `SP=0x20005000`; adjustable via `--sram-base` / `--sram-stack-top`
- `--flash-write` supports raw `.bin` (requires `--flash-base`) and `.hex`; erases touched sectors and verifies by readback; CCFG sector is rejected by default
- `--reset` issues `SYSRESETREQ` (useful to boot newly flashed program)
- Validated: `led_breath2_flash.bin` runs after programming and **also auto-runs after power-cycle**

CC2640 target-side C examples are in `examples/`:
- `examples/led/`: LED (SRAM / Flash)
  - `led_blink.c` / `led_breath2.c` (+ `_flash.c`): LED demo patterns
  - `led_off.c` / `led_off_flash.c`: turn DIO3/DIO4 off and hold (useful when a flashed demo keeps LEDs on)
- `examples/epaper/`: 2.9" e-paper (SSD1675 flow)
  - `epd29_white.c`: white screen
  - `epd29_image.c`: B/W pattern
  - `epd29_tricolor.c`: B/W/R tricolor
  - `epd29_shapes.c`: shape test (black circle + red triangle + white background)
  - `epd29_pick.c`: show logo image (3-color, SRAM)
    - Source image: `examples/epaper/assets/logo.png`
    - 3-color image: `examples/epaper/assets/logo_3color.png`
    - EPD-sized image (128x296): `examples/epaper/assets/logo_3color_epd_128x296.png`
    - Embedded bitplanes: `examples/epaper/pick_image.h` (generated from above, keeps original image orientation)

#### Panel reference photos

| Packaging | Module PCB | SSD1675 pinout |
|---|---|---|
| <img src="epd1.webp" alt="2.9 inch e-paper module packaging" width="240"> | <img src="epd2.webp" alt="2.9 inch e-paper module PCB with FPC label" width="240"> | <img src="epd3.webp" alt="SSD1675 pin description table" width="240"> |

The panel used for these examples is the common 2.9" 128x296 B/W/R module; the
photos show how it arrives, the board after unboxing, and the SSD1675 pin
definition used by `epd29_*.c`.

> E-paper measured notes (this panel): RED RAM (`0x26`) polarity is `1=red, 0=no-red`; when a pixel is red, force BW plane to white for that pixel. If mirrored horizontally, fix it in display code by X-axis mirroring (bit-reverse/left-right swap), do not pre-flip source images. `epd29_pick.c` uses program-side X mirroring and is confirmed correct on hardware.

### Hardware Tests (`tests/hw/`)

Hardware integration tests are under `tests/hw/` (require real hardware and affect target state):

```sh
.venv/bin/python tests/hw/test_flash_hw.py --port /dev/tty.usbmodem1101
.venv/bin/python tests/hw/test_flash_image_hw.py --port /dev/tty.usbmodem1101
.venv/bin/python tests/hw/test_speed_hw.py --port /dev/tty.usbmodem1101
.venv/bin/python tests/hw/test_example_led_hw.py --port /dev/tty.usbmodem1101
.venv/bin/python tests/hw/test_example_epd_hw.py --port /dev/tty.usbmodem1101
.venv/bin/python tests/hw/test_example_epd_hw.py --port /dev/tty.usbmodem1101 --example epd29_image
```

The two `test_example_*` tests are the example regressions: they build the
LED/e-paper examples, load them into SRAM, and verify GPIO activity through the
AHB-AP (LED: PWM + breathing + slow blink; e-paper: panel pins + final
heartbeat).  The e-paper `--example` flag selects any stem under
`examples/epaper/` (default `epd29_white`); `epd29_white` and `epd29_image`
both pass 8/8 on hardware (CC2640R2L, 1 MHz).  The panel image itself still
needs a visual check.  Absolute timing follows the example's CPU delay loops,
so the tests check relative pulse behaviour rather than exact seconds.

Offline tests (no hardware):

```sh
python3 -m unittest tests.test_offline tests.test_image tests.test_gdb_server
```
