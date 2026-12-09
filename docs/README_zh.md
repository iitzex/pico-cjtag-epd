# cjtagctl

用 Raspberry Pi Pico（RP2040）做 IEEE 1149.7（cJTAG）2-wire 探針，目標是
TI CC2640R2F / CC2640R2L 這類上電預設 2-pin cJTAG 的無線 MCU。

- 腳位固定：**GP28 = TCKC**、**GP29 = TMSC**（雙向）
- Pico 只負責精確的 bit timing 與 cJTAG scan packet 格式
- 所有 TAP / TAP.7 / ICEPick 決策放在 Python host，改序列不必重燒

> 目前狀態：**已在實體 CC2640R2L 上驗證到 Cortex-M DAP、AHB-AP 記憶體存取、
> CPU halt 與 GPIO pulse**。OScan1 與 OScan2 都能：
>
> - 讀到 ICEPick-C / JRC 的 IDCODE `0xBB99A02F`
> - 完成 ICEPick-C routing，讀到 CPU DAP IDCODE `0x4BA00477`
> - 讀到 DP CTRL/STAT `0xF0000000`（power-up ACK）
> - 讀到 AHB-AP IDR `0x24770011`
> - 透過 AHB-AP 讀到 CPUID `0x412FC231` 與 ROM table
> - halt Cortex-M3，把 DIO6 / DIO7 當 GPIO 輸出打 pulse，再 resume
>
> 韌體只負責 timing，所有 TAP / TAP.7 / ICEPick / DAP 決策仍在 Python host。

---

## Repo 結構（各資料夾功能）

- `firmware/`：Pico (RP2040) 韌體，**cJTAG timing engine**。
  - 只負責 bit timing / scan packet / USB CDC 指令收發（不做 TAP/ICEPick 決策）。
  - 主要檔案：`main.c`（啟動入口）、`cli.c`（USB CDC 命令解析 + GP25 狀態 LED）、`cjtag.c`（cJTAG 時序）、`tap.c`（TAP 狀態機底層）。
  - GP25 是板載狀態 LED（awake=亮、sleep=暗）；GP23 WS2812 活動燈已移除。
- `cjtagctl/`：Python host 套件（CLI + 協定/除錯邏輯）。**這是主要控制端**。
  - `cli.py`：`python -m cjtagctl` 命令列入口與參數。
  - `link.py`：USB CDC 封包/指令傳輸。
  - `tap.py` / `bringup.py` / `route.py`：TAP.7 bring-up、OScan 格式切換、ICEPick-C routing。
  - `core.py` / `mem.py`：Cortex-M/DAP/AHB-AP 暫存器與記憶體存取（halt/resume/peek/poke/reset）。
  - `sram.py` / `sram_bin.py`：SRAM 測試程式與任意 `.bin` 載入執行。
  - `flash.py` / `flash_prog.S` / `image.py`：CC2640 flash ROM API stub、image 解析（bin/hex）與燒寫流程。
  - `gdb_*.py`：GDB RSP server（attach/step/breakpoint/flash write 等）。
  - `__init__.py`：對外 re-export（相容 `import cjtagctl as cjtag` 用法）。
- `examples/`：CC2640 target 端 C 範例（由 `cjtagctl` 載入到 SRAM/Flash 執行）。
  - `examples/common/`：共用 linker scripts / headers（`sram.ld`、`flash.ld`、`cc2640r2.h`、`epd29_ssd1675.h`）。
  - `examples/led/`：LED 範例（SRAM / Flash）。
  - `examples/epaper/`：2.9" e-paper 範例（SSD1675 流程）。
- `tests/`：離線單元測試（不需硬體）。
- `tests/hw/`：硬體整合測試（需 Pico + CC2640 target 實機）。
- `docs/`：cJTAG/CC2640/flash/GDB 架構與協定筆記。
- `tests/hw/fixtures/gpram_dio_1hz/`：`tests/hw/test_gdb_source_hw.py` 使用的 GPRAM DIO 1Hz fixture。
- `build/`：本機建置產物（Pico 韌體 / 範例 ELF+BIN），可重建。

## 1. 接線

| Pico | 方向 | Target | 備註 |
|---|---|---|---|
| GP28 | 輸出 | TCKC | 可串 33–100 Ω |
| GP29 | 雙向 | TMSC | 建議串 100–330 Ω；target 側 10k pull-up 到 target VDD |
| GND | — | GND | 必接 |

- RP2040 是 3.3 V。CC2640R2F LaunchPad 的 JTAG 排針是 3.3 V，可直接接。
- 若 target 是 1.8 V，TMSC/TCKC 都需要雙向位準轉換，不能直連。
- GP29 使用 RP2040 內部上拉（約 50 kΩ）避免釋放時浮動；target 端若已有
  keeper/pull-up 更好。
- 不要用 Pico 的 3V3 直接餵 target，除非確認電流與隔離。

### CC2640R2F / CC2640R2L（cJTAG）

- Target 使用 2-pin cJTAG：`TCKC`、`TMSC`（雙向）、`GND`。
- 目標板需自行供電（USB 或電池）；Pico 只接 `TCKC/TMSC/GND` 三條線，不供電給 target。
- 若 target 先前被其他除錯器切到非預設格式，連線前請重新上電，讓它回到預設的 2-pin cJTAG（JScan0）。

### BLOZI / E290 E-ink（待實物確認）

目前找不到可核實的 **BLOZI EDO290** 規格或排線 pinout。公開資料中找到的相近型號是
**Heltec Vision Master E290（HT-VME290）**，其 2.9 吋黑白面板標記為
`DEPG0290BNS800F6 V2.1`，控制器為 SSD1680，解析度 296 × 128。這是 Heltec
板上的面板接線，不代表 BLOZI 的排線腳序相同。

若實物面板標記確認為 `DEPG0290BNS800F6`，可參考 HT-VME290 的訊號對應。表中的
GPIO 編號是 **Heltec ESP32-S3 板級 GPIO**，不是 CC2640 DIO 編號：

| 面板訊號 | HT-VME290 GPIO | 接到 CC2640 時 |
|---|---:|---|
| MOSI / DIN | GPIO1 | SPI MOSI |
| SCK / CLK | GPIO2 | SPI CLK |
| CS | GPIO3 | GPIO 輸出，低有效 |
| DC | GPIO4 | GPIO 輸出 |
| RES / RST | GPIO5 | GPIO 輸出，低有效 |
| BUSY | GPIO6 | GPIO 輸入；高電位表示忙碌 |
| MISO | 未連接 | 不用接 |
| Ve_Ctrl | GPIO18 | HT-VME290 的面板電源控制；不可直接當一般 SPI 訊號照接 |

CC2640 的 SPI 與控制訊號可映射到可用 DIO，無須沿用 ESP32 的 GPIO 數字。
若是裸面板而非帶驅動／電源電路的模組，不能只接 MCU 的 SPI 線或直接以 GPIO 供電；
先依面板 datasheet 與轉接板電路確認電源需求。BUSY 極性、連接器腳序和供電方式也
不能只因為同為 2.9 吋 E-ink 就假設相同。

另找到一份 **BLOZI Endor 2.13 吋**價籤的第三方實機拆解與顯示移植記錄。該實物的
屏幕 FPC 標記為 `HINK-E0213A162-FPC-A0` / `DEM 2145`，主控為
`TLSR8359F512ET32`；此資料比 Heltec E290 更接近 BLOZI，但**不是 EDO290 的型號確認**。
若你的排線有相同標記，可參考這個特定版本的 FPC 對應：

