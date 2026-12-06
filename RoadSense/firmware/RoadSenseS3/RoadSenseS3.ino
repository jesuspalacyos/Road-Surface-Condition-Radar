/* RoadSense S3 — Seeed XIAO ESP32-S3, Arduino ESP32 core 3.x.
   Combines the RoadView four-sensor sketch (ToF + ADXL335 + GPS + DHT temp/humidity)
   with the RoadMonitor Pi link:

     * USB serial  -> Raspberry Pi: one JSON line per reading ("road-v1"), ~10 Hz.
                      This is what the Pi dashboard / ship mode uses.
     * BLE         -> optional, same packets as RoadView-S3, so the standalone
                      RoadView.html page still works with this board.

   Human-readable messages on USB serial start with '#', so the Pi ignores them.

   Libraries (Library Manager): Adafruit VL53L0X, TinyGPSPlus (Mikal Hart),
   DHT sensor library (Adafruit) + Adafruit Unified Sensor.
   Board: XIAO_ESP32S3, "USB CDC On Boot: Enabled".

   Wiring (header labels, GPIO numbers in brackets):
     ADXL335 X/Y/Z -> D0/D1/D2 (1/2/3)     DHT DATA -> D3 (4)
     VL53L0X SDA/SCL -> D4/D5 (5/6)        GPS TX -> D7/RX (44), GPS RX open
   Research prototype, not a validated hazard detector. */
#include <Arduino.h>
#include <DHT.h>
#include <Wire.h>
#include <Adafruit_VL53L0X.h>
#include <TinyGPSPlus.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>
#include <atomic>
#include <math.h>

// ---- Temperature / humidity sensor -------------------------------------------
// DHT11 only reads 0..50 C, so it can never report a below-freezing value.
// For ice decisions a DHT22 (AM2302, -40..80 C) is strongly recommended.
#define DHT_TYPE DHT11            // change to DHT22 if that is your sensor
constexpr int DHT_PIN = 4;        // D3, GPIO4
DHT weather(DHT_PIN, DHT_TYPE);

// ---- Pins / constants -------------------------------------------------------
constexpr int AX = 1, AY = 2, AZ = 3, SDA_PIN = 5, SCL_PIN = 6, GPS_RX = 44;
constexpr float ZERO_MV = 1650.0f, MV_PER_G = 330.0f;   // nominal ADXL335 at 3.3 V
constexpr bool ENABLE_BLE = true;                       // false = USB only
constexpr uint32_t JSON_PERIOD_MS = 100;                // 10 Hz to the Pi
constexpr char SERVICE[] = "8e4b0001-7c43-4f58-90f0-7a5e90401a01";
constexpr char DATA[]    = "8e4b0002-7c43-4f58-90f0-7a5e90401a01";
constexpr char COMMAND[] = "8e4b0003-7c43-4f58-90f0-7a5e90401a01";

Adafruit_VL53L0X tof;
TinyGPSPlus gps;
HardwareSerial gpsSerial(1);
BLECharacteristic *dataChar = nullptr;
std::atomic<bool> connected{false}, restartAdvertising{false}, wantCalibration{false};

bool tofReady = false, tofValid = false, accelValid = false, accelCal = false, tofCal = false, calibrating = false;
bool weatherOK = false;
float tempC = NAN, humidity = NAN;
uint32_t lastTof = 0, lastAccel = 0, lastTx = 0, lastGpsTx = 0, calStart = 0, lastPoll = 0;
uint32_t lastWeather = 0, lastByte = 0, lastJson = 0;
uint16_t distanceMM = 65535, baselineMM = 65535;
float a[3] = {0}, resting[3] = {0}, sum[3] = {0}, sumSq[3] = {0}, peakG = 0;
float rangeSum = 0, rangeSq = 0;
unsigned accelSamples = 0, rangeSamples = 0;

class ServerEvents : public BLEServerCallbacks {
  void onConnect(BLEServer *) override { wantCalibration = false; connected = true; }
  void onDisconnect(BLEServer *) override { connected = false; restartAdvertising = true; }
};
class CommandEvents : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic *c) override {
    auto value = c->getValue();
    if (value.length() == 1 && value[0] == 'C') wantCalibration = true;
  }
};

void put16(uint8_t *b, int p, uint16_t n) { b[p] = n; b[p + 1] = n >> 8; }
void put32(uint8_t *b, int p, uint32_t n) { for (int i = 0; i < 4; i++) b[p + i] = n >> (8 * i); }
uint16_t positive(float value) { return (uint16_t)constrain(lroundf(value), 0L, 65534L); }
void send(uint8_t *b) { if (ENABLE_BLE && connected && dataChar) { dataChar->setValue(b, 20); dataChar->notify(); } }

