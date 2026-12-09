# cjtagctl 模組架構

本文件說明 `cjtagctl` 的韌體 / host / GDB server 分層、模組依賴方向、
主要資料流與擴充位置。目標是讓「要改一個功能時該動哪個檔案」不需要重新
讀完整份程式。

- 整理日期：2026-12-08
- 基準：2026-12-08 工作樹，韌體 `0.3.0`（`B`/`D` 批次、`Q` 組合命令、
  SELECT/CSW cache、USB I/O 緩衝、二進位 bulk `b`/`d`）；最後 commit 為
  `259bdcf`，工作樹另含 TCKC 上限 10000 kHz 與二進位協定（本文件已同步）
- 相關文件：`README.md`、`docs/cc2640-cjtag-reference.md`、
  `docs/cc2640-flash-programming.md`、`docs/performance-roadmap.md`、
  `docs/jtag-primer.md`

> 文中「已證實」表示在本專案的 CC2640R2L 實機或離線測試重現過；
> 其他為程式結構推論。

---

## 1. 分層總覽

```text
┌──────────────────────────────────────────────────────────────┐
│ 使用者介面                                                   │
│   python3 -m cjtagctl      CLI：bring-up / route /           │
│                            peek / sram-bin / flash /         │
│                            SRAM / GPIO                       │
│   python3 -m cjtagctl.gdb_server  GDB RSP server（TCP 3333） │
└───────────────┬──────────────────────────────┬───────────────┘
                │                              │
┌───────────────▼──────────────┐  ┌────────────▼───────────────┐
│ cjtagctl/*（硬體操作）       │  │ gdb_*（除錯協定）          │
│  bits → link → tap           │  │  rsp / fpb / memory        │
│  bringup → route → mem       │  │  target / session / cli    │
│  core / gpio / sram / flash  │  │                            │
└───────────────┬──────────────┘  └────────────┬───────────────┘
                │                              │
                └──────────────┬───────────────┘
                               │ USB CDC（文字命令）
┌──────────────────────────────▼───────────────────────────────┐
│ 韌體 firmware/：GPIO 時序與 scan framing                     │
│   main.c  啟動              cli.c  命令解析                  │
│   cjtag.c  cycle / escape / scan    tap.c  TAP 狀態機        │
└──────────────────────────────┬───────────────────────────────┘
                               │ TCKC / TMSC
                        ┌──────▼──────┐
                        │ CC2640R2L   │
                        └─────────────┘
```

**邊界原則**

- 韌體不知道 TAP.7、ICEPick、DAP、flash。它只會「送幾個 TCKC、在某個
  pin 上放值、把 TDO 取回來」，以及依 host 給的等寬批次（`B`）或
  `M`/`S` 列表（`Q`）重複執行。
- TAP / TAP.7 / ICEPick / DAP / AP / core / flash 的語意全部在 Python host。
- GDB server 不重新實作硬體操作，只透過 `cjtagctl` facade（`import cjtagctl as cjtag`）呼叫。

---

## 2. 模組職責

### 2.1 韌體（`firmware/`）

| 檔案 | 職責 |
|---|---|
| `firmware/main.c` | 啟動順序：`stdio_init_all` → `cjtag_init` → `cli_run` |
| `firmware/cli.c` | USB CDC 命令解析（`?`/`P`/`H`/`K`/`E`/`F`/`M`/`X`/`Y`/`S`/`B`/`D`/`Q`/`C`/`R`/`Z`/`V`/`W`/`U` 為文字；`b`/`d` 為 `B`/`D` 的二進位變體，ASCII header + raw payload，banner 以 `bin=1` 標示）。`B` 是 batch scan（多個同寬 DR scan 只付一次 USB 往返）；`Q` 是組合腳本（`M`/`S` 交錯，最多 32 個 op，一次往返回傳串接的 TDO） |
| `firmware/cjtag.c` | GPIO 時序、JScan0/OScan1/OScan2 cycle、escape、單次 `cjtag_scan()` 與批次 `cjtag_scan_batch()` |
| `firmware/tap.c` | IEEE 1149.1 16 狀態轉移表與狀態名稱 |