| FPC 腳位 | 訊號 | 說明 |
|---:|---|---|
| 9 | BUSY | 操作中為低電位；CC2640 接 GPIO 輸入 |
| 10 | RST | 面板 reset |
| 11 | DC | 命令／資料選擇 |
| 12 | CS | SPI chip select |
| 13 | SCLK | SPI clock |
| 14 | SDI / MOSI | SPI data；不使用 MISO |
| 15、16 | VDDIO、VCI | 實機記錄為兩腳相連，接 3.0–3.3 V |
| 17 | GND | 地 |

上述 FPC 編號是在 PCB 元件面、MCU 朝上且屏幕連接器朝下時，24 個細焊腳由右至左
編為 1–24（不含固定腳）；照片視角不同會左右鏡像。這是屏幕 FPC 的腳位，不是價籤
板上的 P6 燒錄焊盤。接線前須核對排線標記與方向，並以萬用表確認 GND；不要把這組
腳位套用到標記不同的 EDO290 或 Heltec 面板。

---

## 2. 建置與燒錄

需要 Pico SDK 2.x 與 Arm GNU toolchain（本專案以 SDK 2.3.1 建置）。

```sh
export PICO_SDK_PATH=$HOME/Code/pico-sdk
cmake -S . -B build -G Ninja -DPICO_BOARD=pico
ninja -C build
```

燒錄（按住 BOOTSEL 插 USB，或 target 已在跑就重插）：

```sh
picotool load -f -x build/cjtagctl.uf2
```

`-f` 是必要的：韌體會列舉成 USB CDC，不強制載入時 picotool 會因為裝置正在
執行而拒絕燒錄；`-x` 讓燒完直接重啟。

換成 Pico 2（RP2350）時把 `-DPICO_BOARD=pico` 改成 `-DPICO_BOARD=pico2`。
本專案目前只驗證 RP2040 建置。

---

## 3. `cjtagctl`（Python host）

`cjtagctl` 是這個專案的 Python 主控端（跑在電腦上，透過 USB CDC 控制 Pico 韌體）：
- 負責 cJTAG/TAP.7 bring-up、OScan1/OScan2 切換、ICEPick-C routing
- 透過 DAP/AHB-AP 做記憶體讀寫、CPU halt/resume/reset
- 提供 SRAM 載入執行（`.bin`）、Flash image 燒寫驗證、GDB RSP server
- Pico 韌體只做底層 timing；協定/除錯流程都在這個套件裡

### Pico USB 低功耗（可選）

`tools/pico_sleep.py` 可控制 Pico firmware 的 cooperative 低功耗模式（`U` 指令，USB suspend 驅動）：

```sh
.venv/bin/python tools/pico_sleep.py --port /dev/tty.usbmodemXXXX status
.venv/bin/python tools/pico_sleep.py --port /dev/tty.usbmodemXXXX arm
.venv/bin/python tools/pico_sleep.py --port /dev/tty.usbmodemXXXX force
.venv/bin/python tools/pico_sleep.py --port /dev/tty.usbmodemXXXX off
```

注意（本專案在 macOS + USB CDC 實測）：
- `status` 回 `OK usb_suspended=<0|1> armed=<0|1> force=<0|1> gp25=<0|1>`；`gp25` 是板載狀態 LED，`1` = 亮/awake、`0` = 暗/sleep。
- `arm`（`U sleep`）只在 host 真的 USB suspend 時進 `__wfi()`；`force`（`U force`）立刻進入（測試用，重新開序列埠或重插 USB 喚醒）；`off`（`U off`）取消兩種模式。
- 需要已燒錄支援 `U` 指令的 Pico firmware；舊版會回 `ERR unknown command 'U'`。
- 這是 **USB suspend 驅動** 的 cooperative 低功耗（USB suspend 時才 `__wfi()`），不是 RP2040 dormant。
- 實測在 macOS 上 arm 並關閉序列埠後，`usb_suspended` 仍為 `0`、ioreg power state 也未下降，因此**沒有觀察到省電**（前提是沒有實際 USB suspend 事件）。
- 重新開啟序列埠會喚醒/保持活躍；要保證 0 mA 請直接拔 USB。

## 3.1 Host 端環境

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

> 下面範例寫 `python3`；本專案實測是用專案內的虛擬環境，請把
> `python3` 換成 `.venv/bin/python`（系統 Python 不一定裝了 pyserial）。

找 USB CDC 裝置（macOS）：

```sh
ls /dev/tty.usbmodem*
```

讀 IDCODE（會先做完整 2-wire cJTAG bring-up）：

```sh
python3 -m cjtagctl --port /dev/tty.usbmodem1101 --idcode
```

本專案在 **CC2640R2L 實測**到 ICEPick-C / JRC 的 IDCODE `0xBB99A02F`；
OpenOCD 設定用 `0x0B99A02F` 並忽略 version nibble。可以加上檢查：

```sh
python3 -m cjtagctl --port /dev/tty.usbmodem1101 \
    --idcode --expect-id 0xBB99A02F
```

`--expect-id` 會遮掉 version nibble，只比對低 28 bits。不同晶片/模組的
version nibble 可能不同，但低 28 bits 應一致。

其他選項：

```sh
--format oscan1|oscan2    # 預設 oscan1
--speed 1000              # TCKC kHz，預設 1000
--settle-us 1000          # bring-up 前的 settle 時間
--repeat 5                # 重複 bring-up + IDCODE，測穩定度
--no-bringup              # 只送後續命令
--reset-first             # bring-up 前先送 reset escape（卡住時用）
--monitor                 # 只印韌體狀態
--escape 10               # 送 escape reset（>=8 邊）
--raw-dr 32               # bring-up 後讀 32-bit DR
--ir 0x1 --ir-bits 6      # 先載入 IR 再讀
--route                   # bring-up + ICEPick routing，把 CPU TAP 接上
--tap-port 0              # ICEPick TAP port（0–15 debug，16–31 test）
--cpu-id                  # routing 後讀 CPU DAP IDCODE
--dp-status               # routing + power-up，印 DP CTRL/STAT
--ap-id                   # routing + power-up，讀 AP IDR
--peek 0xE000ED00         # routing + power-up，透過 AHB-AP 讀 32-bit 記憶體
--gpio-pulse 6            # halt CPU，把 DIO6 當 GPIO 輸出 pulse，再 resume
--pulse-count 5           # pulse 次數（預設 5）
--pulse-period-ms 400     # pulse 週期（預設 200 ms）
--sram-bin app.bin        # 載入 raw .bin 到 SRAM 並執行（不還原 target）
--sram-base 0x20000000    # --sram-bin 載入位址（預設 0x20000000）
--sram-stack-top 0x20005000 # --sram-bin 初始 SP
--flash-test              # 擦寫 0x1E000 sector 並讀回驗證；完成後 CPU 保持 halted
--flash-write IMAGE       # .bin/.hex：擦除用到的 sector、寫入、讀回驗證
--flash-base 0            # raw .bin 的載入位址（預設 0）
--flash-allow-ccfg        # 允許寫最後含 CCFG 的 sector（預設拒絕）
--flash-timeout 10        # 每次 flash stub 的等待秒數
--reset                   # 發送 SYSRESETREQ（可搭配 --flash-write 燒完後啟動）
--explicit-check 4        # 額外送 check packet（診斷用，會破壞 OScan1）
-v                        # 印出每一條 USB 命令與回覆
```

`--flash-test` 只適用本次確認的 CC2640R2L：先確認 32 個 Flash sector 與 ROM
API，再讓 M3 在 SRAM 呼叫 ROM erase/program，最後由 AHB-AP 讀回 64-byte 測試圖樣。
它會**擦除 `0x1E000–0x1EFFF` 整個 4 KiB sector**（可能破壞現有應用程式），但
避開最後含 CCFG 的 `0x1F000` sector。完成後會保留 CPU halted；測試前請確定可接受
覆蓋該 sector，測試後 power-cycle target。

```sh
python3 -m cjtagctl --port /dev/tty.usbmodem1101 --format oscan1 --flash-test
```

