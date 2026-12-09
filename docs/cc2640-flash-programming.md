# CC2640 系列 Flash 燒錄方法

本文件整理 CC2640 / CC2640R2F / CC2640R2L 內部 flash 的燒錄方式，涵蓋：

- 晶片端 flash 結構與共同限制
- 透過 cJTAG/JTAG + SRAM stub 燒錄（`cjtagctl` 現行做法）
- ROM serial bootloader（UART / SPI）
- TI 工具（CCS / UniFlash / Flash Programmer 2）
- WUC TAP chip erase（解鎖用）
- 為何不建議直接操作 FMC/FSM

- 整理日期：2026-12-05
- 主要驗證晶片：CC2640R2L（`cjtagctl` 實測）
- 規格來源：SWCU117I Chapter 5 / 7 / 8 / 9、SWRS250A、CC26xx DriverLib
- 相關文件：`docs/cc2640-cjtag-reference.md`、`docs/jtag-primer.md`

> 結論一樣分「已證實 / 推測 / 爭議」，來源連結見文末。

---

## 0. 摘要

1. CC2640 系列有 **128 KB 內部 flash**，切成 **32 個 4 KB sector**。
2. flash **不能**像 RAM 一樣用 AHB-AP 直接寫；一定要透過 flash controller
   或 TI 提供的 ROM API。
3. erase/program 期間 **CPU 不能從 flash 取指令**，所以燒錄程式必須在
   **ROM 或 SRAM** 執行。這也是所有 debugger 燒錄法的共同原理：
   先把一小段 stub 放進 SRAM，再讓 CPU 去呼叫 ROM API。
4. 實務上有三條路：
   - **A. debug probe + SRAM stub**（本專案 `--flash-test` / `--flash-write`，以及 `--sram-bin` 載入 SRAM 執行）
   - **B. ROM serial bootloader**（UART0 / SSI0，不需 debug 接頭）
   - **C. TI 工具**（CCS / UniFlash / Flash Programmer 2 + XDS110）
5. 另外有一條 **D. WUC TAP chip erase**，用來解鎖或復活被 CCFG 鎖住的晶片。
6. 直接操作 FMC/FSM 暫存器沒有公開的完整序列，TRM 明文要求使用 TI API。

---

## 1. 晶片端共同前提

| 項目 | 內容 |
|---|---|
| 容量 | CC2640 / CC2640R2F / CC2640R2L 都是 **128 KB** |
| 組織 | **32 個 4 KB sector**，`0x00000000–0x0001FFFF` |
| CCFG | 最後一個 sector `0x1F000–0x1FFFF`，內含量產設定與 TAP/DAP 鎖 |
| 寫入單位 | 硬體以 **64-bit word** 為單位，只能把 1 改成 0 |
| 擦除 | 一次 4 KB，擦完全部變 1 |
| 時鐘 | flash 由 **48 MHz** 系統時鐘驅動 |
| 執行位置 | erase/program 期間不能從 flash 執行，**API 必須在 ROM 或 SRAM 跑** |
| 資料緩衝 | `FlashProgram()` 的來源指標**不能指向 flash** |
| 中斷 | 呼叫 API 前必須關掉中斷，避免中斷期間讀 flash |
| 保護 | FCFG1 / CCFG 的 write-protect；CCFG 可永久關掉 TAP/DAP |

TRM 7.5.2 原文：

> Memory programming is done using TI provided API. When calling the API
> functions, all interrupts should be disabled to prevent any attempts to
> read the FLASH during the execution of these functions.

DriverLib 對 `FlashProgram()` 的補充：

- 只能從 ROM 或 SRAM 執行。
- `pui8DataBuffer` 不能指向 flash。
- 程式規則是「新資料 AND 舊資料」，所以 0 不能再變回 1。
- 若寫入 top sector，`FlashSectorErase()` 會把 CCFG 恢復成 TI 出廠值。

### 1.1 CCFG 相關保護

| 欄位 | 位置 | 作用 |
|---|---|---|
| `CCFG_TAP_DAP_0` | `0xFE4` | CPU_DAP / PRCM_TAP / TEST_TAP enable |
| `CCFG_TAP_DAP_1` | `0xFE8` | PBIST2 / PBIST1 / WUC TAP enable |
| `BL_CONFIG` | `0xFD8` | bootloader 與 backdoor 設定 |
| `ERASE_CONF` | `0xFDC` | chip erase / bank erase 是否允許 |
| `CCFG_PROT_n` | top sector | CCFG 本身的寫入/擦除保護 |

