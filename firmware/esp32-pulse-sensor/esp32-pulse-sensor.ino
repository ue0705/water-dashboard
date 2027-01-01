// ESP32 pulse-counter → water-meter dashboard
//
// 從 YF-B10 類 Hall 流量計讀 pulse,換算成累積度數(m³),定期 POST 到
// NAS 上的 water-meter /api/ingest。斷電 pulse 不會掉(NVS),斷網 POST
// 不會丟(RAM queue)。
//
// 目標板:M5Stack Atom Lite(Arduino IDE 的 Board 選「M5Atom」)。
// 需要 Arduino IDE 2.x + esp32 board support >= 3.1(要有 rgbLedWrite)。
//
// 先複製 config.example.h → config.h 並填好自己的設定(baseline、METER_ID 等),
// 再複製 wifi_config.example.h → wifi_config.h 填 SSID/password,才能編譯。

#include <Arduino.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <esp_task_wdt.h>
#include "config.h"
#include "wifi_config.h"

// ---------------- 全域狀態 ----------------
Preferences prefs;                      // NVS(flash)持久化
volatile uint64_t g_pulse_count = 0;    // 從 NVS 復原後的累積 pulse
uint64_t g_saved_pulses = 0;            // NVS 裡目前的值,沒變就不重寫(省 flash 壽命)
portMUX_TYPE g_mux = portMUX_INITIALIZER_UNLOCKED;
unsigned long g_last_nvs_save_ms = 0;   // 上次把 pulse 寫 NVS 的時間
unsigned long g_last_post_ms = 0;       // 上次成功 POST 的時間

// 離線佇列:POST 失敗的讀數暫存在 RAM,下次再送
struct Queued { uint64_t pulses; uint32_t epoch; };
#define QUEUE_SIZE 24                   // 24 筆 × 5 min = 2 小時緩衝
Queued g_queue[QUEUE_SIZE];
int g_queue_head = 0, g_queue_len = 0;

// ---------------- Pulse 中斷 ----------------
void IRAM_ATTR onPulse() {
  portENTER_CRITICAL_ISR(&g_mux);
  g_pulse_count++;
  portEXIT_CRITICAL_ISR(&g_mux);
}

// 64-bit 在 32-bit CPU 上要分兩次讀,不鎖會讀到一半被中斷改掉
uint64_t readPulses() {
  portENTER_CRITICAL(&g_mux);
  uint64_t p = g_pulse_count;
  portEXIT_CRITICAL(&g_mux);
  return p;
}

// ---------------- NVS ----------------
void loadFromNvs() {
  prefs.begin("water", /*ro=*/false);
  g_saved_pulses = prefs.getULong64("pulses", 0);
  prefs.end();
  g_pulse_count = g_saved_pulses;
  Serial.printf("[NVS] 復原累積 pulse = %llu\n", g_saved_pulses);
}

void saveToNvs() {
  uint64_t p = readPulses();
  if (p == g_saved_pulses) return;
  prefs.begin("water", false);
  prefs.putULong64("pulses", p);
  prefs.end();
  g_saved_pulses = p;
}

// ---------------- 換算 ----------------
double cumulativeM3() {
  // 累積 m³ = baseline + (pulses / PULSES_PER_LITER / 1000)
  return BASELINE_M3 + (double)readPulses() / (double)PULSES_PER_LITER / 1000.0;
}

// ---------------- WiFi ----------------
void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.printf("[WiFi] 連線 %s ...", WIFI_SSID);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 20000) {
    delay(500); Serial.print(".");
    esp_task_wdt_reset();
  }
  Serial.println(WiFi.isConnected() ? " OK" : " 失敗(先跑,等重連)");
  if (WiFi.isConnected()) Serial.printf("[WiFi] IP = %s · RSSI = %d dBm\n",
                                        WiFi.localIP().toString().c_str(), WiFi.RSSI());
}

// ---------------- POST 到 NAS ----------------
// 回傳 true 代表 2xx;其餘(含網路錯)都算失敗,呼叫端把這筆放 queue。
bool postIngest(double m3) {
  if (!WiFi.isConnected()) { Serial.println("[POST] WiFi 沒連,放 queue"); return false; }
  HTTPClient http;
  http.setTimeout(8000);
  String url = String(DASHBOARD_URL) + "/api/ingest";
  http.begin(url);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("Authorization", String("Bearer ") + INGEST_TOKEN);
  char body[160];
  snprintf(body, sizeof(body), "{\"meter_id\":\"%s\",\"value\":%.3f}", METER_ID, m3);
  int code = http.POST(body);
  String resp = http.getString();
  http.end();
  bool ok = (code >= 200 && code < 300);
  Serial.printf("[POST] %s → %d %s\n", body, code, ok ? "OK" : resp.c_str());
  return ok;
}