命令語意只在 `firmware/cli.c` 定義；host 端對應的是 `cjtagctl/link.py` 的
`PicoLink`。兩邊要一起改。

協定上限（`firmware/cli.c`）：單行 8192 bytes、`B` 最多 256 packets、
`Q` 最多 32 個 M/S op。`S`/`B` 的 hex 回覆先在 RAM 組好，再一次寫出。

### 2.2 cjtag 層（硬體到除錯物件）

依賴方向是由下往上；箭頭表示「匯入」。

| 模組 | 職責 | 依賴 |
|---|---|---|
| `cjtagctl/bits.py` | TAP 狀態表、`tms_path()`、位元打包 | 無 |
| `cjtagctl/link.py` | USB CDC 連線、命令送收、`PicoLink`（含整段讀取、`scan_bits_batch()`、`scan_script()`） | bits |
| `cjtagctl/tap.py` | `TapController`、IR/DR scan、`drscan_batch()`、`script()`、TAP.7 command/check packet、DP/AP idempotent cache | bits, link |
| `cjtagctl/bringup.py` | CC26x0 兩線 cJTAG bring-up 序列 | link, tap |
| `cjtagctl/route.py` | ICEPick-C routing、DP/AP 存取、`ap_scan_script()` / `ap_scan_batch()`、`read_ap_idr()` | bringup, link, tap |
| `cjtagctl/mem.py` | AHB-AP CSW/TAR/DRW、單字走 `Q`、block 走 `B` | route, tap |
| `cjtagctl/core.py` | DHCSR、halt/resume/step、DCRSR/DCRDR 暫存器 | mem, tap |
| `cjtagctl/gpio.py` | CC26x0 PRCM / IOC / GPIO，`target_prepare()`、`gpio_pulse()` | mem, route, tap |
| `cjtagctl/sram.py` | SRAM 測試程式、SYSTICK/MPU/NVIC 常數、`sram_run()` | core, gpio, mem, route, tap |
| `cjtagctl/image.py` | image 解析（bin/Intel HEX）、sector/CCFG 規則、word 對齊 chunk | 無 |
| `cjtagctl/flash.py` | flash sector 擦除/寫入/讀回（ROM API stub） | core, gpio, image, mem, route, sram, tap |
| `cjtagctl/sram_bin.py` | 任意 raw `.bin` 載入 SRAM 並執行（不還原 target） | core, gpio, mem, route, sram |
| `cjtagctl/cli.py` | `argparse` 與 `main()`（`python -m cjtagctl`） | 上述全部 |

`cjtagctl/mem.py` 直接匯入 `cjtagctl.route` 的 `_ap_read_request` /
`_ap_write_request`、`ap_scan_script()`、`ap_scan_batch()`、`select_ap()` 與
`write_ap_csw()`，是刻意的：AP 封包格式與 `Q`/`B` 腳本組裝屬於 route 層，
mem 層只負責「把位址與資料組成 CSW/TAR/DRW 序列」。

單字與 block 走不同路徑：

- `mem_read32()` / `mem_write32()`：一次 `Q` 完成 IR scan 與所有
  DPACC/APACC packet，不再重寫未變更的 SELECT/CSW。
- `mem_read_block()` / `mem_write_block()`：每個 1 KiB 邊界內的 chunk 用
  一次 `B`（TAR 寫入 + DRW packet + flush，最多 256 packets）。

表中的「依賴」是概念上的呼叫關係，包含由呼叫端傳入的 `PicoLink` /
`TapController`。實際 import 關係以各檔開頭的 import 為準（例如
`tap.py` import `bits` 與 `link.PicoLink`——後者用於型別標註，實例
仍由呼叫端當參數傳入，兩層之間沒有循環依賴）。

### 2.3 GDB 層（RSP 協定）