量產鎖定時，TI 建議把 `TAP_DAP_0` 的三個 enable 設 0、
`TAP_DAP_1 = 0xFF000000`、關 bootloader、清 `IMAGE_VALID`。
被鎖的晶片仍然讀得到 ICEPick IDCODE，但 CPU TAP 不會出現在掃描鏈上。

---

## 2. 方法 A：cJTAG/JTAG + SRAM stub

這是 `cjtagctl` 目前 `--flash-test` 的原理，也是 TI 燒錄工具的基本做法。

### 2.1 前置：把 CPU TAP 接上

```text
cJTAG bring-up（escape → OScan1/OScan2）
  → ICEPick CONNECT (IR=0x07, DR=0x89)
  → ROUTER 寫 SDTR：0x110048 → 0x112048 → 0x112148
  → ICEPick 回 BYPASS，打 10 clocks 讓 SelectTAP 生效
  → DAP power-up（CTRL/STAT = 0xF0000000）
  → PRCM 打開 CPU / PERIPH power domain 與 GPIO clock
```

這一段就是 README 的 `--cpu-id` / `--dp-status` 已經在做的事。
詳細的 ICEPick routing 見 `docs/cc2640-cjtag-reference.md` 第 2.8 節。

### 2.2 開始前檢查

`flash_test()` 會先做三項確認：

1. **sector 數**

   ```text
   讀 0x4003002C（FLASH_SIZE）== 32
   ```

   TRM 把這個暫存器標成「Internal，只能透過 TI API」，但實測可讀；
   數字不對就拒絕擦除。

2. **ROM API 指標**

   ```text
   0x100002B4 → FlashSectorErase
   0x100002B8 → FlashProgram
   ```

   檢查 bit 0 = 1（Thumb）且位址落在 `0x10000000–0x1001FFFF`。
   對照 DriverLib：這正好是 `ROM_FLASHTABLE[5]` 與 `[6]`。

3. **備份狀態**

   - r0–r15、xPSR
   - SysTick、MPU、NVIC enable 狀態
   - 會用到的 SRAM 範圍

### 2.3 SRAM 佈局

| 位址 | 用途 |
|---|---|
| `0x20000000` | stub 程式碼（Thumb） |
| `0x20000080` | erase 回傳值 |
| `0x20000084` | program 回傳值 |
| `0x20000088` | 完成旗標（`0xC0DEF1A5` / `0xDEADF1A5`） |
| `0x20000100` | 要寫入的資料緩衝區 |
| `0x20005000` | stack top（20 KB SRAM 頂端） |

### 2.4 Stub 做什麼

```c
status = FlashSectorErase(0x1E000);
if (status != 0) goto failed;

status = FlashProgram(buffer /* 0x20000100 */,
                      0x1E000,
                      64);
if (status != 0) goto failed;

done = 0xC0DEF1A5;
while (1) {}
```

重點：

- 位址 `0x1E000` 是**倒數第二個 sector**，刻意避開 `0x1F000` 的 CCFG。
- 一次只擦 4 KB、寫 64 bytes。
- 回傳值 0 代表成功（DriverLib `FAPI_STATUS_SUCCESS`）。

對應的組語在 `cjtagctl/flash_test.S`，主機端的字組在
`python3 -m cjtagctl` 的 `FLASH_TEST_PROG_WORDS`。

### 2.5 Host 端流程

```text
1. 備份 CPU/SRAM 狀態
2. 關 SysTick、MPU、所有 NVIC 中斷
3. 把 stub、測試資料寫進 SRAM
4. SP = 0x20005000
   PC = 0x20000001（Thumb）
   xPSR = 0x01000000
5. resume CPU
6. 透過 AHB-AP 輪詢 0x20000088
7. 看到 magic → halt CPU
8. 讀回 0x1E000 的 64 bytes 比對
9. 還原 SRAM、SysTick、MPU、NVIC、CPU 暫存器
```

實際輸出格式：

```text
Flash test at 0x0001e000 finished in 123 ms
             erase status=0x00000000 program status=0x00000000
             readback=MATCH
             CPU left halted; power-cycle target before normal use
```

