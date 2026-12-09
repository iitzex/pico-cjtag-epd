# examples

子資料夾：
- `led/`：LED 範例（SRAM / Flash）
- `epaper/`：E-paper 範例

`examples/` 放的是 **CC2640 target 端**的 C 範例程式（不是 Pico 韌體）。
這些程式可編成 ARM Cortex-M3 Thumb 的 SRAM image，再用 `cjtagctl` 透過 cJTAG 載入執行。

## 前置

- Pico 已燒 `cjtagctl` 韌體並接上 target（`GP28=TCKC`、`GP29=TMSC`、`GND`）
- host 端 Python 依賴已安裝（`requirements.txt`）
- 需要 Arm GNU toolchain：`arm-none-eabi-gcc` / `arm-none-eabi-objcopy`

## led_blink.c

功能（依板子接線）：
- `DIO3`：紅燈呼吸（軟體 PWM）
- `DIO4`：藍燈 1 Hz 閃爍（500 ms on / 500 ms off）

建置：

```sh
mkdir -p build/examples
arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -ffreestanding -nostdlib \
  -Wl,-Ttext=0x20000000 -Wl,-e,start \
  -o build/examples/led/led_blink.elf examples/led/led_blink.c
arm-none-eabi-objcopy -O binary build/examples/led/led_blink.elf build/examples/led/led_blink.bin
```

載入執行（SRAM，**不還原 target 狀態**，跑起來後持續執行）：

```sh
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodemXXXX \
  --sram-bin build/examples/led/led_blink.bin
```

## led_breath2.c

功能：
- `DIO3`：紅燈呼吸
- `DIO4`：藍燈呼吸（頻率與紅燈不同）

建置（SRAM 執行版）：

```sh
mkdir -p build/examples
arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -ffreestanding -nostdlib \
  -Wl,-Ttext=0x20000000 -Wl,-e,start \
  -o build/examples/led/led_breath2.elf examples/led/led_breath2.c
arm-none-eabi-objcopy -O binary build/examples/led/led_breath2.elf build/examples/led/led_breath2.bin
```

載入執行（SRAM，**不還原**，掉電消失）：

```sh
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodemXXXX \
  --sram-bin build/examples/led/led_breath2.bin
```

## led_off.c

功能：
- `DIO3`：紅燈熄滅
- `DIO4`：藍燈熄滅

建置（SRAM 執行版）：

```sh
mkdir -p build/examples
arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -ffreestanding -nostdlib \
  -Wl,-Ttext=0x20000000 -Wl,-e,start \
  -o build/examples/led/led_off.elf examples/led/led_off.c
arm-none-eabi-objcopy -O binary build/examples/led/led_off.elf build/examples/led/led_off.bin
```

載入執行（SRAM，**不還原**，掉電消失）：

```sh
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodemXXXX \
  --sram-bin build/examples/led/led_off.bin
```

## led_breath2_flash.c（燒到 Flash）

同樣的 led2 行為，但帶最小 Cortex-M vector table，連結到 `0x00000000`，可直接燒進 flash，重插電源後仍會執行。

建置：

```sh
arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -ffreestanding -nostdlib \
  -ffunction-sections -fdata-sections -Wl,--gc-sections \
  -T examples/common/flash.ld \
  -o build/examples/led/led_breath2_flash.elf examples/led/led_breath2_flash.c
arm-none-eabi-objcopy -O binary build/examples/led/led_breath2_flash.elf build/examples/led/led_breath2_flash.bin
```

燒寫到 flash（會擦除映像涵蓋的 sector；預設不允許碰 CCFG）：

```sh
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodemXXXX \
  --flash-write build/examples/led/led_breath2_flash.bin --flash-base 0 --reset
```

## led_off_flash.c（燒到 Flash）

把 DIO3/DIO4 關燈並保持關閉。帶最小 Cortex-M vector table，連結到 `0x00000000`，可燒進 flash，重插電源後仍會執行。

建置：

```sh
arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -ffreestanding -nostdlib \
  -ffunction-sections -fdata-sections -Wl,--gc-sections \
  -T examples/common/flash.ld \
  -o build/examples/led/led_off_flash.elf examples/led/led_off_flash.c
arm-none-eabi-objcopy -O binary build/examples/led/led_off_flash.elf build/examples/led/led_off_flash.bin
```

燒寫到 flash：

```sh
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodemXXXX \
  --flash-write build/examples/led/led_off_flash.bin --flash-base 0 --reset
```

> 注意：`--sram-bin` 會讓 target CPU 從 SRAM 開始執行且**不自動停止/不還原**狀態；要停止請 power-cycle target。`--flash-write` 會把映像寫入 flash，完成後可用 `--reset` 讓 target 重新啟動。

