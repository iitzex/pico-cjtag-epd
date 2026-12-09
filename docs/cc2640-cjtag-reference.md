# TI CC2640 系列 cJTAG（IEEE 1149.7）規格與外部資料彙整

本文件整理 CC2640 / CC2640R2F / CC2640R2L 的 cJTAG 規格、TI 官方文件說法、
以及網路上可取得的第三方實作（SEGGER、OpenOCD、XDS110、CCS）細節，供
`cjtagctl` 這個 RP2040 2-wire 探針專案對照。

- 整理日期：2026-12-05
- 主要對象：CC2640R2L（本專案實測晶片），同系列 CC2640 / CC2640R2F / CC2650 / CC13x0 共用同一份 TRM 章節
- 結論一律標示「已證實 / 推測 / 爭議」，來源連結見文末
- flash 燒錄方法見 `docs/cc2640-flash-programming.md`；TAP / IR / DR 基本觀念見 `docs/jtag-primer.md`

---

## 0. 摘要

1. CC26x0/CC13x0 的 debug 子系統同時支援 IEEE 1149.1（4-pin JTAG）與
   **Class 4 IEEE 1149.7 子集**（cJTAG）。上電後腳位預設只使用 **TCK/TMS**
   兩支（即 2-pin 介面）。
2. cJTAG 模組支援 **12 種 scan format**：JScan0–3、OScan0–7；不支援
   MScan 與 SScan。真正能雙向傳資料的是 OScan 系列，實務上用 OScan1 或
   OScan2。
3. 進入 cJTAG 命令模式的固定流程是：載入 benign opcode（BYPASS/IDCODE）→
   兩個 zero-bit scan（ZBS）→ 1-bit scan 鎖定 control level 2 → 之後以
   CP0/CP1 兩次 DR scan 下命令；命令值以 Shift-DR 的 clock 數表示（0–31）。
4. 切到 advanced format（OScan1/2）後，每個命令前後需要 **check packet**
   （IEEE 1149.7 的 SPA→CPA 轉換）。CC26x0 對 check packet 長度有硬性限制：
   OScan2 至少 5 個 clock；OScan1 必須是 **7 + 3k**（7、10、13、16、19…）。
   這一點被 OpenOCD 與本專案各自獨立驗證。
5. ICEMelter 會在 TCK 上看到 8 個上升緣 + 8 個下降緣後喚醒 JTAG 電源域，
   軟體必須等 **≥ 200 µs**。誤觸會多耗約 400 µA 並設下 Halt-In-Boot 旗標。
6. ICEPick 是主 TAP（IR 6 bits），CPU 是 debug bank 的 TAP 0；必須先送
   CONNECT key `1001` 才能用 ROUTER 把 CPU TAP 接進掃描鏈。

---

## 1. 來源清單

### TI 官方文件

| 文件 | 編號 / 版本 | 用途 |
|---|---|---|
| CC13x0, CC26x0 SimpleLink Wireless MCU TRM | SWCU117I（2015-02，2020-06 修訂） | **主要規格來源**，Chapter 5「JTAG Interface」 |
| CC2640 datasheet | SWRS176B | 腳位、封裝、共享 DIO |
| CC2640R2F datasheet | SWRS204C | 腳位、封裝、共享 DIO |
| CC2640R2L datasheet | SWRS250A | 本專案實測晶片 |
| CC13xx/CC26xx 硬體設計指南 | SWRA640H | JTAG 腳位對照（Table 3-8）、外部電路建議 |
| XDS110 Debug Probe User's Guide | SPRUI94 | XDS110 支援 1149.1 / 1149.7 / SWD |
| CCS IDE User's Guide | 線上版 | XDS110 的 JTAG/SWD/cJTAG 模式與 Target Scan Format 選項 |
| SimpleLink OpenOCD Release Notes | 線上 PDF | 明載 TI 版 OpenOCD **不支援** CC13xx/CC26xx 的 2-pin cJTAG |

### 標準與教材

| 來源 | 內容 |
|---|---|
| IEEE 1149.7-2022 標準頁 | T0–T5 六個 class；T4 才提供 2-pin 或 4-pin 介面 |
| A. W. Ley, *Doing more with less — An IEEE 1149.7 embedded tutorial*（IEEE，2009） | 1149.7 入門、class 概念、封包壓縮原理 |
| ARM, *Low Pin-count Debug Interfaces for Multi-device Systems*（2009） | 1149.7 與 SWD 的定位比較 |

### 第三方實作與討論

| 來源 | 內容 |
|---|---|
| SEGGER KB, *J-Link cJTAG specifics* | J-Link 的完整 / 簡短連線序列、escape、STFMT、check packet |
| OpenOCD Gerrit topic `cJTAG`（2026） | 一整套 2-pin cJTAG 支援 patch，含實測數據與時序細節 |
| TI E2E 931237 | 自製板只用 TMS/TCK 接 XDS110 的接線討論 |
| TI E2E 681888 | CC26xx 如何啟用 cJTAG mode |
| TI E2E 831936 | 用 STFMT 切 OScan0 的序列討論 |

---

## 2. 晶片端規格（以 SWCU117I Chapter 5 為主）

> TAP / IR / DR 的基本觀念見 `docs/jtag-primer.md`；本章直接講 CC2640 的實作。

### 2.1 Debug 子系統與 TAP 拓撲

TRM Figure 5-1 的階層（由外而內）：

```text
TCK/TMS (2-pin) 或 TCK/TMS/TDI/TDO (4-pin)
        │
   I/O MUX（2/4 pin）
        │
   cJTAG（TAP.7）── ICEMelter
        │
   ICEPick（primary TAP, IR 6 bits）
        ├── Test bank : TAP 0 TEST/Profiler, 1 PBIST1, 2 PBIST2,
        │               3 eFuse, 4 PRCM, 5 AON WUC
        └── Debug bank: TAP 0 CM3 DAP（SWJ-DP + AHB-AP）
```

- 沒有專用 TRST 腳；debug 子系統只隨系統重置與 POR 重置。
- ICEPick 上電時是掃描鏈上**唯一**可見的 TAP；其他 TAP 必須透過 ROUTER
  選擇才會出現在鏈上。