### 通用 image 燒錄（`.bin` / Intel HEX）

`--flash-write` 把「解析 image → 只擦用到的 sector → 用 ROM API 分批寫入 →
逐 byte 讀回驗證」串成一個流程：

```sh
# ELF 請先轉成 Intel HEX；這裡不解析 ELF
arm-none-eabi-objcopy -O ihex firmware.elf firmware.hex

python3 -m cjtagctl --port /dev/tty.usbmodem1101 --flash-write firmware.hex
python3 -m cjtagctl --port /dev/tty.usbmodem1101 \
    --flash-write app.bin --flash-base 0x0
```

行為與安全規則：

- 支援 raw `.bin`（位址由 `--flash-base` 指定，預設 `0x0`）與 Intel HEX
  （record type 00/01/02/04；03/05 的 entry point 忽略）。檔案在**開啟序列埠
  之前**就完成解析與範圍檢查，格式錯誤不會碰硬體。
- 只擦除 image 實際碰到的 4 KiB sector，不是整顆 flash。
- **最後一個 sector `0x1F000` 預設拒絕**，因為 erase 會連 `0x1F800` 的 CCFG
  一起清掉。確定要覆蓋時才加 `--flash-allow-ccfg`；本工具沒有備份 CCFG。
- 每個 segment 的頭尾會補 `0xFF` 對齊到 32-bit，並以 1 KiB 為一批呼叫
  ROM `FlashProgram()`；因為 touched sector 已經先 erase，補 `0xFF` 不會
  破壞其他資料。
- 寫完後經 AHB-AP 逐 byte 讀回比對；預設完成後 CPU 保持 halted，可加
  `--reset` 發送 `SYSRESETREQ` 啟動新程式，或 power-cycle target。

2026-12-05 實測（CC2640R2L、OScan1 @ 1 MHz）：

| 測試 | image | 結果 | stub 時間 | 總時間 |
|---|---|---|---|---|
| `tests/test_flash_image_hw.py` | 2 segments：`0x1D003` 61 B（未對齊）＋ `0x1E000` 64 B | PASS，readback MATCH，`0x1C000` 未被擦除 | 163 ms | 7.0 s |
| CLI `--flash-write` | 32 B @ `0x1E000` | PASS，readback MATCH | 89 ms | 5.8 s |

總時間主要花在 AHB-AP 傳輸與狀態備份/還原，不是 flash 本身。改成
batch 路徑（`B` 命令，一次 USB 往返送多個 DR scan）後實測
`mem_read_block` / `mem_write_block` 約 **0.27 ms/word**（256 words,
1 MHz），換算 128 KiB 映像單趟約 9 秒、寫入＋讀回約 20 秒。
單字路徑也把 IR/DR scan 與 state move 併進 `Q` 組合命令，一個 `Q` 就做完
TAR 寫入、discard 讀、資料讀，一次 `mem_read32` 只要 **1 條 USB 命令**
（健康 target 實測約 1.3 ms/read），GDB 停板讀 17 個 core registers
從約 120 ms 降到 **約 67 ms**。下一個實用化瓶頸回到 flash stub 本身與 erase 時間。

### SRAM 執行 / Flash 燒寫

載入任意 raw `.bin` 到 target SRAM 並執行（**不還原 target 狀態**，適合持續跑的範例；重插電源會消失）：

```sh
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodem1101 \
  --sram-bin build/examples/led/led_breath2.bin
```

把 flash image 燒到 target flash（**重插電源仍可執行**；映像需含 Cortex-M vector table，範例見 `examples/led/led_breath2_flash.c`）：

```sh
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodem1101 \
  --flash-write build/examples/led/led_breath2_flash.bin --flash-base 0 --reset
```

- `--sram-bin` 預設載入位址 `0x20000000`，入口 `PC=base|1`（Thumb），`SP=0x20005000`；可用 `--sram-base` / `--sram-stack-top` 調整
- `--flash-write` 支援 raw `.bin`（需搭配 `--flash-base`）與 `.hex`；會擦除映像涵蓋的 sector 並讀回驗證，預設拒絕 CCFG sector
- `--reset` 會發送 `SYSRESETREQ`（燒完 flash 後可用它啟動新程式）
- 已實測：`led_breath2_flash.bin` 燒入後 target LED 會亮，**重新插電後也會自動執行**

CC2640 target 端 C 範例見 `examples/`：
- `examples/led/`：LED（SRAM / Flash）
  - `led_blink.c` / `led_breath2.c`（+ `_flash.c`）：LED 示範
  - `led_off.c` / `led_off_flash.c`：把 DIO3/DIO4 關燈並保持（flash 內示範程式一直亮時可用）
- `examples/epaper/`：2.9" e-paper（SSD1675 流程）
  - `epd29_white.c`：白屏
  - `epd29_image.c`：黑白圖案
  - `epd29_tricolor.c`：黑/白/紅三色
  - `epd29_shapes.c`：形狀測試（黑圓 + 紅三角 + 白底）
  - `epd29_pick.c`：顯示 logo 圖片（三色，SRAM）
    - 來源圖：`examples/epaper/assets/logo.png`
    - 三色圖：`examples/epaper/assets/logo_3color.png`
    - e-paper 尺寸圖（128x296）：`examples/epaper/assets/logo_3color_epd_128x296.png`
    - 程式內嵌點陣：`examples/epaper/pick_image.h`（由上圖產生，保持原圖方向）

#### 面板參考照片

| 外包裝 | 拆開後的電路板 | EPD 接腳規格 |
|---|---|---|
| <img src="epd1.webp" alt="2.9 吋電子紙模組外包裝" width="240"> | <img src="epd2.webp" alt="拆開後的 2.9 吋電子紙模組電路板" width="240"> | <img src="epd3.webp" alt="SSD1675 接腳定義表" width="240"> |

這些範例用的面板是常見的 2.9 吋 128x296 黑白紅三色模組；照片分別是外包裝、
拆封後的電路板，以及 `epd29_*.c` 對照的 SSD1675 接腳定義。

> e-paper 實測備註（本次面板）：RED RAM (`0x26`) 極性為 `1=紅, 0=不紅`；同一像素若同時標紅+黑，需以紅色優先（BW 平面設白）才會顯示正確。若左右鏡像，請在顯示程式內做 X 軸鏡像（bit 反轉/左右對調），不要預先翻轉來源圖片。`epd29_pick.c` 已用程式端 X 軸鏡像修正，實機顯示方向正確。

### 硬體測試（tests/hw/）

硬體整合測試放在 `tests/hw/`（需接實機，會影響 target 狀態）：

```sh
.venv/bin/python tests/hw/test_flash_hw.py --port /dev/tty.usbmodem1101
.venv/bin/python tests/hw/test_flash_image_hw.py --port /dev/tty.usbmodem1101
.venv/bin/python tests/hw/test_speed_hw.py --port /dev/tty.usbmodem1101
.venv/bin/python tests/hw/test_example_led_hw.py --port /dev/tty.usbmodem1101
.venv/bin/python tests/hw/test_example_epd_hw.py --port /dev/tty.usbmodem1101
.venv/bin/python tests/hw/test_example_epd_hw.py --port /dev/tty.usbmodem1101 --example epd29_image
```

`test_example_*` 是範例回歸測試：建置 LED / e-paper 範例、載入 SRAM，
再透過 AHB-AP 取樣 GPIO 驗證行為（LED：PWM、呼吸、慢速閃爍；e-paper：面板腳位
+ 最後的 heartbeat 迴圈）。e-paper 測試的 `--example` 可換成
`examples/epaper/` 下的任一範例（預設 `epd29_white`）；`epd29_white` 與
`epd29_image` 已在實機（CC2640R2L，1 MHz）跑過 8/8 PASS。面板是否真的
顯示白屏/圖案仍需目視確認。範例的延遲用 CPU 迴圈換算，絕對秒數會隨
程式碼/時脈變動，因此測試驗的是脈衝的相對行為，不硬性要求整數秒。