可重複執行的硬體測試是 `tests/hw/test_flash_hw.py`：它每次產生不同的 64-byte
pattern（可用 `--seed` 固定），擦除 `0x1E000`、透過 ROM API 寫入、再由
AHB-AP 讀回逐字比對，輸出 `PASS`/`FAIL` 與計時；exit code 0/1 方便接 CI 或
腳本。實測 erase+program 約 45 ms。

### 2.6 這個方法的限制

- **只擦固定一個 sector**，不是通用燒錄器：不解析 HEX/ELF、不備份整顆 image。
- 擦除會破壞該 sector 原本的程式，測試後要 power-cycle。
- 完成後 **CPU 刻意保持 halted**，因為被擦掉的 sector 可能包含正在執行的程式。
- 沒有處理 watchdog；若應用程式已啟動 watchdog，長時間 erase 可能被重置。
- 每次記憶體存取都是一次 JTAG scan，燒完整 128 KB 會很慢。
- 失敗（timeout）時不還原 SRAM/暫存器，保留現場供除錯。

### 2.7 要變成通用燒錄還缺什麼

1. 解析 `.hex` / `.elf` / `.bin`，算出要寫的位址與長度。
2. 只擦「有被寫到的 sector」，不要整顆 erase。
3. 把資料分批放進 SRAM buffer，逐批呼叫 `FlashProgram`。
4. 寫完用 `CRC32` 或讀回比對。
5. 最後才寫 CCFG（而且要可選擇保留原值）。
6. 關 watchdog、關中斷、處理 reset 後重跑 routing。
7. 可考慮讓 Pico 韌體支援大量資料 streaming，減少 USB 往返。

---

## 3. 方法 B：ROM serial bootloader（UART / SPI）

這是**不用 debug 接頭**的燒錄方式，適合量產或韌體更新。

### 3.1 何時會進 bootloader

TRM 7.7：

- flash 裡**沒有有效 image** 時自動進入。
- 或 CCFG 的 **GPIO backdoor** 被觸發。
- bootloader **不能被應用程式直接呼叫**。

CCFG `BL_CONFIG`（offset `0xFD8`，reset `0xC5FFFFFF`）：

| 欄位 | Reset | 意義 |
|---|---:|---|
| `BOOTLOADER_ENABLE` | `0xC5` | 啟用 bootloader |
| `BL_ENABLE` | `0xFF` | backdoor 停用 |
| `BL_PIN_NUMBER` | `0xFF` | backdoor 腳位 |
| `BL_LEVEL` | `1` | 高電位觸發 |

也就是說：**出廠預設 bootloader 是開的，但 backdoor 是關的**。
要強制進入，必須：

- 把 `BL_ENABLE` 設成 `0xC5`，並指定 `BL_PIN_NUMBER` / `BL_LEVEL`；或
- 讓 flash 沒有有效 image；或
- 先用 debug 介面 mass erase。

### 3.2 接腳（固定，不可重映射）

| 訊號 | RGZ 7×7 | RHB 5×5 | RSM 4×4 | YFV |
|---|---|---|---|---|
| UART0 RX | DIO2 | DIO1 | DIO1 | DIO1 |
| UART0 TX | DIO3 | DIO0 | DIO2 | DIO0 |
| SSI0 CLK | DIO10 | DIO10 | DIO8 | DIO10 |
| SSI0 FSS | DIO11 | DIO9 | DIO7 | DIO9 |
| SSI0 RX | DIO9 | DIO11 | DIO9 | DIO11 |
| SSI0 TX | DIO8 | DIO12 | DIO0 | DIO12 |

### 3.3 介面參數

**UART**

- 2 根線：TX / RX
- 8 data bits、no parity、1 stop
- 自動偵測 baud rate
- 同步方式：host 先送 **`0x55 0x55`**，成功會回 **`0x00 0xCC`**
- 最高 **1.6 Mbaud**（受自動偵測限制；模組時鐘至少 16 倍）

**SSI**

- 4 根線：CLK / FSS / RX / TX
- Motorola 格式，**SPH=1、SPO=1**
- 最高 **4 MHz**
- 第一個 byte 期間 target 還不會驅動 TX，master 要留一點延遲

### 3.4 封包格式

```text
[size][checksum][command + parameters...]
```

- `size` = data 長度 + 2
- `checksum` = data bytes 的總和取低 8 bits
- 回應：`0xCC` = ACK、`0x33` = NAK

### 3.5 支援的命令