- CPU 的 SWJ-DP 雖支援 SWD，但 TI 明說本系列**不使用 SWD**，理由是已經有
  2-pin JTAG 可用。

### 2.2 cJTAG 支援子集（Table 5-2）

| 項目 | 支援 | 備註 |
|---|---|---|
| Class 4 TAP | 是 | 支援 2-pin 操作 |
| Class 5 TAP | 否 | 無 background data channel |
| FRST / TRST | 否 | 無 functional / test reset |
| RDBK | 否 | 不能讀回寄存器 |
| Aux pin functions | 是 | 可把 TDI/TDO 腳改作他用（APFC） |
| TCKWID | 否 | 不可程式化 TCK 寬度 |
| Power-down logic | 否 | cJTAG 模組本身無省電邏輯（但整個 JTAG 電源域由 ICEMelter 控制） |

Scan format：

| 格式 | 支援 | 特性 |
|---|---|---|
| JScan0 | 是 | 平行模式（標準 4-wire 行為） |
| JScan1 | 是 | 平行 + firewall |
| JScan2 | 是 | 平行 + super bypass select |
| JScan3 | 是 | 平行 + register select |
| MScan | 否 | 多裝置、支援 stall |
| OScan0 | 是 | 支援 stall |
| **OScan1** | 是 | 非 stall，固定 **3 clocks/bit** |
| **OScan2** | 是 | 雙向、pipelined；shift state 3 clocks/bit，非 shift state 1 clock |
| OScan3 | 是 | 只 host→target、pipelined |
| OScan4 | 是 | 支援 stall |
| OScan5 | 是 | pipelined |
| OScan6 | 是 | 雙向、pipelined |
| OScan7 | 是 | 只 host→target |
| SScan0–3 | 否 | segmented scan |

Table 5-3 的封包內容（nTDI / TMS / RDY / TDO 哪些欄位存在）：

| 格式 | 非 shift state | shift state |
|---|---|---|
| OScan0 | nTDI TMS RDY TDO | nTDI TMS RDY TDO |
| OScan1 | nTDI TMS TDO | nTDI TMS TDO |
| OScan2 | TMS | nTDI TMS TDO |
| OScan3 | TMS | nTDI TMS |
| OScan4 | nTDI TMS RDY TDO | nTDI RDY TDO |
| OScan5 | nTDI TMS TDO | nTDI TDO |
| OScan6 | TMS | nTDI TMS TDO（第一個 packet 有 TMS） |
| OScan7 | TMS | nTDI TMS |

> 2-pin 接法只實體接 TCKC 與 TMSC。OScan1 的 nTDI/TDO 是在 TMSC 上以
> 「三個 clock 一組」的時間多工傳送；OScan2 只在 IR/DR shift 時多送
> nTDI/TDO，其餘狀態只花 1 個 clock。

### 2.3 命令集（Table 5-4）

命令的「opcode」是 CP0 這次 DR scan 在 Shift-DR 停留的 **clock 數**（0–31）；
CP1 的運算元同樣以 clock 數表示。TRM 的範例寫成「N bits of 1」
（例如 STC2 是「2 bits of 1」），OpenOCD 則是送 N 個 0；兩者都能解碼，
資料位本身不參與命令判讀（詳見 4.2）。

| 數值 | 命令 | 運算元 | 用途 |
|---:|---|---|---|
| 0 | STMC | bbbxy | Store Miscellaneous Control |
| 0 (子命令 1) | ECL | — | Exit Command Level（關命令視窗） |
| 1 | STC1 | cbbbv | SEDGE：取樣邊緣（0=falling, 1=rising） |
| 2 | STC2 | cbbvv | APFC：切 4-pin / aux pin（`vv=01` 標準 4-pin） |
| 3 | STFMT | nnnnn | 選 scan format |
| 4 | MSS | miiii | Make Scan Selection |
| 7 | CCE | miiii | Conditional Command Enable |
| 8 | SCNB | yyyyy + scan | 讀 TAP.7 內部欄位（SGC/CGM/CNFG0-3） |

STFMT 的運算元值：

| 值 | 格式 | 值 | 格式 |
|---:|---|---:|---|
| 0 | JScan0 | 8 | OScan0 |
| 1 | JScan1 | **9** | **OScan1** |
| 2 | JScan2 | **10** | **OScan2** |
| 3 | JScan3 | 11–15 | OScan3–7 |

> 這也是 OpenOCD `cjtag scan_format` 與 SEGGER `WriteTAP7Cmd1Param(3, 9)`
> 的參數來源：第一個參數是 opcode（3 = STFMT），第二個是運算元（9 = OScan1）。

### 2.4 命令視窗流程

**開啟（5.2.2.1）**

1. IR scan 載入 benign opcode（BYPASS），結束在 Pause-DR。
2. 第一次 ZBS：經 Update-DR，回到 Pause-DR（不進 Shift-DR）。
3. 第二次 ZBS：同上。**這一步會讓 device TAP 與 TAP.7 解耦**。
4. DR scan 1 bit，仍結束在 Pause-DR：鎖定 control level 2，命令視窗打開。

> 注意：TRM 說「第二個 ZBS 時 decoupling 發生」，所以在第二個 ZBS 之後、
> 鎖定之前，TAP 已不受外部掃描影響。這也是為什麼有些實作会在 settle
> 之後先送 reset escape 再重來。

**關閉（5.2.2.3）**：IR scan、進 Test-Logic-Reset、或送 ECL 命令（STMC 子命令）
三者之一。關閉後 device TAP 重新接回。

**切 4-pin（5.2.2.2）**：STC2 的 APFC 寫 1；TDI/TDO 由 IOC 自動對應到腳位，
優先權高於原本的 GPIO 功能。也支援切回 2-pin。

### 2.5 Escape sequence

IEEE 1149.7 用「TCKC 保持 high，TMSC 連續翻轉」的序列做狀態切換：