// ---------------- 離線佇列 ----------------
void enqueue(uint64_t pulses) {
  if (g_queue_len >= QUEUE_SIZE) {
    // 滿了,丟掉最舊的(dashboard 收到最新累積值仍然正確,中間 gap 只是解析度變粗)
    g_queue_head = (g_queue_head + 1) % QUEUE_SIZE;
    g_queue_len--;
  }
  int idx = (g_queue_head + g_queue_len) % QUEUE_SIZE;
  g_queue[idx] = { pulses, (uint32_t)(millis() / 1000) };
  g_queue_len++;
  Serial.printf("[QUEUE] 加入第 %d 筆(pulses=%llu)\n", g_queue_len, pulses);
}

// 連線恢復時把 queue 裡最新那筆送出(舊的其實都被最新累積值蓋掉,不用一筆筆送)
void flushQueue() {
  if (g_queue_len == 0) return;
  int latest_idx = (g_queue_head + g_queue_len - 1) % QUEUE_SIZE;
  uint64_t p = g_queue[latest_idx].pulses;
  double m3 = BASELINE_M3 + (double)p / (double)PULSES_PER_LITER / 1000.0;
  if (postIngest(m3)) {
    Serial.printf("[QUEUE] 補送最新那筆成功,清掉 %d 筆\n", g_queue_len);
    g_queue_len = 0;
    g_queue_head = 0;
  }
}

// ---------------- LED ----------------
// Atom Lite 的燈是 SK6812(可定址 RGB),digitalWrite 點不亮,要用 rgbLedWrite。
// 有 WiFi:綠燈每秒切換;沒 WiFi:紅燈每 0.2 秒切換。只在狀態改變時才寫。
void updateLed(unsigned long now) {
  static int last = -1;
  bool online = WiFi.isConnected();
  bool on = (now / (online ? 1000 : 200)) & 1;
  int state = !on ? 0 : (online ? 1 : 2);
  if (state == last) return;
  last = state;
  rgbLedWrite(LED_PIN, state == 2 ? LED_BRIGHTNESS : 0, state == 1 ? LED_BRIGHTNESS : 0, 0);
}

// ---------------- setup ----------------
void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("\n=== water-meter pulse sensor 啟動 ===");
  Serial.printf("meter_id = %s · baseline = %.3f m³ · pulses/L = %u\n",
                METER_ID, BASELINE_M3, PULSES_PER_LITER);

  // 看門狗 30 秒內 loop() 沒跑就重開
  esp_task_wdt_config_t wdt = { .timeout_ms = 30000, .idle_core_mask = 0, .trigger_panic = true };
  esp_task_wdt_reconfigure(&wdt);  // Arduino core 3.x 已先初始化,再 init 會失敗並維持預設 5 秒
  esp_task_wdt_add(NULL);

  loadFromNvs();

  pinMode(PULSE_PIN, INPUT_PULLUP);
  attachInterrupt(PULSE_PIN, onPulse, FALLING);
  Serial.printf("[GPIO] pulse pin = %d (INPUT_PULLUP, FALLING)\n", PULSE_PIN);

  rgbLedWrite(LED_PIN, 0, 0, LED_BRIGHTNESS);  // 開機連線中:藍燈

  connectWifi();

  // 開機就先送一次,讓 dashboard 知道感測器還活著
  if (postIngest(cumulativeM3())) g_last_post_ms = millis();
}

// ---------------- loop ----------------
void loop() {
  esp_task_wdt_reset();
  unsigned long now = millis();

  // 60 秒存一次 NVS(斷電最多掉 1 分鐘的 pulse)
  if (now - g_last_nvs_save_ms > 60000) {
    saveToNvs();
    g_last_nvs_save_ms = now;
  }

  // 每 POST_INTERVAL_MS 送一次(預設 5 分鐘)
  if (now - g_last_post_ms > POST_INTERVAL_MS) {
    g_last_post_ms = now;
    if (!WiFi.isConnected()) {
      Serial.println("[WiFi] 沒連,嘗試重連");
      WiFi.reconnect();
    }
    double m3 = cumulativeM3();
    if (postIngest(m3)) {
      flushQueue();
    } else {
      enqueue(readPulses());
    }
  }

  updateLed(now);

  delay(50);
}
