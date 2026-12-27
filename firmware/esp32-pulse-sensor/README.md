# ESP32 pulse-counter 韌體

把 YF-B10(或任何 Hall-effect 方波輸出的流量計)的 pulse 讀進 ESP32,
換算累積度數(m³),定期 POST 到 water-meter 儀表板的 `/api/ingest`。

## 推薦硬體

| 用途 | 推薦板 | 大約價 |
|---|---|---|
| 最便宜,藏天花板 | **ESP32-C3 SuperMini**(蝦皮/露天都有) | NT$ 150-200 |
| 想現場看瞬時流量 + 連線狀態 | **LILYGO T-Display-S3**(ESP32-S3 + 1.9" TFT) | NT$ 550-700 |
| 24×24mm 鋁殼 + Grove 免焊 | **M5Stack ATOM Lite / ATOM S3 Lite** | NT$ 300-450 |

預設 `config.example.h` 腳位是 ESP32-C3 SuperMini;換板改 `PULSE_PIN` 和 `LED_PIN`。

## 接線

選用 **帝江 B10-S**(YF-B10 的不鏽鋼版):G1 外牙、長 58mm、2~50 L/min、±5%、標示 595 pulse/L。
低於 2 L/min 不保證準,滴漏和馬桶微漏測不到。本體箭頭要對準水流方向。

共 3 條線:

| YF-B10 線色 | 接到 ESP32 |
|---|---|
| 紅(+5V) | 5V / VIN |
| 黑(GND) | GND |
| 黃(pulse) | **經分壓**再接 `PULSE_PIN`(ESP32-C3 預設 GPIO 10) |

- ESP32 的 USB-C 5V 可以直接餵 YF-B10,不用另外電源
- **黃線不能直接接 ESP32**:B10-S 規格標示高電位 >4.7V(5V 供電),ESP32 只能承受 3.3V。
  分壓:黃線 → 10kΩ → GPIO,GPIO → 20kΩ → GND。接 GPIO 前先用電表確認分壓後不超過 3.3V
- 長線(>1m)建議在 pulse 線末端並 0.1μF 陶瓷電容濾雜訊

## 燒錄步驟

1. **Arduino IDE 2.x** 安裝好,到 Boards Manager 裝 `esp32 by Espressif Systems`(>= 3.0)
2. clone 這個 repo,打開 `firmware/esp32-pulse-sensor/sensor.ino`
3. 複製 `config.example.h` → `config.h`,編輯:
   - `METER_ID`:跟 NAS `.env` 的 `WATER_METERS` 裡的 id 一致(例:`linkou`)
   - `BASELINE_M3`:裝 sensor 當下的水表度數(讀不到就用帳單指針推估,見 config 註解)
   - `PULSES_PER_LITER`:B10-S 先用 `570`,裝好再校正
   - `PULSE_PIN` / `LED_PIN`:依你的 ESP32 板型
   - `DASHBOARD_URL`:內網 NAS IP 加埠 8790
   - `INGEST_TOKEN`:從 NAS 的 `.env` 複製 `INGEST_TOKEN=` 的值
4. 複製 `wifi_config.example.h` → `wifi_config.h`,填家裡 WiFi SSID/密碼
5. Board 選「ESP32C3 Dev Module」(C3 SuperMini)或對應板型,Port 選那顆 ESP32
6. 按上傳 → 開 Serial Monitor @ 115200 看 log:
   ```
   === water-meter pulse sensor 啟動 ===
   meter_id = linkou · baseline = 500.000 m³ · pulses/L = 570
   [NVS] 復原累積 pulse = 0
   [GPIO] pulse pin = 10 (INPUT_PULLUP, FALLING)
   [WiFi] 連線 your-ssid ... OK
   [WiFi] IP = <ESP32 的 IP> · RSSI = -62 dBm
   [POST] {"meter_id":"linkou","value":500.000} → 201 OK
   ```

## 行為說明

- **Pulse 計數**:硬體中斷 `attachInterrupt(FALLING)`,完全不吃 CPU
- **持久化**:每 60 秒把累積 pulse 存 NVS(flash),斷電最多掉 1 分鐘
- **上傳**:每 5 分鐘(`POST_INTERVAL_MS`)POST 當前累積 m³ 到 `/api/ingest`
- **離線補送**:WiFi / NAS 斷線時,最新讀數放 RAM queue(可存 2 小時),連線恢復送最新那筆(dashboard 收到累積值,中間細節自動補齊)
- **LED 心跳**:有 WiFi 慢閃(1 Hz),斷 WiFi 快閃(5 Hz)
- **看門狗**:30 秒內 `loop()` 沒跑會自動重開

## 校準

水表不方便讀,所以用水桶量:

1. 全家停止用水,記下 Serial Monitor 或 dashboard 的度數
2. 用已知容量的水桶接水,總共至少 50 L(越多越準),等下一次 POST 再記一次度數
3. 算新的值:

```
新 PULSES_PER_LITER = 目前值 × (dashboard 增加的公升數 ÷ 實際接的公升數)
```

例:目前 570,接了 50 L,dashboard 增加 0.052 m³(52 L)→ 570 × 52 ÷ 50 ≈ 593。
水龍頭開到平常用水的大小,因為這顆在不同流量下的係數不一樣。
之後每期再跟台水帳單度數比對一次。

**改了係數要一起重置**:把 `BASELINE_M3` 改成 dashboard 目前的度數並清 NVS(見下節)。
不重置的話,舊 pulse 會用新係數重算,度數可能倒退而被標成「可疑」。

## 重置 baseline / NVS

要換水表或 baseline 讀錯要重設時,兩種方法:

1. **改 config.h 的 `BASELINE_M3` + 清 NVS**:
   ```cpp
   // 在 setup() 最前面臨時加這行,燒錄一次後再移除:
   prefs.begin("water", false); prefs.clear(); prefs.end();
   ```
2. **擦掉整個 ESP32 flash**(終極方法):
   ```bash
   esptool.py --port /dev/cu.usbmodem101 erase_flash
   ```
   然後重新燒 sensor.ino

## 故障排除

| 症狀 | 原因 / 解法 |
|---|---|
| Serial 一直 `[WiFi] 失敗` | SSID 或密碼錯;家裡 WiFi 不是 2.4 GHz(C3 只支援 2.4) |
| POST 都是 `401` | `INGEST_TOKEN` 跟 NAS `.env` 對不起來,或 header 格式錯 |
| POST 都是 `403` | NAS 的 `.env` 還沒設 `INGEST_TOKEN`,設好要重啟容器 |
| POST 都是 `400` | `METER_ID` 跟 NAS 的 `WATER_METERS` 對不上 |
| POST 都是 `connect refused` | NAS IP 錯、埠 8790 沒開、NAS 掛了 |
| LED 慢閃但讀數不動 | 感測器沒轉:水流低於 2 L/min(B10-S 最低限)或接線鬆 |
| 讀數暴衝 | pulse 線接到會 bounce 的腳位(例如 strap pin),改到 GPIO 10 以上 |

## 跟 gas_camera / taipower-ami 的關係

那兩個是用攝影機 + OCR 讀機械表盤(因為瓦斯表、舊電表沒電子介面)。
水表這套走的是 pulse 直連,因為我們裝的是**電子式 Hall 流量計**本來就有電訊號。
省掉 Pi、省掉 camera、省掉光源、省掉 OCR,直接 pulse → ESP32 → WiFi → NAS。
