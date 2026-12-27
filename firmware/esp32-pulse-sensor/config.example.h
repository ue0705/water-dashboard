// 複製成 config.h 再填,config.h 不要進 git。

#pragma once

// ---- 水表對應 ----
// 必須跟 NAS .env 的 WATER_METERS 裡的 id 一致(例:linkou)。
#define METER_ID "linkou"

// 裝好 sensor 當下的水表度數(m³)。水表不方便讀時,用最近一期帳單的本期指針,
// 加上之後的估計用量(平均每日用量 × 天數);下一期帳單出來再校正。
// 之後 ESP32 累加 pulse 都是「baseline + pulses」,斷電重開也是用這個基準。
// 要重新校準 baseline:改這行後重新燒錄 + 到 NAS 把 NVS 清掉(見 README「重置」節)。
#define BASELINE_M3 500.000

// ---- 感測器參數 ----
// YF-B10(1" / DN25)賣場標示約 476,個體誤差約 ±5%,裝好後用水桶實測校正(見 README)。
#define PULSES_PER_LITER 476u

// ---- 腳位 ----
// ESP32-C3 SuperMini:GPIO 10(安全、不是 strap pin);
// ESP32 DevKit V1:GPIO 27 比較穩。
// 都內建 pull-up,YF 系列 open-collector 輸出相容。
#define PULSE_PIN 10
#define LED_PIN   8    // ESP32-C3 SuperMini 內建 LED 是 GPIO 8(反相:LOW = 亮)

// ---- 上傳週期 ----
// 5 分鐘一次夠用(24 小時 = 288 筆,SQLite 一年 ~10 萬筆,無壓力)
#define POST_INTERVAL_MS (5UL * 60UL * 1000UL)

// ---- NAS dashboard ----
// 內網 URL;Bearer token 從 NAS 的 .env INGEST_TOKEN 複製過來。
#define DASHBOARD_URL "http://192.168.1.10:8790"
#define INGEST_TOKEN  "從NAS的.env複製INGEST_TOKEN的值貼在這"
