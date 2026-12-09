# JTAG 基礎：TAP、IR、DR

給 `cjtagctl` 用的最小概念整理。cJTAG（IEEE 1149.7）只是把 4 根線壓成
2 根，**TAP 的狀態機、IR、DR 概念完全沒變**；看懂這篇，後面的 2-wire
時序就只是「同一個位元多花幾個 clock」而已。

---

## 1. 一句話

**TAP** 是晶片裡的一組狀態機加暫存器，靠 TCK/TMS 打拍子、TDI/TDO 搬位元；
**IR** 是「選哪個暫存器」的指令，**DR** 是「實際搬的資料」。

---

## 2. TAP 的兩層意思

| 說法 | 指什麼 |
|---|---|
| TAP 介面 | TCK、TMS、TDI、TDO（+ 可選 TRST）這幾根線 |
| TAP 控制器 | 晶片內那個 16 狀態 FSM + 一組 IR + 一組 DR |

一顆晶片可以有好幾個 TAP（CC2640 有 7 個：CPU、PRCM、WUC、PBIST×2、
eFuse、TEST），全部共用 TCK/TMS，再用 ICEPick 決定誰接進 TDI→TDO。

cJTAG 的做法是在 TAP 外面加一層 TAP.7 包裝：TMSC 一根線時間多工攜帶
TMS / nTDI / TDO，但底下看到的仍然是同一顆 TAP。所以：

- IR/DR 的語意不變
- 只變「一個 bit 要幾個 TCKC」與「封包怎麼 framing」
- OScan1 固定 3 clocks/bit；OScan2 在 shift state 是 3 clocks、其他狀態 1 clock

---

## 3. IR：選台器

- 它是 TAP 裡一個**固定長度**的 shift register，內容是「指令」，不是位址。
- 長度由 TAP 設計者決定：Cortex-M 的 SWJ-DP 是 **4 bits**，ICEPick 是 **6 bits**。
- 載入流程：
  1. `Capture-IR`：載入固定 pattern（IEEE 1149.1 規定最低兩位是 `01`）
  2. `Shift-IR`：邊移出舊值、邊移入新值
  3. `Update-IR`：鎖存，指令生效
- 指令的意義是**每個 TAP 自己定義**的。同樣的 `0xF`：
  - Cortex-M：BYPASS
  - ICEPick：`1111` 不是合法 opcode（它的 BYPASS 是 `000000` 或 `111111`）

所以「IR 掃描」本身不會執行動作，它只是把指令放進去；真正的動作發生在
下一次 DR 掃描。

> 讀 IR 時 TDO 吐出來的是 capture pattern 加上之前載入的值，不是「指令
> 執行結果」。不要把 IR 當成可讀的狀態暫存器。

---

## 4. DR：實際資料

IR 選到的電路會接到 TDI→TDO 之間，那個電路就是 DR。常見的 DR：

| DR | 長度 | 用途 |
|---|---:|---|
| BYPASS | 1 | 什麼都不做，只讓鏈變短 |
| IDCODE | 32 | 讀晶片 ID（bit 0 固定 1） |
| Boundary scan | 數百～數千 | 腳位測試 |
| 自訂（如 ICEPick ROUTER） | 32 | 廠商自訂功能 |

流程：`Capture-DR` → `Shift-DR` → `Update-DR`。

- `Capture-DR` 在 shift **之前**就把平行資料載入 shift register，所以讀取
  是 pipelined：第一次掃出來的通常是上一次的結果。
- `Update-DR` 才是有副作用暫存器真正動作的時刻（reset 控制、TAP 選擇）。
  ICEPick 的 `SelectTAP` 甚至要等到 `Run-Test/Idle`。

---

## 5. 狀態機（16 個狀態，但只有兩條主路徑）

```text
                 ┌──────────────┐
                 │  TEST-LOGIC  │
                 │    RESET     │
                 └──────┬───────┘
                        │ TMS=0
                 ┌──────▼───────┐
        ┌───────►│  RUN-TEST /  │◄───────┐
        │        │     IDLE     │        │
        │        └──┬────────┬──┘        │
        │ TMS=0     │        │ TMS=1     │
        │      ┌────▼───┐ ┌──▼─────┐     │
        │      │SELECT  │ │SELECT  │     │
        │      │  DR    │ │  IR    │     │
        │      └────┬───┘ └──┬─────┘     │
        │        ┌──▼───┐ ┌──▼─────┐     │
        │        │CAPTURE│ │CAPTURE│     │
        │        │  DR   │ │  IR  │      │
        │        └──┬────┘ └──┬─────┘    │
        │        ┌──▼───┐ ┌──▼─────┐     │
        │        │SHIFT │ │ SHIFT  │     │
        │        │  DR  │ │  IR    │     │
        │        └──┬───┘ └──┬─────┘     │
        │        ┌──▼───┐ ┌──▼─────┐     │
        │        │EXIT1 │ │ EXIT1  │     │
        │        └──┬───┘ └──┬─────┘     │
        │        ┌──▼───┐ ┌──▼─────┐     │
        └────────┤UPDATE│ │ UPDATE │     │
                 └──────┘ └────────┘     │
                        └───────────────┘
```