| 模組 | 職責 | 依賴 |
|---|---|---|
| `gdb_rsp.py` | RSP escape/checksum、hex、`xfer_chunk`、signal 常數 | 無 |
| `gdb_fpb.py` | Cortex-M3 FPB comparator、rev0 半字 REPLACE、debug 常數 | 無 |
| `gdb_memory.py` | 以 AHB-AP 讀寫任意位元組（含未對齊、GPRAM/SRAM 回讀驗證；flash/ROM 唯讀） | `cjtag` facade |
| `gdb_target.py` | `Target`：開啟/關閉、halt/resume/step、`target.xml`、memory-map | cjtag, fpb, memory |
| `gdb_session.py` | `RspServer`：socket loop、封包 dispatch、monitor | cjtag, fpb, rsp, target |
| `gdb_cli.py` | GDB server 的 `argparse` 與 `main()` | session, target |
| `gdb_server.py` | GDB 入口 facade：轉出 `gdb_*` 名稱與 `main`，並保留 `cjtag` 模組物件（測試 monkeypatch 用） | gdb_cli, gdb_fpb, gdb_memory, gdb_rsp, gdb_session, gdb_target |

### 2.4 測試與文件

| 檔案 | 需要硬體 | 內容 |
|---|---|---|
| `tests/test_offline.py` | 否 | TAP / TAP.7 / route / AP / GPIO / flash 參數 / 多速度 bring-up |
| `tests/test_image.py` | 否 | Intel HEX 解析、segment 合併、CCFG/flash 邊界、sector 與 chunk 切分 |
| `tests/test_gdb_server.py` | 否 | RSP framing、dispatch、FPB、單步判定、GPRAM/flash 寫入權限 |
| `tests/hw/test_flash_hw.py` | 是 | 擦除 → 寫入 → 讀回 `0x1E000` sector |
| `tests/hw/test_flash_image_hw.py` | 是 | 多 sector image：只擦 touched sector、未對齊 segment、獨立讀回、未觸碰 sector 不變 |
| `tests/hw/test_speed_hw.py` | 是 | 多速度 × 多格式 bring-up、IDCODE/AP/vector/register 驗證 |
| `tests/hw/test_gdb_hw.py` | 是 | 啟動真 `gdb_server` + `arm-none-eabi-gdb`：讀 register/memory、FPB 斷點、SRAM 單步、detach |
| `tests/hw/test_gdb_source_hw.py` | 是 | 載入 GPRAM ELF：source-level 斷點/`next`/符號查詢、全 DIO 1 Hz、detach |
| `tests/hw/example_hw.py` | 是 | example 回歸共用 helper：建置、SRAM 載入、GPIO 取樣 |
| `tests/hw/test_example_led_hw.py` | 是 | `examples/led/led_blink.c`：SRAM 讀回、GPIO 設定、DIO3 呼吸、DIO4 閃爍 |
| `tests/hw/test_example_epd_hw.py` | 是 | `--example <stem>` 選 `examples/epaper/<stem>.c`（預設 `epd29_white`；`epd29_image` 已實測 PASS）：SRAM 讀回、SSD1675 腳位、init/fill/update/sleep、heartbeat |
| `docs/*.md` | — | 本文件、cJTAG 規格、flash 方法、JTAG primer |

---

## 3. Package 與 facade 規則

`cjtagctl/` 是 Python package（有 `__init__.py`），package 內子模組一律用
**相對匯入**，例如 `from .tap import TapController`。從 repo 根目錄執行
`python3 -m cjtagctl` 時，`sys.path[0]` 就是 repo 根目錄，不需要手動調整
`sys.path`。離線測試用 `python -m unittest tests.*` 執行；硬體測試用
`python -m tests.hw.<name>` 執行，兩者都會讓 repo 根目錄留在 `sys.path`。
（若直接以檔案路徑執行 `tests/hw/*.py`，需加 `PYTHONPATH=.`；example
測試例外，檔案本身已 bootstrap。）

三個入口：