| 目的 | TMSC 邊緣數 | 說明 |
|---|---:|---|
| Selection（進入 cJTAG） | 6 | SEGGER 實作送 7（多 1 個 margin） |
| Deselection（離開 cJTAG） | 4 | — |
| Reset（回到 JScan0 / TLR） | ≥8 | SEGGER 送 10；OpenOCD 也用 10 |

- 邊緣之間必須拉開 guard interval，OpenOCD patch 採 **5 µs**
  （引用 IEEE 1149.7 Rule 10.4.2 c）。
- 本專案韌體 `E <edges>` 命令即為此序列，固定 5 µs 間隔。

### 2.6 Check packet（SPA → CPA）

IEEE 1149.7 6.2.2.4：從 scan-packet-active（SPA）進到 check-process-active
（CPA）需要「一個不推進 TAP 狀態的 scan packet」。11.7.9 定義其位元格式：

```text
preamble : 1 bit（值 ignore，一般送 0）
body     : 2 bits 以上
           00 = CP_END（結束）
           01 / 10 = CP_NOP（延伸 1 bit）
           11 = CP_RSO（controller reset）
postamble: 1 bit（值 ignore，一般送 0）
```

最短 4 bits（`0000`）。CC26x0 的實測限制：

| 格式 | 可用長度 | 備註 |
|---|---|---|
| OScan2 | **≥ 5** | 5–12 都可；1–4 全部失敗。多送無害 |
| OScan1 | **7 + 3k**（7, 10, 13, 16, 19…） | 8、9、11、12、14、15、17 失敗 |

- 兩個獨立來源都得到 OScan1 的「3 的模數」結論：
  OpenOCD patch 10276（CC2650 + bcm2835gpio）與本專案（CC2640R2L）。
  本專案送 7 成功、送 11 失敗，正好符合 ≡1 (mod 3)。
- 機制解釋（OpenOCD 作者）：OScan1 每個 bit 即使不在 shift state 也要 3 個
  clock，所以 check packet 必須落在 packet 邊界；OScan2 的非 shift bit 只花
  1 個 clock，多出的 clock 會被吸收。
- **check packet 本體要逐 bit 1 個 TCKC**，不能跟著 OScan1 變成 3 clocks。
  本專案韌體因此有 `Y` 命令（固定 1 TCKC/bit）。前面 prepend 的 SP clock
  才使用當前格式。

### 2.7 ICEMelter / Halt-In-Boot / Shutdown（5.4–5.7）

**ICEMelter**

- 監看 TCK：偵測到 **8 個上升緣 + 8 個下降緣** 就向 AON WUC 要求打開 JTAG
  電源域。
- 軟體必須保留 **至少 200 µs** 的 power-up 時間才能送後續命令。
- 誤觸（接頭插拔、手碰、雜訊）會：
  - 讓任何模式（含 Standby）多耗約 **400 µA**
  - 設下 Halt-In-Boot（HIB）旗標，讓下一次開機（pin reset / POR 以外）
    停住
- TCK 有內部 pull-up，但**不足以**抵抗外部誤觸；TI 建議加很強的外部
  pull-up，甚至用 0 Ω 直接接到 VDD。

**HIB**

- 離開 HIB 的方法：emulator 連上後先 HALT、再 RESUME CPU。
- 進入系統重置前若先讓 TAP 走到 Test-Logic-Reset，可清除 HIB 條件。
- CC2640R2F/L 有一個例外：若是「進 shutdown 再 wakeup」且
  `AON_SYSCTL:RESETCTL[13:12] = 0b10`，HIB 不會擋住開機。

**Shutdown**

- shutdown 時 debug 子系統斷電，debugger 一定會斷線。
- 裝置在 shutdown 時，TCK 上有活動就會立刻 wake up。

### 2.8 ICEPick（5.3）

| 寄存器 | 寬度 | 說明 |
|---|---:|---|
| IR | 6 | TAP 指令 |
| DSR | 32 | 資料掃描 |
| Bypass | 1 | BYPASS |
| TAPID | 32 | IDCODE |
| UC | 32 | USERCODE（eFuse 決定） |
| IPID | 32 | ICEPick 版本 / TAP 數 / Type C（0x1CC） |
| Connect | 7 | connect key |
| SDTR | 24 ×1 | debug TAP 控制（只有 CPU 一個） |
| STTR | 24 ×6 | test TAP 控制 |
| LMR | 24 | TAP link mode |
| IPCR | 24 | 一般控制（含 system reset） |

ICEPick 的角色是**掃描鏈的交換器**：上電後它是鏈上唯一的 TAP，其他 TAP 都
不可見。它用一組間接暫存器（ROUTER）決定要把哪些 TAP 串進 TDI→TDO，以及
每個 TAP 的 power / clock / reset。被選中的 TAP 依編號由低到高串接，外部
看到的鏈就變成 `[CPU ir4][ICEPick ir6]`（ICEPick 留在 bypass，等於 1 bit）。

所以「操作 ICEPick」= 解鎖（CONNECT）→ 用 ROUTER 寫 TAP 控制暫存器 →
讓它在 Run-Test/Idle 生效 → 之後把它當 bypass，直接掃後面的 TAP。

**IR opcode（Table 5-7）**

| IR（二進位） | 指令 |
|---|---|
| `000000` / `111111` | BYPASS |
| `10` | ROUTER |
| `100` | IDCODE |
| `101` | ICEPICKCODE |
| `111` | CONNECT |
| `1000` | USERCODE |

> 本專案與 OpenOCD 都用 `0x07`（= `111`）進 CONNECT、`0x02` 進 ROUTER、
> `0x00` 回 BYPASS。IR 長度是 **6 bits**。

**Connect register**

```text
bit 7      Write Enable（1 = 寫入 key，0 = 唯讀）
bit 6:4    Reserved
bit 3:0    ConnectKey（reset = 0110；寫入 1001 代表 connected）
```

未 connected 時只有極少數 IR 指令有效。本專案寫 `0x89`（write=1, key=1001），
讀回 `0x09` 表示 connected。

**ROUTER DR（32 bits）**