離線測試（不需硬體）：

```sh
python3 -m unittest tests.test_offline tests.test_image tests.test_gdb_server
```

### GDB server（Cortex-M3 除錯）

`python3 -m cjtagctl.gdb_server` 會先做完整 cJTAG bring-up + routing + halt，再開一個
GDB Remote Serial Protocol server，讓 `arm-none-eabi-gdb` 直接 attach。
斷點走 Cortex-M3 的 **FPB（Flash Patch and Breakpoint）硬體比較器**，不 patch
flash（flash 唯讀，軟體斷點不可行）。

啟動 server（另開一個終端，會佔住序列埠）：

```sh
.venv/bin/python -m cjtagctl.gdb_server --port /dev/tty.usbmodem1101
```

```text
firmware: cjtagctl 0.3.0 fmt=oscan1 state=IDLE speed=1000kHz
[fpb] revision=0 code_comparators=7
[target] halted DHCSR=0x00030003 PC=0x10000e62
Connect with:
  arm-none-eabi-gdb -ex 'target remote 127.0.0.1:3333' your_firmware.elf
[rsp] listening on 127.0.0.1:3333
```

連線與基本操作：

```gdb
target remote 127.0.0.1:3333
info registers          # g / p
set $r0 = 0x12345678    # P
x/8wx 0x20000000        # m
set {int}0x20004000 = 1 # M
hbreak *0x0000c15e      # Z1 -> FPB comparator
continue                # vCont;c
stepi                   # vCont;s
detach                  # D
```

支援的封包：`?`、`g/G/p/P`、`m/M/X`、`c/s/vCont`、`Z0/Z1/z0/z1`、`qRcmd`
（monitor）、`D`、`k`，以及 `qXfer:features:read`、`qXfer:memory-map:read`。
`Z0`（軟體斷點）與 `Z1`（硬體斷點）都由 FPB 提供，所以 `break` 與 `hbreak`
都能用；FPB rev0 只覆蓋 `0x00000000–0x1FFFFFFF`（flash + ROM），SRAM 位址的
斷點會回 `E01`。

monitor 命令：

```gdb
monitor info      # DHCSR / DFSR / PC / SP / FPB 狀態
monitor fpb       # FPB 比較器一覽
monitor halt
monitor resume
monitor reset
```

server 選項：

```text
--port /dev/tty.usbmodem1101   序列埠（必填）
--speed 1000                   TCKC kHz（預設 1000）
--format oscan1|oscan2         預設 oscan1
--settle-us 1000
--reset-first                  bring-up 前先 reset
--host 127.0.0.1               listen 位址（預設只綁本機）
--gdb-port 3333
--once                         GDB 第一次斷線後結束 server
--no-verify-writes             略過 SRAM 寫入回讀檢查
-v                             印出每個 RSP 封包
```

### GDB 端到端硬體驗收

`cjtagctl/test_gdb_hw.py` 會自己啟動 `gdb_server.py --once`，再用真正的
`arm-none-eabi-gdb` 完成下列動作並逐項檢查：

- `target remote` 交握、`info registers`（PC/SP）
- 讀 flash vector table（`0x0` / `0x4`）
- `hbreak *$pc` + `continue`（FPB 斷點停在原 PC）
- 在 SRAM 放一個 NOP 後 `stepi`，PC 前進 2 bytes
- `monitor status` 顯示 `S_HALT=1`
- `detach` 後 target 恢復執行（`S_HALT=0`）
- GDB 不再出現 memory-map 解析警告、server log 無 traceback

```sh
.venv/bin/python cjtagctl/test_gdb_hw.py --port /dev/tty.usbmodem1101
.venv/bin/python cjtagctl/test_gdb_hw.py --port /dev/tty.usbmodem1101 \
    --format oscan2 --speed 2000
```

2026-12-05 實測 OScan1 @ 1 MHz 與 OScan2 @ 2 MHz 都是 15/15 PASS。
不需要 target ELF：全部用裸位址。測試會暫時改寫 `0x20004000` 的 2 bytes、
單步一個 NOP 後還原記憶體與 PC，屬非破壞性。執行前先確認 `:3333` 沒被
佔用；測試結束時 server 會自動結束。

**第一版限制**：不提供 flash erase/program。可寫範圍只有 GPRAM
（`0x11000000–0x11001FFF`）、`0x20000000` 以上的 SRAM/週邊/PPB；flash 與 ROM
一律拒絕。因此 GDB 的 `load` **只能載入 GPRAM 程式**（例如下面的 1b 測試），
不能燒錄 flash。單步用 `DBGKEY | C_DEBUGEN | C_STEP`（不帶 `C_HALT`）。
server 回傳的 memory-map 把 flash/ROM 標成 `rom`（可讀不可寫）、GPRAM/SRAM
與週邊標成 `ram`；沒有 `flash` 區域，所以 GDB 不會嘗試 `vFlash*`。列出的
區域才可存取（GDB 預設把未列出的位址視為不可存取）。

> 本專案的 CC2640R2L 目前 CCFG（`0x1F800`）是空白，從 flash vector 真正跑起
> reset handler 約數十毫秒後 target 會自我重置。驗證斷點時在 reset handler
> 入口下 `hbreak` 即可（中斷指令執行前就命中，早於 reset）；或把測試迴圈放進
> GPRAM（`0x11000000`）再跑，就不會觸發 app 的自我重置。

### 1b：source-level GDB + 全 DIO 1 Hz（GPRAM）

1a 用裸位址驗證 RSP 與斷點；1b 則用**有符號的 ELF** 驗證真正的
source-level 體驗：`break main`、`next`、`info symbol` / `info line`，並讓
所有 bonded DIO 輸出約 1 Hz 方波。測試程式是 freestanding（無 SDK、無
libc、無 vector table），放在 GPRAM，所以不需要 target 原本的 firmware ELF。

建置：

```sh
make -C tests/hw/fixtures/gpram_dio_1hz
arm-none-eabi-size tests/hw/fixtures/gpram_dio_1hz/build/gpram_dio_1hz.elf
# text 388 B, bss 16 B（實際大小依 toolchain 版本略異）
```

`tests/hw/fixtures/gpram_dio_1hz/gpram_dio_1hz.c` 的重點：

- `reset_handler` 是 naked assembly：`cpsid i`、設定 SP、清 `.bss`、呼叫
  `main`；避免 GCC prologue 在 SP 設定前壓 stack。
- SysTick 以假設的 48 MHz 系統時鐘計時。24-bit reload 放不下 0.5 s
  （24,000,000），所以用 `12,000,000 - 1` × 2 = 0.5 s 半週期。
- 每次翻轉 `GPIO_DOUTTGL = 0xFFFFFFFF`，等於一次翻轉 32 個 DOUT bit。
- `toggle_count`、`dout_last`、`din_last` 是給 GDB 讀的進度/腳位狀態。

手動操作（server 另開一個終端）：

```sh
.venv/bin/python -m cjtagctl.gdb_server --port /dev/tty.usbmodem1101 --once
```

```gdb
arm-none-eabi-gdb tests/hw/fixtures/gpram_dio_1hz/build/gpram_dio_1hz.elf
(gdb) target remote 127.0.0.1:3333
(gdb) load
Loading section .text, size 0x184 lma 0x11000000
Start address 0x11000000, load size 388
(gdb) set $pc = reset_handler
(gdb) break main
(gdb) continue
Breakpoint 1, main () at gpram_dio_1hz.c:136
136         configure_all_dio();
(gdb) next
137         systick_start();
(gdb) info symbol $pc
main + 4 in section .text
(gdb) info line *$pc
Line 136 of "gpram_dio_1hz.c" starts at address 0x11000170 <main+4>
   and ends at 0x11000174 <main+8>.
```