void beginCalibration() {
  calibrating = true; accelCal = false; tofCal = false; calStart = millis();
  accelSamples = rangeSamples = 0; rangeSum = rangeSq = 0; peakG = 0;
  for (int i = 0; i < 3; i++) { sum[i] = 0; sumSq[i] = 0; }
  Serial.println("# Calibration: keep still, distance sensor pointing down at flat ground for 3 seconds.");
}
void finishCalibration() {
  calibrating = false;
  if (accelSamples >= 100) {
    float variance = 0;
    for (int i = 0; i < 3; i++) {
      resting[i] = sum[i] / accelSamples;
      variance += fmaxf(0, sumSq[i] / accelSamples - resting[i] * resting[i]);
    }
    float rest = sqrtf(resting[0] * resting[0] + resting[1] * resting[1] + resting[2] * resting[2]);
    accelCal = rest > 0.55f && rest < 1.55f && sqrtf(variance) < 0.10f;
  }
  if (rangeSamples >= 20) {
    float mean = rangeSum / rangeSamples;
    float sd = sqrtf(fmaxf(0, rangeSq / rangeSamples - mean * mean));
    tofCal = sd < 15;
    baselineMM = tofCal ? positive(mean) : 65535;
  }
  peakG = 0;
  Serial.printf("# Calibration done: acceleration=%s, distance=%s\n", accelCal ? "OK" : "retry", tofCal ? "OK" : "retry");
}

// One JSON line for the Pi. Unavailable values are null, never fabricated.
void sendJson(uint32_t now) {
  bool fix = gps.location.isValid() && gps.location.age() < 2500;
  bool speed = fix && gps.speed.isValid() && gps.speed.age() < 2500;
  bool sats = gps.satellites.isValid() && gps.satellites.age() < 3000;
  char buf[360];
  int n = snprintf(buf, sizeof buf, "{\"schema\":\"road-v1\",\"ms\":%lu", (unsigned long)now);
  if (tofValid) n += snprintf(buf + n, sizeof buf - n, ",\"tof_mm\":%u", distanceMM);
  else          n += snprintf(buf + n, sizeof buf - n, ",\"tof_mm\":null");
  if (accelValid) n += snprintf(buf + n, sizeof buf - n, ",\"ax\":%.3f,\"ay\":%.3f,\"az\":%.3f", a[0], a[1], a[2]);
  else            n += snprintf(buf + n, sizeof buf - n, ",\"ax\":null,\"ay\":null,\"az\":null");
  if (fix) n += snprintf(buf + n, sizeof buf - n, ",\"gps_fix\":true,\"lat\":%.7f,\"lon\":%.7f", gps.location.lat(), gps.location.lng());
  else     n += snprintf(buf + n, sizeof buf - n, ",\"gps_fix\":false");
  if (speed) n += snprintf(buf + n, sizeof buf - n, ",\"speed_kmh\":%.2f", gps.speed.kmph());
  if (sats)  n += snprintf(buf + n, sizeof buf - n, ",\"satellites\":%lu", (unsigned long)gps.satellites.value());
  n += snprintf(buf + n, sizeof buf - n, ",\"gps_serial\":%s", (lastByte && now - lastByte < 2500) ? "true" : "false");
  if (weatherOK) n += snprintf(buf + n, sizeof buf - n, ",\"temp_c\":%.1f,\"humidity_pct\":%.1f", tempC, humidity);
  else           n += snprintf(buf + n, sizeof buf - n, ",\"temp_c\":null,\"humidity_pct\":null");
  n += snprintf(buf + n, sizeof buf - n, ",\"temp_sensor\":\"%s\"}", DHT_TYPE == DHT22 ? "DHT22" : "DHT11");
  Serial.println(buf);
}

void setup() {
  Serial.begin(115200);  // never wait for Serial: must run on battery
  weather.begin();
  analogReadResolution(12);
  analogSetPinAttenuation(AX, ADC_11db); analogSetPinAttenuation(AY, ADC_11db); analogSetPinAttenuation(AZ, ADC_11db);
  pinMode(AX, INPUT); pinMode(AY, INPUT); pinMode(AZ, INPUT);  // no pulls on ADXL335 outputs
  gpsSerial.setRxBufferSize(2048);
  gpsSerial.begin(9600, SERIAL_8N1, GPS_RX, 43);
  if (ENABLE_BLE) {
    BLEDevice::init("RoadView-S3");
    BLEServer *server = BLEDevice::createServer(); server->setCallbacks(new ServerEvents());
    BLEService *service = server->createService(SERVICE);
    dataChar = service->createCharacteristic(DATA, BLECharacteristic::PROPERTY_NOTIFY);
    dataChar->addDescriptor(new BLE2902());
    auto command = service->createCharacteristic(COMMAND, BLECharacteristic::PROPERTY_WRITE);
    command->setCallbacks(new CommandEvents());
    service->start();
    auto advertising = BLEDevice::getAdvertising();
    advertising->addServiceUUID(SERVICE); advertising->setScanResponse(true); advertising->start();
  }
  Wire.begin(SDA_PIN, SCL_PIN); Wire.setClock(100000); Wire.setTimeOut(50);
  tofReady = tof.begin();
  if (tofReady) tofReady = tof.startRangeContinuous(50);
  Serial.printf("# RoadSense S3 ready. VL53L0X: %s. GPS 9600 baud. Temp sensor: %s on D3.\n",
                tofReady ? "ready" : "NOT FOUND", DHT_TYPE == DHT22 ? "DHT22" : "DHT11");
}