## epaper/（2.9" 三色 E-paper，SSD1675 流程）

目標板接線（本次實測）：

| E-paper | CC2640 DIO |
|---|---|
| BUSY | DIO10 |
| RST  | DIO9 |
| DC   | DIO8 |
| CS   | DIO7 |
| SCLK | DIO6 |
| MOSI | DIO5 |

另外 `DIO3`/`DIO4` 作為執行狀態指示 LED（程式會閃燈）。

共用程式碼（重構後）：
- `examples/common/cc2640r2.h`：CC2640R2 暫存器/延遲/GPIO 基本 helper
- `examples/common/epd29_ssd1675.h`：2.9" 296x128 SSD1675 類面板共用 SPI/GPIO/初始化流程
- `examples/common/sram.ld` / `examples/common/flash.ld`：連結腳本

範例（皆為 SRAM 載入執行，使用 `examples/common/sram.ld` 確保入口在 `0x20000000`）：
- `examples/epaper/epd29_white.c`：全白刷新測試（先確認面板有反應）
- `examples/epaper/epd29_image.c`：內建黑白圖案測試
- `examples/epaper/epd29_tricolor.c`：黑/白/紅三色測試（B/W/R）
- `examples/epaper/epd29_shapes.c`：形狀定位測試（黑圓 + 紅三角 + 白底）
- `examples/epaper/epd29_pick.c`：顯示 logo 圖片（三色）。圖檔在 `examples/epaper/assets/`
  - 原圖：`assets/logo.png`
  - 三色轉換圖：`assets/logo_3color.png`
  - e-paper 預覽圖（128x296）：`assets/logo_3color_epd_128x296.png`
  - 顯示用點陣：`pick_image.h`（由 e-paper 預覽圖轉成 BW/RED bitplane，保持原圖方向）
  - 備註：若面板左右鏡像，在 `epd29_pick.c` 內做 X 軸鏡像（不要翻轉來源圖）

建置（以三色範例為例）：

```sh
mkdir -p build/examples/epaper
arm-none-eabi-gcc -mcpu=cortex-m3 -mthumb -Os -ffreestanding -nostdlib   -Wall -Wextra -T examples/common/sram.ld   -o build/examples/epaper/epd29_tricolor.elf examples/epaper/epd29_tricolor.c
arm-none-eabi-objcopy -O binary build/examples/epaper/epd29_tricolor.elf build/examples/epaper/epd29_tricolor.bin
```

載入執行：

```sh
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodemXXXX   --sram-bin build/examples/epaper/epd29_tricolor.bin
```

> 實測（本次面板）：2.9" 三色（黑白紅）SSD1675 相容面板可刷新（白屏 / 黑白圖案 / 黑圓+紅三角 / 三色圖案）。
> 注意：本次實測 RED RAM (`0x26`) 極性為 `1=紅,0=不紅`；若同一像素同時設紅與黑，需讓紅色優先（BW 平面該像素設白）才會正確顯示。面板型號不同時，仍可能需要調整初始化序列、BUSY 極性或 RAM 極性。

## 範例回歸測試（SRAM）

最簡單的 LED / e-paper 範例同時作為 SRAM 載入回歸測試。測試會自動建置、
載入並透過 GPIO 取樣驗證行為（不需要額外 LED 或相機；e-paper 白屏/圖案仍需目視）：

```sh
.venv/bin/python tests/hw/test_example_led_hw.py --port /dev/tty.usbmodemXXXX
.venv/bin/python tests/hw/test_example_epd_hw.py --port /dev/tty.usbmodemXXXX
```

e-paper 測試可用 `--example <stem>` 換成 `examples/epaper/` 下的其他範例
（預設 `epd29_white`）：

```sh
.venv/bin/python tests/hw/test_example_epd_hw.py --port /dev/tty.usbmodemXXXX \
  --example epd29_image
```

- 檢查項目：SRAM 映像讀回、DIO5–DIO10（MOSI/SCLK/CS/DC/RST 輸出、BUSY 輸入）
  設定、走到最後的 heartbeat 迴圈（DIO3+DIO4 同步 300 ms on / 700 ms off），
  最後 halt 並確認 PC/SP 在 SRAM 內。
- 已實測：`epd29_white` 與 `epd29_image` 在 CC2640R2L、1 MHz 下都是 8/8 PASS。
  無面板時 BUSY timeout 較長，等待 heartbeat 約 22 秒屬正常。
- 測試結束時 CPU 停在 SRAM 內，**請 power-cycle target** 再恢復正常使用；
  e-paper 會保留最後顯示的畫面。