自動驗收：

```sh
.venv/bin/python tests/hw/test_gdb_source_hw.py --port /dev/tty.usbmodem1101
```

測試會先 `make -C tests/hw/fixtures/gpram_dio_1hz`（可用 `--no-build` 關閉），啟動
`gdb_server.py --once`，再用真正的 `arm-none-eabi-gdb` 完成 17 項檢查：
`load` 到 GPRAM、`break main` 停在原始碼行、`info symbol` / `info line`、
`next` 前進一行、`toggle_all_dio` 斷點命中原始碼、三次命中的
`toggle_count` / `DOUT` / `DIN`、脫離後實測半週期、`detach` 恢復、server
無 traceback。2026-12-05 實測 OScan1 @ 1 MHz：17/17 PASS，
`main=gpram_dio_1hz.c:136`、`next_line=137`、`toggle_line=128`、
`DOUT=0xFFFFFFFF`、`DIN=0x00007FFF`、半週期 0.506 s（0.988 Hz）。

**15 根還是 31 根 DIO？** 本機 CC2640R2L 是 RHB 封裝，只有 DIO0–DIO14
共 15 根 bonded GPIO；`DOUT` 翻轉 32 bit，但只有這 15 根會出現在實體腳位。
`DIN` 讀回 `0x00007FFF` 正是這 15 根的遮罩（高電位時 pad 回讀為 1）。
RGZ 封裝應為 31 根，換板子時這個遮罩會不同，測試只要求
`DOUT=0xFFFFFFFF` 且 `DIN != 0`，不會寫死 0x7FFF。

cJTAG 使用專用的 `JTAG_TCKC` / `JTAG_TMSC` 腳（RHB：pin 13/14），不是
DIO16/17；DIO16/17 只在 4-wire JTAG 當 TDO/TDI。因此把全部 DIO 設成 GPIO
不會斷掉除錯連線。

**觀察波形**：量 DIO0–DIO14 對 GND，預期每根都是約 1 Hz 方波（高/低各
0.5 s）。測試結束 `detach` 後 target 會繼續跑這個 1 Hz 程式，直到 reset 或
斷電；程式沒有寫 flash，重新上電就會恢復原狀。

**不要用兩個斷點的時間差量 1 Hz**：這個平台的 AHB-AP 每次 32-bit 存取約
數十 ms，GDB 每次停下會重讀暫存器；實測同一個斷點連按 `continue`，即使
程式沒有 delay，兩次命中仍相隔約 2.8 s。1b 測試因此用
`monitor resume` → host sleep 6 s → `monitor halt`，直接比較
`toggle_count` 的變化量。

### ICEPick-C routing / CPU DAP

```sh
python3 -m cjtagctl --port /dev/tty.usbmodem1101 \
    --format oscan2 --reset-first --cpu-id
```

```text
CPU IDCODE = 0x4ba00477
             Cortex-M DAP (expected)
```

`--cpu-id` 內部會做完整 bring-up、ICEPick CONNECT、router setup 與
port 0 tapenable，再把 ICEPick 切回 bypass。之後的掃描鏈是
`[ICEPick ir6][CPU ir4]`（ICEPick 最靠 TDI），因此 CPU IR 掃描共 10 bits，
DPACC/APACC 資料掃描共 36 bits（35-bit packet + 1-bit bypass）。

```sh
# DP 是否已 power up（CSYSPWRUPACK/CDBGPWRUPACK）
python3 -m cjtagctl --port /dev/tty.usbmodem1101 \
    --format oscan2 --reset-first --dp-status
# DP CTRL/STAT = 0xf0000000

# 讀 AP IDR（Cortex-M3 AHB-AP，型號 0x2477）
python3 -m cjtagctl --port /dev/tty.usbmodem1101 \
    --format oscan2 --reset-first --ap-id
# AP IDR = 0x24770011
```

注意：**每次 target reset 後都要重做 routing**。ICEPick 一旦進入 RESET
就會停止把 CPU TAP 接在鏈上；`--reset-first` 會重置 target，所以
routing 必須在它之後重跑（`--cpu-id` 等選項已自動處理）。

### AHB-AP 記憶體存取、halt 與 GPIO pulse

```sh
# 讀 Cortex-M3 CPUID（SCS）
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodem1101 \
    --format oscan1 --peek 0xE000ED00
# MEM[0xe000ed00] = 0x412fc231       Cortex-M3 r2p1

# 讀 ROM table 第一筆
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodem1101 \
    --format oscan1 --peek 0xE00FF000
# MEM[0xe00ff000] = 0xfff0f003

# halt，把 DIO6 當 GPIO 輸出 pulse 5 次，再 resume
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodem1101 \
    --format oscan1 --gpio-pulse 6 --pulse-count 5 --pulse-period-ms 400
# CPU halted (DHCSR=0x03030003)
# DIO6 pulsed 5x; DOUT=0x00000000 DIN(high)=0x00000040 DIN(low)=0x00000000
#              DIO6 pad follows the output
```

`--gpio-pulse` 的流程：

1. `dap_power_up()`（同時寫 `CTRL_STAT_CLEAR` 清掉 DP STICKYERR）
2. `target_prepare()`：開 `PRCM:PDCTL1.CPU_ON`、`PRCM:PDCTL0.PERIPH_ON`
   與 GPIO clock（`PRCM:GPIOCLKGR` + `PRCM:CLKLOADCTL.LOAD`）
3. 寫 DHCSR `0xA05F0003` halt，等 `S_HALT`
4. 把 `IOCFG<dio>` 設成 GPIO 輸出、`IE=1`、無 pull，`GPIO:DOE` 設為輸出
5. 用 `GPIO:DOUTSET` / `GPIO:DOUTCLR` 打 pulse，並在 high / low 時讀
   `GPIO:DIN`
6. 還原原本的 `IOCFG` / `DOE`，最後 resume

DIO6 / DIO7 在 CC2640R2 LaunchPad 上是 LED。`DIN(high)` / `DIN(low)` 是從
pad 讀回的值，能證明輸出真的到腳位；如果沒有接 LED，也可以用邏輯分析儀
直接看 DIO。

**這一段踩到的坑：**

- **STICKYERR 會讓整個 AHB-AP 看起來壞掉**：一旦 DP `CTRL/STAT` 的
  STICKYERR 被設起來，後面所有 AP 存取都會回 0（AP IDR 也會變 0）。讀到
  未供電的周邊或前一個 session 留下的錯誤都會造成這個狀態。
  `dap_power_up()` 現在會一起清 STICKYERR。
- **CC26x0 standby 後 PERIPH domain 會關、GPIO clock 會 gated**：直接讀
  `0x40022000` 會 bus error。`target_prepare()` 會先開
  `PDCTL0.PERIPH_ON`、`GPIOCLKGR`，再寫 `CLKLOADCTL.LOAD` 讓設定生效。
- **CC26x0 的 PRCM 在 `0x40082000`**（`PDCTL0=+0x12C`），不是 CC26x2 的
  `AON_PMCTL` 佈局；網路上的範例常把兩者混在一起。
- AP 讀取是 posted：`mem_read32()` 會先丟掉一次舊結果，第二次掃描才是
  TAR 指到的資料。

---

## 4. 韌體命令協定

一行一個命令，回應以 `OK` 或 `ERR` 開頭。Hex 資料一律 **LSB first**。