| 入口 | 實作 | 用途 |
|---|---|---|
| `python3 -m cjtagctl` | `__main__.py` → `cli.main()` | 硬體操作 CLI（bring-up / route / SRAM / flash / GPIO） |
| `python3 -m cjtagctl.gdb_server` | `gdb_server.py` → `gdb_cli.main()` | GDB RSP server（預設 TCP 3333） |
| `import cjtagctl as cjtag` | `__init__.py` 的 wildcard re-export | 舊呼叫端、測試與 GDB 模組共用 facade |

`__init__.py` 以 `from .<module> import *` 匯出各模組 `__all__` 的名稱：

```python
from .bits import *      # 各模組定義 __all__
...
from .cli import main
```

好處是舊呼叫端不用改：

```python
import cjtagctl as cjtag
cjtag.cc26x0_route(...)
```

```python
from cjtagctl import TapController, mem_read32
```

```sh
python3 -m cjtagctl --port ... --idcode
```

**新增公開名稱時**：

1. 在對應模組實作，並把名稱加進該模組的 `__all__`。
2. 若 `__init__.py` 尚未 `import *` 該模組，補上；若屬於 GDB 層，確認
   `gdb_server.py` 也有轉出。
3. 在 repo 根目錄跑
   `.venv/bin/python -m unittest tests.test_offline tests.test_image tests.test_gdb_server`。

**GDB 的 `cjtag` 屬性**：`gdb_memory.py`、`gdb_target.py`、`gdb_session.py`
用 `import cjtagctl as cjtag` 取得 facade，`gdb_server.py` 再匯出同一個
模組物件。`tests/test_gdb_server.py` 會 monkeypatch
`cjtagctl.gdb_server.cjtag.cpu_resume` 與 `...mem_read32`，因此這個屬性
不能移除，也不能只改成 from-import。`gdb_server.py` 的 `__all__` 目前是
動態產生的（排除 `_` 開頭名稱），新增 GDB 公開名稱不需要再手動維護清單。

---

## 4. 主要資料流

### 4.1 CLI：`--cpu-id`

```text
cjtagctl.cli main()
  → cjtagctl.route.cc26x0_route
      → cjtagctl.bringup.cc26x0_bringup
          → TapController.tap7_control_level / tap7_command
              → PicoLink.move_bits / raw_bits / slow_bits
                  → firmware/cli.c → firmware/cjtag.c do_cycle → GPIO
      → icepick_connect / icepick_router       （ICEPick-C）
      → PicoLink.clocks
  → cjtagctl.route.read_cpu_idcode
      → cpu_irscan → TapController.irscan
      → TapController.drscan
          → TapController.script → PicoLink.scan_script（韌體 `Q`）
```

### 4.2 GDB：`m <addr>,<len>`

```text
gdb_session.RspServer.dispatch('m')
  → gdb_target.Target.read_memory
      → gdb_memory.read_memory（處理未對齊）
          → cjtagctl.mem.mem_read_block
                  → cjtagctl.route.select_ap / write_ap_csw（idempotent cache）
                  → cjtagctl.route.ap_scan_batch（TAR + DRW + flush 打包）
                      → TapController.drscan_batch
                          → PicoLink.scan_bits_batch（韌體 `B` 命令，一次 USB 往返）
  → gdb_target.check_errors（讀 DP CTRL/STAT，必要時清 sticky）
```

失敗路徑：AHB-AP 的 STICKY 位元若設著，之後每次存取都會回 0。因此
`Target` 在每次記憶體/暫存器操作後呼叫 `check_errors()`（讀 DP
CTRL/STAT，必要時清 sticky 並回報 GDB 錯誤），避免把匯流排錯誤誤判成
資料；操作前不再重複 `clear_errors()`。

`select_ap()` 與 `write_ap_csw()` 會經過 `TapController` 的 idempotent
cache（`dp_select` / `ap_csw`），值沒變就不送 DPACC/APACC scan；power-up、
clear-sticky、`cpu_reset()` 與重新 routing 都會使快取失效。