| 命令 | 值 | 用途 |
|---|---:|---|
| `COMMAND_PING` | `0x20` | 確認通訊 |
| `COMMAND_DOWNLOAD` | `0x21` | 指定 flash 位址與總長度 |
| `COMMAND_GET_STATUS` | `0x23` | 查上一筆命令結果 |
| `COMMAND_SEND_DATA` | `0x24` | 寫入 flash（1–252 bytes） |
| `COMMAND_RESET` | `0x25` | 系統重置，開始跑新 image |
| `COMMAND_SECTOR_ERASE` | `0x26` | 擦一個 4 KB sector |
| `COMMAND_CRC32` | `0x27` | 算 CRC32 |
| `COMMAND_GET_CHIP_ID` | `0x28` | 讀 UserID |
| `COMMAND_MEMORY_READ` | `0x2A` | 讀記憶體 |
| `COMMAND_MEMORY_WRITE` | `0x2B` | 寫記憶體（**不能寫 flash**） |
| `COMMAND_BANK_ERASE` | `0x2C` | 擦所有可擦 sector |
| `COMMAND_SET_CCFG` | `0x2D` | 寫 CCFG 欄位 |

狀態值（`COMMAND_GET_STATUS`）：

| 值 | 意義 |
|---|---|
| `0x40` | 成功 |
| `0x41` | 未知命令 |
| `0x42` | 命令格式錯誤 |
| `0x43` | 位址錯誤 |
| `0x44` | flash erase/program 失敗 |

### 3.6 典型燒錄流程

```text
1. 送 0x55 0x55 → 等 0x00 0xCC
2. PING
3. GET_CHIP_ID
4. 對每個要用的 sector 送 SECTOR_ERASE
   （或直接 BANK_ERASE 全部）
5. DOWNLOAD(起始位址, 總長度)
6. 連續送 SEND_DATA，每包最多 252 bytes
   每包後用 GET_STATUS 確認
7. 全部送完 → CRC32 驗證
8. RESET
```

注意：

- **擦除和寫入是分開的**，不會自動 erase。
- 擦到 top sector（`0x1F000`）會把 CCFG 恢復成 TI 出廠值。
- `COMMAND_MEMORY_WRITE` 不能寫 flash，只能寫 RAM/週邊。
- 如果 CCFG 的 `BOOTLOADER_ENABLE` 不是 `0xC5`，bootloader 完全不會執行。
- `COMMAND_SECTOR_ERASE` 只擦「沒有被 FCFG1/CCFG 保護」的 sector。

---

## 4. 方法 C：TI 工具（CCS / UniFlash / Flash Programmer 2）

一般使用者最常走的路：

1. XDS110 接到 target 的 **TCKC / TMSC / GND**（2-pin cJTAG）。
2. CCS 的 target configuration 選：
   - Connection：Texas Instruments XDS110
   - Device：CC2640R2L / CC2640R2F
   - Interface：**2-pin cJTAG**
   - Target Scan Format：**OScan1** 或 **OScan2**
3. 載入 `.out` / `.hex` / `.bin`，按 Load / Program。
4. 被鎖住的晶片可用工具的 **Mass Erase**。

內部分工上，這些工具也是「載入 flash algorithm 到 target SRAM →
呼叫 ROM API」，跟方法 A 的原理相同（**推測**，但與 TI flash kernel 的
公開行為一致）。

若你用 LaunchPad：XDS110 本來就接在 target 上，直接用即可。
若你要改用 Pico：必須先斷開 XDS110 與 target 的隔離 jumper，
否則兩邊會互相驅動 TMSC。

---

## 5. 方法 D：用 WUC TAP 做 chip erase（解鎖用）

如果 CCFG 把 CPU DAP 關掉、或 image 壞掉，仍可透過 **AON WUC TAP**
要求整顆 erase。

WUC TAP 在 ICEPick 的 **test bank 5**（本專案 `--tap-port 21`）：

```text
IR = 0x01
DR = 8 bits
  bit 1 = CHIP_ERASE_REQ
  bit 5 = MCU_VD_RESET_REQ
```

順序是「先設 bit 1，再設 bit 5」，之後 MCU VD reset，
boot ROM 就會執行 chip erase。

前提：

- CCFG `ERASE_CONF.CHIP_ERASE_DIS_N` 必須是 `1`（reset 值就是 1）。
- 成功後 flash 回到 TI 出廠狀態，CCFG 也一起恢復。
- 如果 `CHIP_ERASE_DIS_N = 0`，這條路也被關掉，就只能靠 TI 的
  factory analysis。