| 命令 | 說明 |
|---|---|
| `?` / `P` | 版本與狀態 |
| `K <khz>` | 設定 TCKC 頻率（10–10000 kHz） |
| `E <edges>` | cJTAG escape；TMSC 翻轉 edges 次，TCKC 保持 high，邊緣間隔 5 µs |
| `F <fmt>` | `jscan0` / `jscan3` / `oscan1` / `oscan2` |
| `M <bits> <hex>` | 送 TMS/TMSC 序列，更新 TAP 狀態 |
| `X <bits> <hex> [state]` | 送原始序列，不更新 TAP；可強制狀態 |
| `Y <bits> <hex>` | 不論格式，固定 1 TCKC/bit；不更新 TAP（check packet 用） |
| `S <bits> <hex>` | 在 IR/DR shift 中 shift，回傳 TDO；最後 1 bit 帶 TMS=1（離開 shift 到 EXIT1） |
| `B <bits> <count> <hex>` | 批次 shift：同一寬度連續 `count` 個 DR packet，一次 USB 往返回傳全部 TDO |
| `D <bits> <count> <pre_n> <pre_hex\|-> <post_n> <post_hex\|-> <hex>` | move + 批次 scan + move，一次往返 |
| `b <bits> <count> <len>` / `d ... <len>` | `B`/`D` 的二進位變體：ASCII header 行（含宣告長度）+ raw payload；banner 以 `bin=1` 標示支援。錯誤回覆恆為 ASCII，host 可用 `P` 重同步 |
| `Q M\|S <bits> <hex> ...` | 依序執行多個 move/scan，一次 USB 往返回傳串接的 TDO（最多 32 個 op） |
| `C <cycles>` | TMS=0 打 clock |
| `Z` | 腳位 idle（TCKC low、TMSC 釋放） |
| `V` | 讀回 TCKC/TMSC 電平與 TMSC 的 OE/OUT 位 |
| `R` | KEEPER 探測：target 是否接手 TMSC |
| `U [sleep\|force\|off]` | USB 低功耗控制；無參數回報 `usb_suspended/armed/force/gp25`（詳見 §3） |
| `W <us>` | 等待 |

一個「logical cycle」的定義：

- **JScan0**：1 個 TCKC，本 2-wire 實作只把 TMSC 當 TMS 用（無 TDI/TDO）
- **OScan1**：固定 3 個 TCKC — nTDI、TMS、TDO
- **OScan2**：IR/DR shift 內 3 個 TCKC；其他狀態 1 個 TCKC（只送 TMS）

`S` 會依目前格式自動選 3-clock 或 1-clock packet，host 不必處理。

`B` 與 `Q` 是兩個「一次往返做完一串事」的命令，韌體仍然只執行 host
算好的位元序列，不懂 DAP 語意：

- `B` 用於同寬度的連續 DR scan（例如 AP DRW 連續讀寫多個 word）。
- `Q` 用於異質序列：host 送出 `M <bits> <hex>`（TMS move）與
  `S <bits> <hex>`（IR/DR scan）交錯的列表，韌體照順序執行，回覆把每個
  `S` 的 TDO 依序串接；host 依已知寬度切回。錯誤會指出是第幾個 op 之後
  失敗（`ERR script ...`）。host 端對應 `PicoLink.scan_script()` /
  `TapController.script()`。

**`S` 的最後一個 bit 會同時把 TMS 拉高**，讓 target 在同一個 cJTAG packet
內把最後一個資料 bit 送進 IR/DR 並離開 shift state（到 IR-/DREXIT1）。
這點很重要：若像舊版一樣先 shift 完 N bits、再另外送一個 TMS=1 packet
來離開，那個額外 packet 會多送進一個資料 bit。讀取看起來仍正常（TDO 在
多送 bit 之前就已取樣），但**所有寫入都會被右移 1 bit 而永遠無法 latch**
（CONNECT/ROUTER 就是因此一直失效）。OpenOCD 的 `bitbang_scan` 也是在
最後一個 bit 就把 TMS 設為 1。

> 注意：這個 2-wire 實作的 JScan0 只把 TMSC 當 TMS 用，不攜帶 TDI/TDO。
> bring-up 期間的 TAP.7 control scan 資料是 don't-care，所以沒問題；
> 真正的資料掃描一定要先切到 OScan1/OScan2。`S` 在 JScan0 會回 `ERR`。

---

## 5. Bring-up 序列（CC13x0 / CC26x0）

實作對照 OpenOCD Gerrit patch 10276 已驗證過的序列：

```text
F jscan0
settle：TMSC=1 打 1 ms 的 clock（停在 RESET）
tap7_control_level 2
tap7_command STC1 1
tap7_command STFMT 9|10          # 9=OScan1, 10=OScan2
F oscan1|oscan2                   # 探針端切換
tap7_command CCE 0
tap7_command STMC 1
```

**不需要再額外送 check packet。** `tap7_command` 會依 OpenOCD 的規則自動補：

- 切到 advanced 時（STFMT）送 size 5
- advanced 格式下每個命令先 prepend 一個 SP clock，再送 size 4

因此 target 實際看到的 check packet 總長是：

- **OScan1**：SP 3 clocks + CP 4 = **7**，正好落在 `7 + 3k` 的有效格點
- **OScan2**：SP 1 clock + CP 4 = **5**

實測結果：再送一個 explicit check packet 反而會失敗。OScan1 會變成
`7 + 4 = 11`（不在 `7 + 3k` 上），target 直接掉出 check-process-active
mode，讀值變成 `0xffffffff`。所以 `cc26x0_bringup()` 預設
`explicit_check=0`；`--explicit-check` 只保留給診斷實驗。

check packet 本體必須是**逐 bit 1 個 TCKC**，不能跟著掃描格式變成
OScan1 的 3 clocks；韌體的 `Y` 命令就是為此存在。prepend 的 SP clock
才使用當前格式。

若 target 已被先前的 session 切到 advanced 格式，`F jscan0` 只會改探針端，
target 不會跟著回去；這時要先加 `--reset-first`（reset escape）讓 target
回到 JScan0 / TLR。

---

## 6. ICEPick-C routing

實作對照 OpenOCD `tcl/target/ti/icepick.cfg` 的 `icepick_c_tapenable`：

```text
CONNECT:  IR = 0x07 (6 bits)，DR = 0x89 (8 bits)
SETUP:    ROUTER IR = 0x02，DR32 = (1<<31)|(block0<<28)|(reg1<<24)|0x001000
TAPENABLE port 0（block 2）:
          DR32 = 0xA0110048   # power + clock for TAP
          DR32 = 0xA0112048   # debug "default" mode
          DR32 = 0xA0112148   # finally select the TAP
BYPASS:   IR = 0x00 (6 bits)，再打 10 個 clock
```

ROUTER 的 32-bit DR 格式：

```text
bit 31      RW（1 = write, 0 = read）
bits 30:28  block
bits 27:24  register
bits 23:0   payload
```

幾個容易踩到的點：

- **JRC 的 IR 是 6 bits**，不是 5 bits。先前看起來「5 bits 也能用」其實是
  `S` 多送一個資料 bit 的 bug 造成的假象：多出的那個 bit 讓 5-bit 值剛好
  落在正確位置。修正 `S` 之後必須用完整的 6-bit IR，ICEPick 指令才會
  正確 latch。
- CONNECT 的 DR 讀回需要**兩次掃描**：第一次送 read request，第二次才
  拿到資料。寫入 `0x89` 成功後會讀回 `0x09`（connected 狀態）。
- routing 完成後鏈變成 **`[ICEPick ir6][CPU ir4]`**（ICEPick always-first、
  最靠 TDI；CPU 在 TDO 側），所以 CPU IR 掃描要送 **10 bits**：低 4 bits 是
  CPU 指令，高 6 bits 保持 ICEPick bypass（`0x00`）。
- DPACC/APACC 的封包本體是 **35 bits**（`{DATA[31:0], A[3:2], RnW}`），
  加上 ICEPick 的 1-bit bypass，實際 DR 掃描是 **36 bits**。
- DP/AP 讀取是 **pipelined**：第一次掃描回傳上一次的結果，第二次掃描才是
  本次要讀的值。`dp_read()` / `ap_read()` 已封裝成掃兩次。