每個 DAP 交易由 `ap_scan_script()` 送進韌體 `Q` 命令：一次載入 IR，再依序
執行多個 DR scan，把「進 IRSHIFT、IR scan、回 IDLE」與每個 packet 的
「進 DRSHIFT、DR scan、回 IDLE」包成一次 USB 往返；韌體只依序執行 host
給的位元序列，不懂 DP/AP 語意。搭配上面兩層快取，一次 `mem_read32`／
`mem_write32` 只剩 **1 條命令**（健康 target 實測約 1.3 ms/read）。
`mem_read_block()` / `mem_write_block()` 則由 `ap_scan_batch()` 走韌體
`B` 命令，每個 1 KiB chunk 一次 USB 往返。

### 4.3 flash 硬體測試與 image 燒錄

```text
python -m cjtagctl --flash-test（或 python -m tests.hw.test_flash_hw）
  → cjtagctl.flash.flash_test
      → dap_power_up / target_prepare / cpu_halt
      → mem_write_block：把 SRAM stub 與 pattern 放進 SRAM
      → 設定 PC/SP、resume
      → 輪詢 FLASH_TEST_DONE（mem_read32）
      → mem_read_block：經 AHB-AP 讀回 flash 比對
      → CPU 保持 halted

python -m cjtagctl --flash-write ...（或 python -m tests.hw.test_flash_image_hw）
  → cjtagctl.image.load_image / merge_segments / validate_image
      （在開序列埠之前；CCFG sector 預設拒絕）
  → cjtagctl.image.erase_sectors / iter_write_chunks
  → cjtagctl.flash.flash_write
      → 備份 CPU/SysTick/MPU/NVIC 與 scratch SRAM
      → 寫入通用 stub，逐 sector 呼叫 ROM FlashSectorErase()
      → 每 1 KiB：搬進 SRAM buffer → 呼叫 ROM FlashProgram()
      → mem_read_block 逐 byte 讀回比對
      → 還原 CPU/scratch 狀態，CPU 保持 halted
```

stub 在 SRAM 執行，因為 flash controller 在 erase/program 期間不能讓
CPU 從 flash 取指。單 sector 測試的機器碼在
`cjtagctl.flash.FLASH_TEST_PROG_WORDS`（`cjtagctl/flash_test.S`）；通用
erase/program worker 在 `cjtagctl/flash.FLASH_PROG_WORDS`
（`cjtagctl/flash_prog.S`），以 `0x20000090` 的參數區塊選擇 mode、位址、
長度與 buffer。

`cjtagctl/image.py` 保持純 Python：image 解析、CCFG/flash 範圍檢查、sector
選擇與 `0xFF` 對齊 padding 都能離線測試；`cjtagctl/flash.py` 只負責硬體
時序與 ROM API。segment 邊界補 `0xFF` 是安全的，因為 touched sector
一定會先整塊 erase。

---

### 4.4 SRAM `.bin` 執行

```text
python -m cjtagctl --sram-bin <file.bin> [--sram-base 0x20000000]
  → cjtagctl.sram_bin.run_sram_bin
      → 逐 word 寫入 SRAM（mem_write32）
      → set SP/PC(Thumb)/xPSR
      → resume（不還原 target 狀態）
```

實機備註：大量連續寫入曾受 AHB 1KB boundary 影響，`mem.py` 已做分段；
`sram_bin.run_sram_bin()` 目前以逐 word `mem_write32()` 載入，優先穩定性。

## 5. 速度與延遲

- 速度只在 `cc26x0_bringup()` 一開始用 `link.set_speed(khz)` 設定，
  **在 reset escape 之前**。之後整個 session 都用同一速度。
- 韌體把 `khz` 限制在 10–10000（2026-12-08 由 5000 提高：實測 6250/8000/
  10000 kHz 在 CC2640R2L 上 oscan1/oscan2 各 3 repeats 全過）；半週期
  `sys_hz / (2 × khz × 1000)`，最少 6 個 sys cycles（10 kHz 下限對應
  理論上限約 10.4 MHz）。
- `C <n>` 是 n 次 `do_cycle`。在 OScan1 一次 cycle 是 **3 個 TCKC
  pulse**；在 OScan2 非 shift 狀態是 **1 個**。所以同樣的 `C n` 在
  兩種格式下的 TCKC 數不同。