void loop() {
  uint32_t now = millis();
  while (gpsSerial.available()) { gps.encode(gpsSerial.read()); lastByte = now; }
  if (restartAdvertising.exchange(false)) BLEDevice::startAdvertising();
  if (wantCalibration.exchange(false)) beginCalibration();
  if (Serial.available() && Serial.read() == 'C') beginCalibration();
  now = millis();

  if (now - lastAccel >= 10) {  // ~100 Hz
    lastAccel = now; accelValid = true;
    const int pins[3] = {AX, AY, AZ};
    for (int i = 0; i < 3; i++) {
      uint32_t mv = 0; for (int j = 0; j < 4; j++) mv += analogReadMilliVolts(pins[i]); mv /= 4;
      if (mv < 150 || mv > 3100) accelValid = false;
      a[i] = ((float)mv - ZERO_MV) / MV_PER_G;
    }
    if (calibrating && accelValid) { accelSamples++; for (int i = 0; i < 3; i++) { sum[i] += a[i]; sumSq[i] += a[i] * a[i]; } }
    if (accelValid && accelCal) {
      float energy = 0; for (int i = 0; i < 3; i++) energy += (a[i] - resting[i]) * (a[i] - resting[i]);
      peakG = fmaxf(peakG, sqrtf(energy));
    }
  }

  bool fresh = false;
  if (tofReady && now - lastPoll >= 5) {
    lastPoll = now;
    if (tof.isRangeComplete()) {
      distanceMM = tof.readRangeResult();
      tofValid = tof.Status == VL53L0X_ERROR_NONE && tof.readRangeStatus() == 0 && distanceMM >= 30 && distanceMM <= 1200;
      lastTof = now; fresh = true;
      if (calibrating && tofValid) { rangeSamples++; rangeSum += distanceMM; rangeSq += (float)distanceMM * distanceMM; }
    }
  }
  if (now - lastTof >= 150) tofValid = false;
  if (calibrating && now - calStart >= 3000) finishCalibration();

  // ---- temperature / humidity every 2.5 s ----
  if (now - lastWeather >= 2500) {
    lastWeather = now;
    float rh = weather.readHumidity(), t = weather.readTemperature();
    weatherOK = isfinite(t) && isfinite(rh) && rh >= 0 && rh <= 100 &&
                (DHT_TYPE == DHT11 ? t >= 0 && t <= 50 : t >= -40 && t <= 80);
    tempC = weatherOK ? t : NAN; humidity = weatherOK ? rh : NAN;
    if (!weatherOK) Serial.println("# Temp sensor unavailable. Check type, D3, 3.3 V and pull-up.");
    uint8_t b[20] = {3, 1, (uint8_t)weatherOK, DHT_TYPE};
    put32(b, 4, now);
    if (weatherOK) { put16(b, 8, (uint16_t)(int16_t)lroundf(t * 10)); put16(b, 10, positive(rh * 10)); }
    send(b);
  }

  // ---- USB JSON to the Pi ----
  if (now - lastJson >= JSON_PERIOD_MS) { lastJson = now; sendJson(now); }

  // ---- BLE packets (RoadView format) ----
  if (fresh || now - lastTx >= 150) {
    lastTx = now; uint8_t b[20] = {1, 1, 0, 0};
    b[2] = (accelCal ? 1 : 0) | (tofReady ? 2 : 0) | (tofValid ? 4 : 0) | (accelValid ? 8 : 0) | (tofCal ? 16 : 0) | (calibrating ? 32 : 0);
    put32(b, 4, now); put16(b, 8, accelCal && accelValid ? positive(peakG * 1000) : 65535);
    put16(b, 10, tofValid ? distanceMM : 65535); put16(b, 12, tofCal ? baselineMM : 65535);
    for (int i = 0; i < 3; i++) put16(b, 14 + 2 * i, (uint16_t)(int16_t)constrain(lroundf(a[i] * 1000), -32768L, 32767L));
    send(b); peakG = 0;
  }
  if (now - lastGpsTx >= 500 && now - lastTx >= 10) {
    lastGpsTx = now; uint8_t b[20] = {2, 1, 0, 0};
    bool fix = gps.location.isValid() && gps.location.age() < 2500;
    bool speed = fix && gps.speed.isValid() && gps.speed.age() < 2500;
    bool serialOK = lastByte && now - lastByte < 2500;
    b[2] = (fix ? 1 : 0) | (speed ? 2 : 0) | (serialOK ? 4 : 0);
    b[3] = gps.satellites.isValid() && gps.satellites.age() < 3000 ? (uint8_t)constrain(gps.satellites.value(), 0UL, 254UL) : 255;
    put32(b, 4, now);
    put32(b, 8, fix ? (uint32_t)(int32_t)lround(gps.location.lat() * 1e7) : 0);
    put32(b, 12, fix ? (uint32_t)(int32_t)lround(gps.location.lng() * 1e7) : 0);
    put16(b, 16, speed ? positive(gps.speed.kmph() * 100) : 65535);
    put16(b, 18, fix ? gps.location.age() : 65535);
    send(b);
  }
  delay(1);
}