```text
bit 31      W（1 = 寫，0 = 讀）
bit 30:28   Block（0 = ICEPick control, 1 = test TAP linking, 2 = debug TAP linking）
bit 27:24   Register number
bit 23:0    Data
```

- 讀取是 **pipelined**：第 n 次掃描的 Capture-DR 會把「第 n−1 次指定的
  寄存器」放進 DSR；中間若插入 IR scan 就會失效。
- 寫入失敗時，下一次掃出的 bit 31 會是 1。
- Debug bank 只有 register 0（SDTR，CPU TAP）。

**SDTR（Table 5-21）重要欄位**

| Bit | 欄位 | 說明 |
|---:|---|---|
| 20 | InhibitSleep | 1 = 不允許關掉該 TAP 的 power/clock |
| 17 | InReset / ReleaseFromWIR | 讀 = 是否在 reset；寫 1 = 釋放 WaitInReset |
| 16:14 | ResetControl | 覆寫模組的 warm reset |
| 9 | VisibleTAP | 是否已在掃描鏈上 |
| 8 | SelectTAP | 1 = 下次 Run-Test-Idle 時接進鏈 |
| 3 | ForceActive | 強制供電與供時鐘 |
| 1 | TapAccessible | 是否被 firewall 擋住 |
| 0 | TapPresent | TAP 是否存在 |

> `SelectTAP` / `VisibleTAP` 的生效點是 **Run-Test-Idle**，所以 routing
> 完成後要讓 TAP 走到 Idle 才會真的接上。本專案與 OpenOCD 的 router
> 寫入都停在 DRPAUSE，最後再切 bypass 並打 clock 讓它生效。

**實際 routing 序列（CC26x0 / ICEPick-C）**

```text
① CONNECT      IR=0x07 (6b) → DR=0x89       (8b)   停 IRPAUSE → DRPAUSE
② IPCR setup   IR=0x02 (6b) → DR=0x001000   (32b)  停 DRPAUSE
③ SDTR 1       IR=0x02 (6b) → DR=0xA0110048 (32b)  供電 + 供時鐘
④ SDTR 2       IR=0x02 (6b) → DR=0xA0112048 (32b)  debug default mode
⑤ SDTR 3       IR=0x02 (6b) → DR=0xA0112148 (32b)  SelectTAP
⑥ BYPASS       IR=0x00 (6b) → 進 IDLE → 打 10 clocks  讓 SelectTAP 生效
```

- CPU 是 debug bank 的 TAP 0 → `block=2, reg=0`；test bank 的 TAP n →
  `block=1, reg=n`。
- ③④⑤ 的 payload 都在同一個 SDTR，差別只在多設幾個 bit：

| 值 | 相對前一筆新增 | 意義 |
|---|---|---|
| `0x110048` | bit20 InhibitSleep、bit16:14 ResetControl=4、bit3 ForceActive | 供電、供時鐘、禁止休眠 |
| `0x112048` | `+0x2000`（bit13） | OpenOCD 註解稱 "debug default mode" |
| `0x112148` | `+0x0100`（bit8 SelectTAP） | 要求接進掃描鏈 |

**時序與狀態約束**

- DR 寫入在 **Update-DR** latch，所以每個 scan 一定要經過 Update-DR
  （停在 DRPAUSE 即可）。
- ②–⑤ 之間**不能進 Run-Test/Idle**：`SelectTAP` 會提早生效，後續寫入就
  落在「已經接上新 TAP」的鏈上而錯位。
- **不能進 TLR / RESET**：ICEPick 一 reset 就把所有 TAP 移出鏈，routing
  全部失效。本專案 reset 後必須重跑 bring-up + routing，原因在此。
- ② 的 IPCR 寫入在部分實作被用來設定 IR/DR preamble-postamble 與 router
  行為；實際作用沒有公開文件完整說明。

**完成後的鏈長度**

```text
IR : 4 (CPU) + 6 (ICEPick bypass) = 10 bits
DR : 35 (DPACC/APACC packet) + 1 (ICEPick bypass) = 36 bits
CPU IR 掃描值 = cpu_ir | (0x00 << 4)
```

**失敗模式對照**

| 症狀 | 原因 |
|---|---|
| `--cpu-id` 讀到 `0xBB99A02F` | `SelectTAP` 沒生效（沒進 IDLE，或沒打 clock） |
| 全 0 / 全 1 | CONNECT 沒成功，或 router 寫入沒 latch |
| 只有 reset 後才壞 | 進了 TLR，routing 被清掉，要重跑 ①–⑥ |
| 寫入一直回 WF=1 | 被 CCFG firewall 擋住（`TapPresent` / `TapAccessible` = 0），或前一個 reset 動作尚未完成 |
| routing 前 JRC 正常，routing 後連 JRC 都讀不到、DR 只剩 0 或單一雜訊位元 | CPU TAP 的 debug 電源域卡在 reset（SDTR 讀回 `InReset=1`、`ForceActive=0`）；見 §2.10 的 WUC TAP `MCU_VD_RESET` 解鎖 |

**文件缺口**

- `0x001000`（②）在 TRM 的 IPCR 表（block 0 / reg 1）只定義 bit 0 與
  bit 6，bit 12 沒有解釋；OpenOCD 的註解寫 "value is 0x2100"，與程式碼的
  `0x001000` 也不一致。
- `0x112048` 的 bit 13 在 TRM Table 5-21 標成 Reserved，但 TI 自己的序列
  在用；合理推測是表格未更新（**推測**）。
- `0x110048` 的 bit 6 同樣是 Reserved。
- 這些值出自 OpenOCD `tcl/target/ti/icepick.cfg` 的 `icepick_c_tapenable`
  （註解稱來自 TRM），但公開的 ICEPick-C app note 找不到；ICEPick-D 的
  app note 序列不同（`0xaP002108` / `0xeQ002008`），不能直接套用。

### 2.9 CCFG 量產鎖定欄位

`CCFG_TAP_DAP_0`（offset `0xFE4`，reset `0xFFC5C5C5`）：