- USB CDC 每條命令往返：0.6–0.8 ms（0.2.0）→ **0.34 ms**（0.3.0，USB I/O
  緩衝後）。下表是 **0.2.0 之前**的量測，保留作為「TCKC 不是單字操作
  瓶頸」的歷史對照；0.3.0 的單字／block 與端到端 flash 數字見
  `docs/performance-roadmap.md`。

`tests/hw/test_speed_hw.py` 在 CC2640R2L 的實測（2026-12-05，repeats=3；
單字路徑為 0.2.0 之前）：

| 格式 | 100 kHz | 500 kHz | 1 MHz | 2 MHz | 5 MHz |
|---|---|---|---|---|---|
| OScan1 | PASS / 29.5 ms | PASS / 22.8 ms | PASS / 21.5 ms | PASS / 21.0 ms | PASS / 20.8 ms |
| OScan2 | PASS / 28.8 ms | PASS / 22.6 ms | PASS / 22.0 ms | PASS / 22.2 ms | PASS / 21.8 ms |

（數值是一次 `mem_read32(0x00000000)` 的中位數；16 個速度 × 格式組合
全部通過 IDCODE、AP IDR、vector table 與 17 個 core register 讀取。）

0.3.0 追加（2026-12-08，上限提到 10000 kHz 後，`--speeds
100,1000,2500,5000,6250,8000,10000 --repeats 3`）：**14/14 PASS**，
oscan1/oscan2 在 10 MHz 都通過 IDCODE、AP IDR、vector table 與 core
register 讀取。單次 `mem_read32` 在 5→10 MHz 之間維持 0.9–1.0 ms
（USB 往返地板）；block 讀寫則從 0.27 ms/word（5 MHz）降到
**0.13–0.145 ms/word**（10 MHz，256-word flash/SRAM 讀寫實測，
roundtrip 比對一致）。10 MHz 端到端 `--flash-write`（384 B）
readback=MATCH。

**結論**：單字操作的瓶頸是 USB 命令往返，TCKC 速度無感；block／flash
吞吐則與 TCKC 速度近似成正比，5→10 MHz 直接減半。

---

## 6. 擴充指南

### 新增一個硬體操作

1. 若需要新的韌體命令，先改 `firmware/cli.c` 與 `firmware/cjtag.c`，重新燒錄。
2. 在 `cjtagctl/link.py` 的 `PicoLink` 加對應方法。
3. 在職責最接近的模組（`route` / `mem` / `core` / `gpio` / `sram` / `flash` …）
   實作，加入該模組的 `__all__`；必要時補 `__init__.py` 的 re-export。
4. 在 `tests/test_offline.py` 用 `FakeLink` 驗證命令順序與位元數。

### 新增一個 GDB RSP 封包

1. 在 `gdb_session.RspServer.dispatch()` 加分支。
2. 若需要 target 狀態，透過 `gdb_target.Target` 暴露方法，不要直接
   在 `gdb_session` 呼叫 `cjtag.*`（例外：連線中斷時的 resume 清理）。
3. 在 `tests/test_gdb_server.py` 用 `FakeTarget` 驗證回覆格式與 close 行為。

### 新增一個硬體測試

- 破壞性操作（erase/program）：比照 `test_flash_hw.py`，用
  `--seed` 產生 run-unique pattern、明確標示會被覆蓋的位址、成功/失敗
  都回傳 0/1。
- 非破壞性操作（速度、routing、readback）：比照 `test_speed_hw.py`，
  每個點重跑完整 bring-up，最後把速度還原成 5000 kHz。

---

## 7. 測試策略