WUC TAP 的其他指令（Table 5-23）：

| 功能 | IR | DR bit |
|---|---:|---|
| `CHIP_ERASE_REQ` | `0x01` | bit 1 |
| `MCU_VD_RESET_REQ` | `0x01` | bit 5 |
| `SHUTDOWN_W_JTAG` | `0x01` | bit 6 |
| `SYS_RESET_REQ` | `0x01` | bit 7 |

---

## 6. 為什麼不直接寫 FMC/FSM 暫存器

TRM 有列出 flash controller 的暫存器，例如：

| 暫存器 | 位址（FLASH base `0x40030000`） |
|---|---|
| `FADDR` | `0x40032110` |
| `FWPWRITE0–7` | `0x40032120–0x4003213C` |
| `FSM_CMD` | `0x4003220C` |
| `FSM_EXECUTE` | `0x400322B4` |
| `FMSTAT` | `0x40032054` |

但 TRM 對大多數欄位都寫
**「Internal. Only to be used through TI provided API.」**，
也沒有公開 erase/program 的完整狀態機序列（trim 值、電壓、時序、poll 條件）。

所以：

- **已證實**：TI 要求用 ROM API。
- **推測**：理論上可以自己照 FSM 序列做，但沒有公開文件，風險高。
- **不建議**：直接碰 FMC/FSM。

---

## 7. 四種方法比較

| 方法 | 需要什麼 | 適合 | 優點 | 缺點 |
|---|---|---|---|---|
| A. cJTAG + SRAM stub | debug 接頭 | 開發、自製探針 | 可完全控制、可讀回驗證 | 要自己寫演算法 |
| B. ROM bootloader | UART 或 SPI | 量產、現場更新 | 不需 debug 接頭、協定簡單 | 接腳固定、要先 erase |
| C. CCS / UniFlash | XDS110 | 一般使用 | 最省事 | 依賴 TI 工具 |
| D. WUC TAP chip erase | debug 接頭 | 解鎖、復活 | 可清掉 CCFG 鎖 | 整顆 erase、不能只擦一區 |

---

## 8. `cjtagctl` 的實作狀態

`--flash-test` 是最小可行驗證；`--flash-write` 已把通用 image 燒錄補上：

1. **image 解析**（已實作）：`cjtagctl/image.py` 支援 raw `.bin`
   （位址由 `--flash-base` 指定）與 Intel HEX（record type 00/01/02/04；
   03/05 的 entry point 忽略），會驗證 checksum、合併相鄰/重疊 segment
   （重疊資料不一致視為錯誤）。ELF 需先用
   `arm-none-eabi-objcopy -O ihex` 轉檔。
2. **erase 範圍最佳化**（已實作）：只擦 image 實際碰到的 4 KiB sector，
   預設拒絕任何觸碰最後一個 sector `0x1F000`（CCFG 在 `0x1F800`）的
   image；`--flash-allow-ccfg` 可明確解除，但沒有備份。
3. **分批寫入**（已實作）：SRAM staging buffer 1 KiB，segment 頭尾補
   `0xFF` 對齊到 32-bit（`FlashProgram()` 要求 4-byte 對齊、count 為 4
   的倍數），chunk 不跨 sector；每次呼叫前把參數寫到 `0x20000090` 的
   worker 參數區，同一份 SRAM stub 可重複使用。
4. **驗證**（已實作）：寫完後經 AHB-AP 逐 byte 讀回比對；未採用 ROM
   CRC32，因為讀回同時也驗證了匯流排路徑。
5. **watchdog**：尚未處理。
6. **reset 後重連**：尚未實作；燒完 CPU 保持 halted。
7. **可選 mass erase**：保留給 WUC TAP，不預設開。

後續若要實用化，優先處理的是 flash stub 與 erase 時間：批次讀寫已改走
韌體 `B` 命令，實測約 **0.27 ms/word**，128 KiB 映像單趟約 9 秒、寫入＋
讀回約 20 秒（依量測外推），批次掃描與 USB 往返不再是主要成本。實際
per-phase 組成仍待拆開量測，見 `docs/performance-roadmap.md` §9。

---

## 9. 三層結論

### 9.1 已證實