| Bits | 欄位 | 0xC5 = 啟用 |
|---|---|---|
| 23:16 | CPU_DAP_ENABLE | ROM boot 時啟用 CPU DAP |
| 15:8 | PRCM_TAP_ENABLE | 啟用 PRCM TAP（還要 FCFG1 對應值） |
| 7:0 | TEST_TAP_ENABLE | 啟用 TEST TAP（還要 FCFG1） |

`CCFG_TAP_DAP_1`（offset `0xFE8`）：PBIST2 / PBIST1 / WUC 各 8 bits，同樣
`0xC5` 代表啟用。

TI 建議的量產設定（TRM 9.1）：把 `CCFG_TAP_DAP_0` 三個欄位設 0、
`CCFG_TAP_DAP_1 = 0xFF000000`、關 bootloader、關 TI FA、清 IMAGE_VALID、
必要時關 chip erase。

> 對探針的意義：若目標被鎖，ICEPick 還是讀得到（`0xBB99A02F`），但
> CPU TAP 不會出現，`--cpu-id` 會失敗。這與 README「只讀到 JRC」的失敗
> 模式一致。

### 2.10 Debug 電源域卡死：WUC TAP `MCU_VD_RESET` 解鎖

實測（2026-12-08，CC2640R2L）：有一種狀態是 power-cycle、按 nRESET、重燒探針
全都無效，但 JRC/ICEPick 本身完好。症狀：

- routing **前** JRC 完全正常：IDCODE `0xBB99A02F`、IPID `0x41611CC0`，
  `IR=0x03` 的 bypass 行為也正確（回 TDI 位移一位）。
- routing **後**連 JRC 都讀不到：6-bit `IR=0x04` 的 DR32 只剩
  `0x00000000` / `0x01000000`；10-bit 兩種 TAP 順序也全是 0 或單一雜訊位元。
  這代表 `SelectTAP` 有生效（鏈變長），但新進鏈的 CPU TAP 不回應。
- SDTR 降到 ≤50 kHz 可穩定讀回 `0x203A2023`：
  `TapPresent=1`、`TapAccessible=1`、`InReset=1`、`ForceActive=0`。
  送 `0x110048` / `0x112048` / `0x112148`（含 `ReleaseFromWIR`、
  `ResetControl=0` 等變體）都改不掉 `InReset`。
- 把 tapenable 的目標從 debug bank 0（CPU TAP）換成 **test bank 5**
  （AON WUC TAP，`--tap-port 21`）就完全正常：JRC IDCODE 左移 8 位
  （`0xBB99A02F00`），證明 ICEPick 的供電/SelectTAP 機制與掃描鏈本身沒問題，
  只有 CPU TAP 的 debug 電源域起不來。

**判斷**：不是 CCFG 鎖定（`0x1F800` 讀回 `0xFFFFFFFF`、flash 內容完好），
而是 CPU debug power domain / VD 的 FSM 卡在 reset。SDTR 的 reset 控制位
解不掉，因為 reset 來自比 TAP 更上層的電源域。

**解法**：透過 AON WUC TAP 送 `MCU_VD_RESET_REQ`（比 nRESET 更深）：

```text
① bring-up + ICEPick CONNECT（key 0x89）
② ROUTER IPCR setup：block 0 / reg 1 = 0x001000
③ tapenable test bank 5（port 21）：0x110048 → 0x112048 → 0x112148
④ BYPASS（IR=0x00, 6b）→ IDLE → 打 clock
⑤ WUC TAP：IR=0x01（4-bit IR + 6-bit bypass = 10 bits）
   DR 9 bits = 0x002   (CHIP_ERASE_REQ)
   DR 9 bits = 0x022   (CHIP_ERASE_REQ | MCU_VD_RESET_REQ, bit5)
⑥ 等 ~3 s，重跑 bring-up + routing
```

本次實測送出這兩個值後，CPU IDCODE 立刻回到 `0x4BA00477`、AP IDR
`0x24770011`，而且 **flash 與 CCFG 都沒有被清掉**（`0x1F800` 仍是
`0xFFFFFFFF`，原本程式與 `0x1E000` 的 flash_test 圖樣都在）。因此這個序列
在實務上等於「VD reset 解鎖」，不是整顆 erase。

- **已證實**：WUC TAP 序列可解掉這個狀態，且資料無損。
- **尚未確認**：本次 WUC TAP 的 IR/DR 長度假設（4-bit IR、8-bit DR）只用
  行為驗證，沒有成功 readback；若真的需要 chip erase，得先確認封包長度與
  `ERASE_CONF.CHIP_ERASE_DIS_N`，不能直接沿用本序列就宣稱會 erase。
- 與 §2.9 的 CCFG 鎖定不同：CCFG 鎖定時 CPU TAP 根本不會被接進鏈，6-bit
  的 JRC 仍讀得到 `0xBB99A02F`；本節的狀態是 `SelectTAP` 已生效（鏈變長、
  連 JRC 都讀不到），但新 TAP 沒電。兩者都不會因重上電恢復，只有 VD reset
  能解掉本節這個狀態。

### 2.11 腳位與封裝

| 封裝 | JTAG_TMSC | JTAG_TCKC | 4-wire 時的 TDI / TDO |
|---|---:|---:|---|
| RGZ VQFN48 | 24 | 25 | DIO_17 / DIO_16 |
| RHB VQFN32 | 13 | 14 | DIO_6 / DIO_5 |
| RSM VQFN32 | 13 | 14 | DIO_4 / DIO_3 |
| YFV（DSBGA） | 13 | 14 | DIO_6 / DIO_5 |

- datasheet 對 TCKC 的註腳只有一句：**noise immunity 的設計注意事項請看
  TRM 的 JTAG Interface 章節**（即 2.7 的 pull-up 建議）。
- datasheet **沒有**列出 TCKC 的最高頻率或 setup/hold 時序參數。

---

## 3. 主機 / 探針端已知實作

### 3.1 SEGGER J-Link（KB 公開序列）