```sh
# 每次改動都要跑（離線，數十毫秒）
.venv/bin/python -m unittest \
    tests.test_offline tests.test_image tests.test_gdb_server

# 有硬體時（會佔用序列埠；以下為各測試的預設 port）
.venv/bin/python -m tests.hw.test_example_led_hw --port /dev/tty.usbmodem1101
.venv/bin/python -m tests.hw.test_example_epd_hw --port /dev/tty.usbmodem1101
.venv/bin/python -m tests.hw.test_example_epd_hw --port /dev/tty.usbmodem1101 \
    --example epd29_image
.venv/bin/python -m tests.hw.test_gdb_hw --port /dev/tty.usbmodem1101
.venv/bin/python -m tests.hw.test_gdb_source_hw --port /dev/tty.usbmodem1101
.venv/bin/python -m tests.hw.test_flash_hw --port /dev/tty.usbmodem1101
.venv/bin/python -m tests.hw.test_flash_image_hw --port /dev/tty.usbmodem1101
.venv/bin/python -m tests.hw.test_speed_hw --port /dev/tty.usbmodem1101
.venv/bin/python -m tests.hw.test_speed_hw --port /dev/tty.usbmodem1101 \
    --speeds 100,1000,5000 --formats oscan1,oscan2 --repeats 2
```

- 離線測試必須能在沒有 Pico、沒有 target 的機器上通過。
- 硬體測試前先確認序列埠沒被 GDB server 或其他工具佔用。
- 直接以檔案路徑執行 `tests/hw/*.py`（各檔 docstring 的用法）時需加
  `PYTHONPATH=.`，否則會 `ModuleNotFoundError: cjtagctl`；改用上面的
  `-m tests.hw.<name>` 則不需要。example 測試自帶 bootstrap，兩者皆可。
- `tests/hw/test_gdb_hw.py` 與 `test_gdb_source_hw.py` 會自己啟動
  `python -m cjtagctl.gdb_server --once`，因此 `:3333` 必須是空的。
  `test_gdb_hw.py` 檢查真 GDB 的 register/memory/FPB 斷點/SRAM 單步/
  detach，並要求 GDB 沒有 memory-map 解析警告。
- `tests/hw/test_gdb_source_hw.py` 會先建置 `tests/hw/fixtures/gpram_dio_1hz/build/gpram_dio_1hz.elf`，用
  `load` 寫 GPRAM，檢查 source-level 斷點/`next`/`info symbol`/`info line`
  與全 DIO 1 Hz。它用 `monitor resume`/`monitor halt` 量週期，避免把
  GDB 每次停下重讀暫存器的時間算進去。
- flash 測試會擦除 `0x1E000` sector 並讓 CPU 保持 halted，跑完要
  power-cycle target。
- `tests/hw/test_example_*_hw.py` 會把 `examples/` 的程式編到
  `build/examples/<name>/`，以 `run_sram_bin` 載入 SRAM 後透過 AHB-AP
  取樣 GPIO；結束時會 halt core，跑完要 power-cycle target。

---

## 8. 已知邊界

- 只支援 2-wire cJTAG；4-wire JTAG 未實作。
- GDB server 的寫入範圍是 memory-map 列為 `ram` 的視窗：SRAM
  （`0x20000000` 以上，含 peripheral/PPB）與 GPRAM（`0x11000000`）；flash
  與 ROM 唯讀，`load` 到 flash 尚未支援（見 `gdb_memory._writable_range()`）。
- FPB revision 0 只涵蓋 `0x00000000–0x1FFFFFFF`，不能對 SRAM 設硬體斷點。
- 單一 AHB-AP word 的 IR scan 與多個 APACC packet 已由韌體 `Q` 命令合併，
  一次 `mem_read32` / `mem_write32` 是 **1 條 USB 命令**（健康 target
  實測約 1.3 ms/read）；一個 `Q` 受 32 個 M/S op 限制，需要載入 IR 時最多
  9 個 DAP packet（每個 packet 3 ops，IR 載入再 3 ops）。
  `mem_read_block` / `mem_write_block` 改用 `B` 命令批次處理
  （每次最多 256 packets、1 KiB 邊界切塊），實測約 0.27 ms/word。
- 速度上限 10 MHz 是韌體限制（bit-bang 半週期最少 6 sys cycles 的理論
  上限約 10.4 MHz）；實際可達時脈受 RP2040 GPIO 與
  `busy_wait_at_least_cycles` 開銷影響。目標端 10 MHz 已實測通過（見 §5）。