DR 路徑另外有 `PAUSE-DR`（`EXIT1 → PAUSE → EXIT2 → UPDATE`），可停在
shift 中間不結束掃描。IR 路徑也有對應的 `PAUSE-IR`。

只記三件事就夠用：

1. `TMS=1` 連打五次一定回到 RESET。
2. 要進 IR 就 `SELDR → SELIR`；要進 DR 就 `SELDR`。
3. **離開 SHIFT 一定要經過 EXIT1 → UPDATE**，否則剛才移進去的東西不會生效。

電氣上的約定：

- **TMS / TDI 在 TCK 上升緣取樣**
- **TDO 在 TCK 下降緣更新**，所以 host 是在上升緣之後才讀

---

## 6. 一次掃描長什麼樣

```text
IR：IDLE → SELDR → SELIR → CAPTURE-IR → SHIFT-IR × N → EXIT1-IR → UPDATE-IR → IDLE
DR：IDLE → SELDR → CAPTURE-DR → SHIFT-DR × N → EXIT1-DR → UPDATE-DR → IDLE
```

常見的省時走法（instr/2 也會用）：

```text
IR：... → UPDATE-IR → SELDR → CAPTURE-DR → SHIFT-DR ...
```

這樣不必回 IDLE 再進 DR，少幾個 clock。但**不能跳過 UPDATE**。

---

## 7. 多個 TAP 串成一條鏈

- TCK/TMS **並聯**給所有 TAP；TDI→TDO **串接**。
- IR 全部串成一個大 shift register，長度是**相加**：
  `10 bits = ICEPick 6 + CPU 4`。
- 沒用到的 TAP 用 BYPASS，只佔 **1 bit**，這樣鏈不會被拉長。
- 掃描值的排列：**最靠 TDO 的 TAP 放低位**。因為 LSB 先送進去，會走最遠。

```text
TDI ──► [ICEPick ir6] ──► [CPU ir4] ──► TDO
           高 6 bits        低 4 bits
```

> 用 `irscan` 時，值是「整條鏈」的串接值，不是單一 TAP 的值。
> 以本專案為例：ICEPick 是 always-first（最靠 TDI），CPU 在 TDO 側，
> 所以 `combined = cpu_ir | (0x00 << 4)`（CPU 在低 4 bits、ICEPick bypass
> 在高 6 bits）。

---

## 8. 對應到本專案

```python
tap.irscan(0x02, 6, end="IRPAUSE")          # 6-bit 指令 0x02 = ROUTER
tap.drscan(0xA0112048, 32, end="DRPAUSE")   # ROUTER 的 32-bit 資料
```

`irscan()` = `move_to("IRSHIFT")` → shift N bits → `move_to(end)`；途中經過
IREXIT1 / UPDATE-IR，所以指令會 latch。`drscan()` 同理走 DR 路徑。

鏈上的實際長度：

| 階段 | IR | DR |
|---|---|---|
| routing 前 | 6（只有 ICEPick） | 32（ROUTER / DSR） |
| routing 後 | 10 = 6 + 4 | 36 = 35（DPACC/APACC）+ 1（bypass） |

位元順序：

- IR：`cpu_ir` 在低 4 bits，ICEPick bypass（`0x00`）在高 6 bits。
- DR：35-bit packet 在低 35 bits，ICEPick bypass 在高 1 bit。

---

## 9. 四個常見坑

1. **少走 UPDATE**：shift 完直接回 IDLE 是最常見的錯；看起來有送，其實沒生效。
2. **多一個 clock**：多一個 bit 就會把整個欄位位移一格。本專案 `S` 命令的
   「最後一個 bit 同時拉高 TMS」就是為了解決這個。
3. **IR 長度寫錯**：6 寫成 5，指令會落在錯誤的 bit 位置，行為會像
   「有時好有時壞」。
4. **忘記 DR 讀取是 pipelined**：`Capture-DR` 在 shift 前就載入，所以第一
   次讀到的是上一次的結果；要讀新值必須再掃一次。

---

## 10. 名詞對照

| 縮寫 | 全名 | 中文 |
|---|---|---|
| TAP | Test Access Port | 測試存取埠 |
| TAP.7 | IEEE 1149.7 TAP | cJTAG 的 TAP |
| IR | Instruction Register | 指令暫存器 |
| DR | Data Register | 資料暫存器 |
| DSR | Data Shift Register | （ICEPick）資料移位暫存器 |
| TLR | Test-Logic-Reset | 測試邏輯重置狀態 |
| RTI | Run-Test/Idle | 執行／閒置狀態 |
| ZBS | Zero-Bit Scan | 零位元掃描（不進 Shift-DR） |
| SP / CP | Scan Packet / Check Packet | cJTAG 的掃描封包／檢查封包 |

延伸閱讀：`docs/cc2640-cjtag-reference.md`（CC2640 的 cJTAG 規格與
ICEPick 操作細節）。