```text
WriteEscapeSeq(10)         // reset：>= 8 次 TMSC 翻轉，TCK 保持 high → JScan0
WriteTMS(0xFFFFFFFF, xx)   // >= 22 個 TMS=1 的 clock → TLR
WriteTMS(0x00, 1)          // TLR → Idle
WriteEscapeSeq(7)          // selection（IEEE 規定 6，SEGGER 送 7）
WriteTMS(0x00, 4)          // 4-bit OAC：喚醒所有 technology 的 TAP.7
WriteTMS(0x00, 4)          // 4-bit EC：long-form selection
WriteTMS(0x00, 24)         // 24-bit global register 初值
WriteTMS(0x00, 4)          // check packet
SetCmdLevel(2)             // control level 2 + lock
WriteTAP7Cmd1Param(1, 1)   // STC1.SEDGE = 1
WriteTAP7Cmd1Param(3, 9)   // STFMT = 9 → OScan1
WriteTMS(0x00, 4)          // check packet
WriteTAP7Cmd1Param(7, 0)   // MSC
WriteOScan1(0, 0, 1)       // SPA → CPA
WriteTMS(0x00, 4)          // check packet
WriteOScan1(0x1B, 0, 6)    // Exit command level（ECL）
```

另有一個「short sequence」：OAC 只喚醒 2-wire TAP.7（`0x0C`），EC = `0x08`，
直接以 OScan 開機。SEGGER 也註明 cJTAG 低於 500 kHz 會被提高到 500 kHz。

**KEEPER 邏輯（對 2-wire 探針很重要）**

- 1149.7 規定 target 必須在 TCKC 上升緣釋放 TMSC，讓探針可以在 TCKC 為
  high 時翻轉 TMSC 送 escape。
- 因此 target 內建 KEEPER 邏輯：上升緣接手，把 TMSC 維持在上一個下降緣
  的最後位準。
- 有些裝置（特別是 RISC-V）KEEPER 有 bug 或根本沒有，TMSC 在 target 送完
  TDO 後會浮動；浮動的 TMSC 會讓 target **誤判 escape sequence**。
- J-Link 的 workaround 要求 OScan1 時速度 > 500 kHz，所以 J-Link 會忽略
  低於 500 kHz 的 cJTAG 設定、自動提高到 500 kHz。

> 本專案 README 的 `R`（KEEPER 探測）與「GP29 開內部上拉避免釋放時浮動」
> 就是對應這個問題。CC26x0 的 KEEPER 行為沒有在 TRM 明文描述，屬實測項目。

SEGGER 對 API 的定義也順帶澄清了 clock 單位：

- `WriteTMS(data, n)`：不論目前 protocol，固定輸出 n 個 TMS bit。
- `WriteOScan1(tms, tdi, n)`：每個 bit 輸出 1 clock nTDI + 1 clock TMS +
  1 clock TDO。

### 3.2 OpenOCD 2026 的 cJTAG patch series

Gerrit topic `cJTAG`，全部狀態 `NEW`（截至 2026-12-05 尚未合併）：

| Change | 內容 |
|---:|---|
| 10149 | `struct jtag_interface` 增加 scan format setter/getter |
| 10150 | 新增 escape sequence 的 queue command |
| 10151 | Tcl 命令：`jtag tms_seq`、`cjtag scan_format`、`cjtag escape_seq`、`cjtag tap7_control_level`、`cjtag tap7_command`、`cjtag check_packet` |
| 10172 | bitbang driver 支援 cJTAG（escape、3-clock OScan1 cycle、雙向 TMSC） |
| 10173 | linuxgpiod 支援 cJTAG |
| 10197 | adapter 層的 cJTAG 設定 |
| 10218 | bitbang 支援 OScan2（依 TAP state 決定 1 或 3 clocks） |
| 10260 | TMS 序列把 end state 傳給 adapter |
| 10262 | **MERGED**：`jtag pathmove` 不再限制 8 個 state |
| 10272 | bcm2835gpio 支援 cJTAG |
| 10276 | `tcl/target/ti/cc26x0-cjtag.cfg`：CC13x0/CC26x0 的 2-pin bring-up |

**10276 的實測結論（CC2650F128 + Raspberry Pi 3 B+，只接 TCK/TMS）**

- 每次切換格式後要送 check packet：OScan2 ≥5、OScan1 = 7+3k。
- 激活前的 settle 是「時間」而不是 clock 數：下限 80–100 µs，1 MHz 與
  3 MHz 都一樣；cfg 用 1 ms（10 倍餘量）。
- **不需要**先載入 IR opcode：Test-Logic-Reset 已經載入不可寫的 IDCODE。
- 20/20 次連線成功（OScan1、OScan2 各 20 次），16 KiB flash 寫入驗證通過；
  500 kHz / 1 MHz / 3 MHz / 6 MHz 各 5/5 成功。
- 已知限制：**session 中不能 reset**。reset 後 activation 會重跑、debug power
  domain 也會起來（DP CTRL/STAT = 0xF0000000），但 ICEPick 不再把 CPU TAP
  接上，必須重連。

**10218 的 OScan2 規則（bitbang）**

- IR/DR shift state：3 clocks/bit（nTDI、TMS、TDO）。
- 其他狀態：1 clock/bit（只送 TMS）。
- 協定端必須自己追蹤 TAP state，才能在正確的狀態改變 clock 數。

**10172 的 escape 實作**

```c
#define CJTAG_ESC_SEQ_GUARD_INTERVAL_US 5

// TCKC 先拉低、TMSC=1；TCKC 拉高；等 5 µs
// 每翻轉一次 TMSC 等 5 µs
// 最後 TCKC 拉低，TMSC 保持
```

**10172 的 OScan1 cycle（每個 logical bit）**

1. 放下 nTDI（TMSC 輸出）
2. 拉高 TCKC（取樣）
3. 放 TMS
4. 再拉高一次 TCKC
5. 釋放 TMSC，讀 TDO
6. TCKC 拉低

即 3 個 TCKC 上升緣，nTDI/TMS/TDO 各一個相位。

### 3.3 XDS110 與 CCS

- XDS110 支援 IEEE 1149.1、1149.7、SWD（SPRUI94）。
- CCS 的 XDS110 連線屬性有 **JTAG / SWD / 4-pin cJTAG / 2-pin cJTAG** 四類；
  選 2-pin cJTAG 後會多出 **Target Scan Format** 與 Auxiliary COM Port 選項。