- 連續的 router 寫入要停在 **DRPAUSE**，不要進 RUN/IDLE；更不能進 RESET。

---

## 7. 實測結果（2026-12-04，CC2640R2L）

### 可重現性

指令：

```sh
.venv/bin/python -m cjtagctl --port /dev/tty.usbmodem1101 \
    --format oscan1 --reset-first --repeat 5 \
    --expect-id 0xBB99A02F --idcode
```

OScan1 與 OScan2 各跑 5 輪、每輪讀 2 次，合計 10/10 都是：

```text
IDCODE[0.0] = 0xbb99a02f
           version=0xb part=0xb99a mfg=0x017
```

速度掃描（每點一次，皆帶 reset escape）：

| 格式 | 100 kHz | 250 kHz | 500 kHz | 1 MHz | 2 MHz | 5 MHz |
|---|---|---|---|---|---|---|
| OScan1 | `0xBB99A02F` | `0xBB99A02F` | `0xBB99A02F` | `0xBB99A02F` | `0xBB99A02F` | `0xBB99A02F` |
| OScan2 | `0xBB99A02F` | `0xBB99A02F` | `0xBB99A02F` | `0xBB99A02F` | `0xBB99A02F` | `0xBB99A02F` |

完整的自動化速度驗證見 `cjtagctl/test_speed_hw.py`：它對每個速度 × 格式
重跑 bring-up，並檢查 CPU IDCODE、AP IDR、flash vector table 與 17 個
core register。2026-12-05 實測 100 kHz 到 5 MHz（韌體上限）共 16 個
組合全部通過。

### `0xBB99A02F` 是什麼

這是 IEEE 1149.1 IDCODE，依欄位拆開：

| 欄位 | 值 | 意義 |
|---|---|---|
| bit 0 | `1` | 固定為 1，表示 IDCODE 有效 |
| bits 11:1 | `0x017` | JEDEC manufacturer = **Texas Instruments** |
| bits 27:12 | `0xB99A` | part number = **ICEPick-C / JRC**（router，不是 CPU） |
| bits 31:28 | `0xB` | 此 router 模組的版本 |

低 28 bits `0x0B99A02F` 與 OpenOCD 的 CC26xx 設定一致；設定檔用
`-ignore-version`，因為 version nibble 會隨晶片/模組版本變動。

**重點：讀到的是 JTAG router（ICEPick-C 的 JRC），不是 Cortex-M3。**
這證明接線、cJTAG 格式切換、check packet 與 TDO 取樣都正確。

### CPU DAP / AP（routing 後）

OScan1 與 OScan2 都各跑一次，結果一致：

| 項目 | 指令 | 實測值 | 意義 |
|---|---|---|---|
| CPU DAP IDCODE | `--cpu-id` | `0x4BA00477` | Cortex-M3 JTAG-DP |
| DP CTRL/STAT | `--dp-status` | `0xF0000000` | CSYSPWRUPACK + CDBGPWRUPACK |
| AP IDR | `--ap-id` | `0x24770011` | Cortex-M3 AHB-AP |

DP CTRL/STAT 是送 `CSYSPWRUPREQ | CDBGPWRUPREQ`（`0x50000000`）後讀回，
代表 debug power domain 與 system power domain 都已 acknowledge。
AP IDR `0x24770011` 則是標準的 ARM AHB-AP 識別值，確認 APACC 路徑也通了。

### AHB-AP / halt / GPIO pulse（routing 後）

| 項目 | 指令 | 實測值 | 意義 |
|---|---|---|---|
| CPUID | `--peek 0xE000ED00` | `0x412FC231` | Cortex-M3 r2p1 |
| ROM table | `--peek 0xE00FF000` | `0xFFF0F003` | SCS entry |
| halt | `--gpio-pulse` | DHCSR `0x03030003` | S_HALT + C_HALT + C_DEBUGEN |
| DIO6 pulse | `--gpio-pulse 6` | DIN high `0x40` / low `0x00` | pad 真的跟著輸出 |
| DIO7 pulse | `--gpio-pulse 7` | DIN high `0x80` / low `0x00` | pad 真的跟著輸出 |

DIN 是在 `IOCFG.IE=1` 時從 pad 讀回；high 時只有對應的 bit 為 1、low 時
為 0，代表 `DOUTSET`/`DOUTCLR` 有實際驅動腳位，不只是寫到暫存器。
pulse 結束後 CLI 會 resume，讀回 DHCSR `0x03050000`（`S_HALT=0`）。
OScan2 也跑過 DIO6，結果與 OScan1 相同。

STM32/其他 Cortex-M 常見的 `DHCSR` halt 值在這裡是 `0x03030003`，而不是
課本上的 `0x00030003`，是因為 bit24/25（`S_RETIRE_ST` / `S_RESET_ST`）
由硬體回報，不代表錯誤。

### 失敗模式對照

- `0x00000000` → TMSC 被 target 拉低，通常是格式/命令視窗不正確。
- `0xffffffff` → target 沒有驅動 TMSC；其中一個已證實的原因是
  explicit check packet 讓 OScan1 總長變成 11（不在 `7 + 3k`）。
- `--cpu-id` 只讀到 `0x00000000` / `0xFFFFFFFF` → ICEPick 沒 routing 成功。
  先確認 CONNECT 有寫入（讀回 `0x09`）、且 router 寫入停在 DRPAUSE；
  target reset 後必須重跑 routing。
- `--cpu-id` 讀到 `0xBB99A02F` → 鏈上只有 JRC，CPU TAP 還沒被接上。
- `--ap-id` 讀到 `0` → 先看 `--dp-status` 的兩個 power ACK 是否為 1；
  沒 power up 時 APACC 不會回應。若 `--dp-status` 出現 `...0020`
  （STICKYERR），先清 STICKYERR；現在的 `dap_power_up()` 會自動清。
- `--peek` 全部回 0、但 DP 正常 → 十之八九是 STICKYERR 卡住 AP。
  重新執行任何會呼叫 `dap_power_up()` 的指令即可清掉。
- 讀 GPIO 得到 0 且 `--dp-status` 變 `0xF0000020` → PERIPH power domain
  或 GPIO clock 沒開；`--gpio-pulse` 會自動處理，單純 `--peek` 不會。

---

## 8. 已知限制

- **通用燒錄只支援 `.bin` / Intel HEX**：ELF 要先
  `arm-none-eabi-objcopy -O ihex`；沒有 sector 備份、不會燒完自動 reset
  重連；最後含 CCFG 的 sector 預設拒絕，`--flash-allow-ccfg` 也不提供
  備份。GDB 的 `load` 仍只能寫 GPRAM/SRAM，不能寫 flash/ROM。
- **GDB 斷點只涵蓋 `0–0x1FFFFFFF`**：FPB rev0 不支援 SRAM 位址中斷，
  `0x20000000` 以上的 `Z0/Z1` 會被拒絕（回 `E01`）。
- **批次記憶體存取走 `B`，單字走 `Q` 組合命令**：`mem_read_block` /
  `mem_write_block` 把 TAR 寫入、DRW 讀寫與 flush 打包成一次 USB 往返
  （每次最多 256 packets，並在 1 KiB 邊界切開），實測約 0.27 ms/word。
  單一 `mem_read32` / `mem_write32` 則把整個交易（IR scan 加上 TAR 寫入、
  discard 讀、資料讀等多個 APACC packet）合併成**一個 `Q`**，且不再重寫
  未變更的 DP SELECT / AP CSW：一次讀寫只需 **1 條 USB 命令**，健康
  target 實測 **約 1.3 ms/read、1.3 ms/write**（強制重寫 SELECT/CSW 時
  2.856 ms）。`run_sram_bin` 仍刻意逐 word 寫入以求跨裝置穩定。