- CC2640 系列是 128 KB flash、32 × 4 KB sector、CCFG 在 `0x1F000`。
- erase/program 必須用 TI 提供的 API，且必須在 ROM/SRAM 執行、關中斷。
- `FlashSectorErase()` / `FlashProgram()` 在 CC2640R2 的 ROM 指標是
  `0x100002B4` / `0x100002B8`。
- ROM bootloader 支援 UART0 與 SSI0，接腳固定，命令與封包格式如
  TRM Chapter 8。
- CCFG `BL_CONFIG`、`ERASE_CONF`、`TAP_DAP_0/1` 可以關掉
  bootloader / TAP / chip erase。
- WUC TAP 可用 `IR=0x01`、DR bit1 + bit5 要求 chip erase。

### 9.2 推測

- CCS / UniFlash / Flash Programmer 2 內部也是把 flash algorithm 載到
  SRAM，再呼叫 ROM API。
- `0x100002B4/B8` 對應 `ROM_FLASHTABLE[5]/[6]`（由 DriverLib 原始碼與
  實測結果比對而得；TRM 沒有直接列這個位址）。
- `FLASH_SIZE`（`0x4003002C`）雖然被 TRM 標成 internal，但實際可讀，
  數值代表 sector 數。

### 9.3 爭議 / 尚未確認

- 直接操作 FMC/FSM 的完整序列沒有公開文件，網路上也找不到可靠實作。
- ROM API 對「非 4-byte 對齊」或「少於 8 bytes」的最後一個 word 如何處理，
  TI 文件沒有明講；本專案的作法是先 erase touched sector，再把 segment
  頭尾補 `0xFF` 對齊成 4-byte 倍數，避開這個不確定性。
- XDS110 內部的 `CJTAG_CONNECT` 格式值（1/7/8）不是 TI 公開規格，
  是由 USB 封包觀察而來。
- 燒錄速度上限沒有官方數據；目前只有各家工具的實測值。

---

## 10. 來源

### TI 官方

- TRM SWCU117I（Chapter 5 JTAG、Chapter 7 Flash、Chapter 8 Bootloader、
  Chapter 9 CCFG）：<https://www.ti.com/lit/pdf/swcu117>
- CC2640R2L datasheet SWRS250A（128 KB flash、2-pin cJTAG）：
  <https://www.ti.com/lit/pdf/swrs250>
- CC2640 datasheet SWRS176B：<https://www.ti.com/lit/pdf/swrs176>
- CC2640R2F datasheet SWRS204C：<https://www.ti.com/lit/pdf/swrs204>
- CC2538/CC13xx/CC26xx Serial Bootloader App Note SWRA466：
  <https://www.ti.com/lit/pdf/swra466>
- XDS110 Debug Probe User's Guide SPRUI94：
  <https://www.ti.com/lit/pdf/sprui94>
- CCS User's Guide（XDS110 進階設定）：
  <https://software-dl.ti.com/ccs/esd/documents/users_guide/ccs_debug-main.html>

### DriverLib

- CC26xx DriverLib Flash API（`FlashSectorErase` / `FlashProgram`）：
  <https://downloads.ti.com/dsps/dsps_public_sw/sdo_sb/targetcontent/tirtos/2_14_03_28/exports/tirtos_full_2_14_03_28/products/cc26xxware_2_22_00_16101/doc/driverlib/group__flash__api.html>
- CC26xx DriverLib `flash.c` 原始碼：
  <https://downloads.ti.com/dsps/dsps_public_sw/sdo_sb/targetcontent/tirtos/2_14_03_28/exports/tirtos_full_2_14_03_28/products/cc26xxware_2_22_00_16101/doc/driverlib/flash_8c_source.html>
- CC26xx DriverLib `rom.h`：
  <https://downloads.ti.com/dsps/dsps_public_sw/sdo_sb/targetcontent/tirtos/2_14_03_28/exports/tirtos_full_2_14_03_28/products/cc26xxware_2_22_00_16101/doc/driverlib/rom_8h_source.html>

### 本專案

- `python3 -m cjtagctl`：`flash_test()`、`FLASH_TEST_*` 常數
- `cjtagctl/flash_test.S`：SRAM stub
- `tests/hw/test_flash_hw.py`：可重複執行的硬體 flash 擦寫/讀回測試
- `README.md`：`--flash-test` 使用方式與已知限制
- `docs/cc2640-cjtag-reference.md`：cJTAG 規格與 ICEPick routing
- `docs/jtag-primer.md`：TAP / IR / DR 基本觀念