- `.ccxml` 裡的屬性是 `cJTAG (1149.7) 2-pin advanced modes` 與
  `DOT7.TS_FORMAT`。
- XDS110 韌體的 `CJTAG_CONNECT`（command `0x2b`）格式值（TI 未公開，由
  觀察 DSLite 封包推得）：

| 值 | 格式 |
|---:|---|
| 1 | 4-pin JTAG |
| 7 | OScan1 |
| 8 | OScan2 |

- OpenOCD patch 10034 的實測（CC2650F128 + LaunchPad XDS110，fw 3.0.0.45）：
  OScan1/OScan2 各 20/20 成功，1/2.5/5/10 MHz 各 10/10 成功。
- **重要怪癖**：activation 後的第一次掃描，ICEPick IDCODE 會讀到
  `0xFFFFFFFE`（20/20 次、各頻率都一樣），之後一切正常。作者判斷是 XDS110
  韌體的 activation 序列問題，不是時序；bit-bang 的探針讀同一個晶片就正常。
  → **第一次讀到無效 IDCODE 不代表連線失敗。**

### 3.4 TI 版 OpenOCD

TI 的 SimpleLink OpenOCD release notes 明寫：

> OpenOCD does not support cJTAG 2-pin modes used by CC13xx and CC26xx devices.

所以上游/ TI 版 OpenOCD 目前只能走 4-pin；2-pin 要靠上面那組 patch 或自製
探針。

---

## 4. 三層結論

### 4.1 已證實（有官方文件或至少兩個獨立實作）

1. **上電預設是 2-pin 介面、Class 4 子集、12 種 scan format**（SWCU117I 5.2）。
2. **命令視窗 = 2 個 ZBS + 1-bit lock**；命令以 CP0/CP1 的 clock 數編碼
   （TRM 5.2.1、5.2.2.1；OpenOCD/SEGGER 實作一致）。
3. **STFMT 運算元 9 = OScan1、10 = OScan2**（TRM Table 5-4；三個獨立實作
   都用同一組數值）。
4. **OScan1 是固定 3 clocks/bit；OScan2 只有 shift state 是 3 clocks/bit**
   （TRM Table 5-3；OpenOCD 10218 的實作與量測）。
5. **check packet 長度受限**：OScan2 ≥5；OScan1 = 7+3k。OpenOCD（CC2650）
   與本專案（CC2640R2L）都重現；本專案 7 成功、11 失敗。
6. **ICEMelter 需要 ≥200 µs power-up，誤觸 +400 µA 且設 HIB**
   （TRM 5.4）。
7. **ICEPick CONNECT key = `1001`、IR 6 bits、ROUTER 讀取 pipelined、
   SelectTAP 在 Run-Test-Idle 生效**（TRM 5.3）。
8. **CCFG 可以永久關掉 CPU DAP / test TAP / WUC TAP**（TRM 9.1）。
9. **XDS110 與 J-Link 都能在只接 TCK/TMS 的情況下連上 CC26x0**
   （SEGGER KB、OpenOCD 10034/10276 的實測）。

### 4.2 推測（有合理證據，但沒有官方明文）

1. **「上電是 JTAG mode」與「上電預設 2-pin cJTAG」不矛盾**：
   TRM 說的 2-pin 是指**腳位**（只有 TCK/TMS 有接），scan format 仍是
   JScan0；E2E 說的「JTAG mode」也是 JScan0。真正要做事時才用 escape +
   STFMT 切到 OScan。OpenOCD 10276 的流程（先 `scan_format jscan0`、
   settle、再 activation）支持這個解釋。
2. **OScan1 的 3 的模數來自封包框架**，不是 timed 延遲；同樣的門檻在
   1 MHz 與 3 MHz 都一樣（10276 的量測）。
3. **XDS110 的 CJTAG_CONNECT 值 1/7/8** 是掃描格式編號，不是任意常數。
4. **XDS110 第一次掃描讀到 `0xFFFFFFFE`** 是韌體 activation 流程的殘留，
   不是 target 沒回應。
5. **ICEPick 在 reset 後不再 routing**，與 `SelectTAP` 只在 Run-Test-Idle
   生效、而 TLR 會清掉 TAP link 狀態有關。
6. **本專案 2 MHz 的上限**是 bit-bang/PIO 實作與 USB 往返的限制，不是
   晶片規格；XDS110 可到 10 MHz。

### 4.3 爭議 / 尚未確認

1. **check packet 的「長度單位」**：TRM 講 bit、OpenOCD 講 TMS bit、
   本專案講 TCKC。三者換算不一致，但「OScan1 ≡1 (mod 3)、OScan2 ≥5」
   的結論一致。真正機制還沒有人給出權威解釋。
2. **SEGGER 只用 4-clock check packet 就成功**，與 OpenOCD 的 7+3k 不吻合。
   SEGGER 的 `WriteTMS(data, n)` 定義是「不論 protocol 都輸出 n 個 TMS
   bit」，所以那 4 個 clock 應該就是 4 個 TCKC，而不是 4 個 OScan1 packet。
   可能原因是 SEGGER 先用 24-bit global register 把 SCNFMT 設好，或在
   不同時間點計數；**未解**。
3. **TCKC 最高頻率與時序參數**：datasheet 沒有列，TRM 只給 noise 建議。
   目前只有實測值（XDS110 10 MHz、OpenOCD 6 MHz、本專案 2 MHz）。
4. **CCS 對 XDS110 的預設 scan format**：沒有官方文件明寫預設值；網路
   說法（OScan2）无法核實。
5. **`CCFG_TAP_DAP_0` 的 reset 值 `0xC5`** 代表「啟用」，但 TRM 同時說
   還要 FCFG1 對應欄位也開；兩者的實際交互作用沒有文件說清楚。
6. **TRM Table 5-5 的註腳 (2)** 出現在 CM3 DAP 那列，但 (2) 的內容是
   AON WUC，疑似文件筆誤（合理推測應為 (3)）。