- **GPIO pulse 的腳位是暫定值**：目前用 CC2640R2 LaunchPad 的 DIO6 / DIO7
  （LED）驗證，`DIN` 讀回有跟隨輸出；若 target 不是 LaunchPad，請依實際
  板子改 `--gpio-pulse` 的 DIO 編號。
- **DPIDR 讀回 0**：此 CC2640R2L 的 DPIDR（DPACC A=0）讀回 `0x00000000`；
  但 AP IDR 正常，DP/AP 存取不受影響。實際 DPIDR 型號待查。
- **explicit check packet 會破壞 OScan1**：實測總長 11 不在 `7 + 3k` 上。
  預設只靠 `tap7_command` 自動補的 check packet；`--explicit-check` 僅供
  診斷，不要放進正常流程。
- **Escape 與 speed**：reset escape 的 TMSC 邊緣間隔固定 5 µs；`K` 用
  `busy_wait_at_least_cycles` 換算，實際 TCKC 會比設定值慢一些，需要精確
  頻率時用邏輯分析儀校正。
- **Reset 後 routing 會失效**：ICEPick 一旦進入 RESET 就停止把 CPU TAP 接在
  鏈上。這不是「同一個 session 不能重連」，而是 reset 之後必須重跑
  bring-up + routing；`--cpu-id` / `--dp-status` / `--ap-id` 已自動處理。
- **只有 2-wire**：4-wire JTAG（JScan0 有 TDI/TDO）刻意沒有實作。

---

## 9. 專案結構

```text
firmware/                  Pico RP2040 韌體（cJTAG timing engine）
  main.c                   啟動入口（stdio / cjtag_init / cli_run）
  cli.c / cli.h            USB CDC 命令解析與命令迴圈
  cjtag.c / cjtag.h        GPIO timing、TCKC/TMSC 驅動、scan packet（單次與 batch）
  tap.c / tap.h            IEEE 1149.1 TAP 狀態機

cjtagctl/              Host 端 programmer（Python package）
  __main__.py              入口：python -m cjtagctl
  cli.py                   命令列介面
  link.py                  USB CDC 連結、批次（B）與組合（Q）命令
  tap.py / bits.py         TAP controller（含 script() / drscan_batch()）/ bit packing
  bringup.py / route.py    CC26x0 bring-up、ICEPick routing、AP scan 腳本
  mem.py / core.py         AHB-AP 記憶體（單字 Q、block B）/ Cortex-M debug
  gpio.py / sram.py        PRCM/GPIO、SRAM 測試程式
  image.py / flash.py      image 解析與 flash 擦寫/驗證
  gdb_server.py / gdb_*.py GDB RSP server（python -m cjtagctl.gdb_server）

tests/                     驗證腳本
  test_offline.py          不需要硬體的 cJTAG 測試
  test_image.py            不需要硬體的 image/sector/chunking 測試
  test_gdb_server.py       不需要硬體的 GDB RSP / FPB / 寫入權限測試
  test_*_hw.py             需要硬體的整合/驗收測試

examples/                  CC2640 target 端 C 範例
  led_blink.c              DIO3 紅燈呼吸 + DIO4 藍燈 1Hz（C 原始碼）
  README.md                建置與執行說明

tests/hw/fixtures/        硬體測試用 target-side fixture（如 GPRAM DIO 1Hz）
  gpram_dio_1hz.c          GPRAM 測試程式：SysTick + 全 DIO 1 Hz
  gpram.ld / Makefile      連結腳本與建置
docs/                      架構與協定參考文件
  architecture.md           模組分層、依賴方向與新功能放置規則
  performance-roadmap.md    效能基線、前後實測與待辦改善方向
```

模組依賴方向、facade 規則與「新功能該放哪一層」請看
`docs/architecture.md`；效能基線、前後實測與待辦改善方向請看
`docs/performance-roadmap.md`。

離線測試（不需要 Pico 或 target）：

```sh
python3 cjtagctl/test_offline.py
python3 cjtagctl/test_image.py
python3 cjtagctl/test_gdb_server.py
```

`test_offline.py` 檢查 TAP 轉移表（C 與 Python 兩份必須一致）、check packet 位元樣式、
TAP.7 control level / command 的路徑長度、bring-up 的命令順序與 check
packet 的送出時機，以及 ICEPick router 編碼、routing 掃描順序、CPU IR
10-bit 與 DAP 36-bit 掃描寬度、AHB-AP CSW/TAR/DRW 封包、DP STICKYERR
清除，還有 PERIPH domain / GPIO clock 的開啟順序。另外用 `FakeLink` 在
100、250、500、1000、2000、5000 kHz 檢查 `set_speed` 的時機（必須在
reset escape 之前）與 settle clock 數（含 4096 上限）。`test_gdb_server.py`
檢查 RSP 封包組裝、`target.xml`、FPB comparator 編碼（含 rev0 的 REPLACE
半字）、單步暫停/還原與 resume 判定，以及 GPRAM/flash/ROM 的寫入權限
（GPRAM 可寫、跨越 `0x11002000` 邊界與 flash/ROM 一律拒絕）。
`test_image.py` 檢查 Intel HEX 的資料/延伸位址/EOF record、相鄰與重疊
segment 合併、CCFG 與 flash 邊界、sector 選擇、`0xFF` 對齊補值、chunk
切分不跨 sector，以及 SRAM stub 與參數/緩衝區不重疊。

---

## 10. 參考

- OpenOCD Gerrit topic `cJTAG`：patch [10149](https://review.openocd.org/c/openocd/+/10149)、
  [10151](https://review.openocd.org/c/openocd/+/10151)、
  [10172](https://review.openocd.org/c/openocd/+/10172)、
  [10218](https://review.openocd.org/c/openocd/+/10218)、
  [10276](https://review.openocd.org/c/openocd/+/10276)
- [SEGGER J-Link cJTAG specifics](https://kb.segger.com/J-Link_cJTAG_specifics)
- IEEE 1149.7-2009
- [TI SWRA640](https://www.ti.com/lit/swra640)（CC13xx/CC26xx 硬體設計）
- [Heltec Vision Master E290 官方文件](https://github.com/HelTecAutomation/HeltecWiKi/blob/master/docs/devices/open-source-hardware/esp32-series/vision-master/vison-master-e290/vison-master-e290.mdx)
- [DEPG0290BNS800F6 面板 datasheet](https://resource.heltec.cn/download/HT-VME290/DEPG0290BNS800F6_V2.1.pdf)
- [HT-VME290 E-ink 訊號 GPIO 參考實作](https://github.com/y-dejong/epaper-server-monitor/blob/main/subscriber/subscriber_esp32/main/eink.cpp)
- [BLOZI Endor 2.13 實機硬體與 FPC 腳位記錄](https://github.com/HapCoderWei/hink-epaper/blob/1481251fec50938e67c6f89ae903c1d1e18563b2/docs/HARDWARE.md)
- [BLOZI Endor 實物照片與型號辨識](https://github.com/HapCoderWei/hink-epaper/blob/1481251fec50938e67c6f89ae903c1d1e18563b2/site/firmware.html)

---

## 11. 授權

本專案採 [MIT 授權](../LICENSE)，© 2026 iitzex。範圍與例外：

- 程式碼（`firmware/`、`cjtagctl/`、`examples/`、`tests/`、`tools/`）與 `docs/` 文件皆在 MIT 之下。
- 文件引用的廠商資料（TI / SimpleLink / CC2640、Pico SDK、OpenOCD、SEGGER、XDS110）仍屬各自授權；本專案只整理公開的暫存器與時序資訊，未重製廠商原始碼。
- `docs/epd1.webp`～`epd3.webp` 是 2.9 吋電子紙模組的商品照片（取自賣場頁面），僅作硬體參考，**不在** MIT 授權範圍內。