7. **4-wire 模式**：本專案刻意沒實作，所以 TDI/TDO 共享 DIO 的實際切換
   行為沒有在實體上驗證過。
8. **ICEPick routing 的 magic value**：`0x001000`、SDTR 的 bit 13 / bit 6
   都沒有公開文件解釋（詳見 2.8.5），目前只能照 OpenOCD 的序列實作。

---

## 5. 對 cjtagctl 的對照

| 項目 | 規格 / 外部實作 | 本專案現況 |
|---|---|---|
| 腳位 | TCKC + TMSC | GP28 / GP29，TMSC 雙向 |
| 預設格式 | JScan0，只有 TCK/TMS | `F jscan0`，JScan0 只把 TMSC 當 TMS |
| 進入 cJTAG | escape selection（6–7 edges，5 µs 間隔） | `E 7`（可調） |
| 命令視窗 | 2 ZBS + 1-bit lock | `tap7_control_level 2` |
| 格式切換 | STC1(1) + STFMT(9/10) | 相同 |
| check packet | OScan2 ≥5、OScan1 7+3k | 自動 SP+CP：OScan1 = 3+4 = 7、OScan2 = 1+4 = 5 |
| settle | ≥200 µs（TRM）、1 ms（OpenOCD） | 預設 1000 µs |
| 第一次掃描 | XDS110 會讀到 `0xFFFFFFFE` | 本專案直接讀到正確 IDCODE |
| routing | CONNECT `0x89` → ROUTER → TAPENABLE | 相同；README 有完整序列 |
| 已知限制 | reset 後 routing 失效 | 相同，`--reset-first` 後重跑 |

可直接沿用的設計決策：

- **OScan1 當預設**：3 clocks/bit 固定，host 端最簡單；check packet 用
  7（3+4）刚好落在合法格點。
- **check packet 用 1 TCKC/bit**，不要跟著格式放大。
- **每次切格式都重送一次 check packet**，不要假設 target 還記得。
- **escape 間隔用 5 µs**，reset 用 10 個邊緣（8 是下限，留 margin）。
- **settle 用 1 ms**，不要用「幾個 clock」換算。

若要再往下推進，建議依序補：

1. 用邏輯分析儀錄 XDS110 在 CCS 連線時的 TMSC/TCKC，確認它實際送出的
   check packet 長度與 SEGGER 的 4-clock 說法是否一致（解決 4.3-2）。
2. 量測 ICEPick `IPID`、`FCFG1:ICEPICK_DEVICE_ID`，確認 TAP 數量與
   firewall 狀態。
3. 在 reset 後不重連、只重送 activation，觀察 `VisibleTAP` 是否真的被清掉
   （驗證 4.2-5）。

---

## 6. 參考連結

### TI 官方

- TRM SWCU117I：<https://www.ti.com/lit/pdf/swcu117>
- CC2640 datasheet SWRS176B：<https://www.ti.com/lit/pdf/swrs176>
- CC2640R2F datasheet SWRS204C：<https://www.ti.com/lit/pdf/swrs204>
- CC2640R2L datasheet SWRS250A：<https://www.ti.com/lit/pdf/swrs250>
- CC13xx/CC26xx 硬體設計 SWRA640：<https://www.ti.com/lit/pdf/swra640>
- XDS110 User's Guide SPRUI94：<https://www.ti.com/lit/pdf/sprui94>
- CCS User's Guide（XDS110 進階設定）：<https://software-dl.ti.com/ccs/esd/documents/users_guide/ccs_debug-main.html>
- SimpleLink OpenOCD Release Notes：<http://software-dl.ti.com/msp430/msp430_public_sw/mcu/msp430/simplelink-openocd/latest/exports/Texas_Instruments_Release_Notes.pdf>
- ICEPick-D Router Scan Sequence app note（archive；**D 版，不是 C 版**）：<https://web.archive.org/web/2020id_/http://processors.wiki.ti.com/images/f/f6/Router_Scan_Sequence-ICEpick-D.pdf>

### 標準 / 教材

- IEEE 1149.7-2022：<https://standards.ieee.org/ieee/1149.7/7703/>
- IEEE Xplore 文件頁：<https://ieeexplore.ieee.org/document/9919140>
- A. W. Ley, 1149.7 embedded tutorial：<https://ieeexplore.ieee.org/document/5355572/>
- ARM, Low Pin-count Debug Interfaces：<https://developer.arm.com/-/media/Arm%20Developer%20Community/PDF/Low_Pin-Count_Debug_Interfaces_for_Multi-device_Systems.pdf>

### 第三方實作

- SEGGER, J-Link cJTAG specifics：<https://kb.segger.com/J-Link_cJTAG_specifics>
- OpenOCD Gerrit 10034（XDS110 2-pin）：<https://review.openocd.org/c/openocd/+/10034>
- OpenOCD Gerrit 10151（Tcl 命令）：<https://review.openocd.org/c/openocd/+/10151>
- OpenOCD Gerrit 10172（bitbang cJTAG）：<https://review.openocd.org/c/openocd/+/10172>
- OpenOCD Gerrit 10218（OScan2）：<https://review.openocd.org/c/openocd/+/10218>
- OpenOCD Gerrit 10276（CC13x0/CC26x0 bring-up）：<https://review.openocd.org/c/openocd/+/10276>

### 討論串

- TI E2E 931237（自製板 JTAG 接線）：<https://e2e.ti.com/support/wireless-connectivity/bluetooth-group/bluetooth/f/bluetooth-forum/931237/cc2640r2f-how-to-connect-jtag-and-debug-a-custom-ble-board>
- TI E2E 681888（CC26xx cJTAG mode）：<https://e2e.ti.com/support/wireless-connectivity/other-wireless-group/other-wireless/f/other-wireless-technologies-forum/681888/cc2640-how-to-use-cjtag-mode-on-cc26xx-device>
- TI E2E 831936（cJTAG 燒錄 / STFMT）：<https://e2e.ti.com/support/wireless-connectivity/bluetooth-group/bluetooth/f/bluetooth-forum/831936/cc2640r2f-programming-via-cjtag>
