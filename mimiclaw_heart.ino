// MIMIClaw: 胸のハート
// ======================
// ATOM Lite の本体 LED（GPIO 27 の SK6812 が 1 個）を、
// ザリガニの状態に合わせて色とリズムで光らせる。
//
// Mac からシリアルで 1 文字送ると切り替わる:
//
//   b  待機        桃    ゆっくり鼓動
//   l  聞いている  水色  速い脈
//   t  考えている  橙    息をする
//   p  話している  緑    やわらかく揺れる
//   r  覚えている  紫    ゆっくり満ちる（学習中）
//   e  測っている  白    速い息（品質ゲート）
//   g  合格        緑    3回光って待機に戻る
//   x  不合格      赤    2回光って待機に戻る
//   s  点きっぱなし
//   o  消す
//
// 書き込み:
//   arduino-cli compile --fqbn esp32:esp32:m5stack_atom ~/mimiclaw_heart
//   arduino-cli upload --fqbn esp32:esp32:m5stack_atom:UploadSpeed=115200 \
//       -p /dev/cu.usbserial-89524B2B4F ~/mimiclaw_heart

#include <FastLED.h>

#define LED_PIN   27
#define NUM_LEDS  1

CRGB leds[NUM_LEDS];

char mode = 'b';
unsigned long t0 = 0;

// 状態ごとの色。布越しに見るので、青系は明るめ、赤系は少し落とす。
struct Tone { uint8_t r, g, b; };
Tone toneFor(char m) {
  switch (m) {
    case 'l': return {  0, 180, 255 };   // 水色 — 聞いている
    case 't': return {255, 140,   0 };   // 橙   — 考えている
    case 'p': return {  0, 255, 120 };   // 緑   — 話している
    case 'r': return {170,  60, 255 };   // 紫   — 覚えている
    case 'e': return {255, 255, 255 };   // 白   — 測っている
    case 'g': return {  0, 255,  80 };   // 緑   — 合格
    case 'x': return {255,  30,  30 };   // 赤   — 不合格
    default:  return {255,  40,  70 };   // 桃   — 待機
  }
}

void put(char m, float level) {
  if (level < 0) level = 0;
  if (level > 1) level = 1;
  Tone c = toneFor(m);
  leds[0] = CRGB(uint8_t(c.r * level), uint8_t(c.g * level), uint8_t(c.b * level));
  FastLED.show();
}

// ドクン・ドクン。1拍目を強く、2拍目を弱く。
float heartbeat(unsigned long ms, unsigned long period) {
  float t = float(ms % period) / float(period);
  if (t < 0.08) return t / 0.08;
  if (t < 0.20) return 1.0 - (t - 0.08) / 0.12;
  if (t < 0.28) return (t - 0.20) / 0.08 * 0.6;
  if (t < 0.40) return 0.6 - (t - 0.28) / 0.12 * 0.6;
  return 0.0;
}

// ゆっくり息をする。
float breathe(unsigned long ms, unsigned long period) {
  float t = float(ms % period) / float(period);
  return (1.0 - cos(t * 2 * PI)) / 2.0 * 0.8 + 0.1;
}

// ゆっくり満ちて、すっと消える。学習が進んでいる感じ。
float fill(unsigned long ms, unsigned long period) {
  float t = float(ms % period) / float(period);
  if (t < 0.85) return 0.15 + t / 0.85 * 0.85;
  return 1.0 - (t - 0.85) / 0.15;
}

// n 回光って、終わったら待機に戻る。合否の知らせ。
bool flash(unsigned long ms, int n, unsigned long each, float *out) {
  if (ms >= each * n) return true;            // 終わり
  float t = float(ms % each) / float(each);
  *out = t < 0.5 ? 1.0 : 0.0;
  return false;
}

void setup() {
  Serial.begin(115200);
  FastLED.addLeds<SK6812, LED_PIN, GRB>(leds, NUM_LEDS);
  FastLED.setBrightness(80);     // 布越しなので控えめから。0〜255
  t0 = millis();
  put('b', 0);
}

void loop() {
  if (Serial.available()) {
    char c = Serial.read();
    if (strchr("bltpregxso", c)) {
      mode = c;
      t0 = millis();
      Serial.print("mode=");
      Serial.println(mode);
    }
  }

  unsigned long ms = millis() - t0;
  float v = 0;

  switch (mode) {
    case 'b': put('b', heartbeat(ms, 1100)); break;   // 待機
    case 'l': put('l', heartbeat(ms,  600)); break;   // 聞いている
    case 't': put('t', breathe(ms, 2600));   break;   // 考えている
    case 'p': put('p', breathe(ms,  900));   break;   // 話している
    case 'r': put('r', fill(ms, 1800));      break;   // 覚えている
    case 'e': put('e', breathe(ms,  700));   break;   // 測っている

    case 'g':                                          // 合格 → 待機へ
      if (flash(ms, 3, 300, &v)) { mode = 'b'; t0 = millis(); }
      else put('g', v);
      break;

    case 'x':                                          // 不合格 → 待機へ
      if (flash(ms, 2, 500, &v)) { mode = 'b'; t0 = millis(); }
      else put('x', v);
      break;

    case 's': put('b', 1.0); break;
    case 'o': put('b', 0);   break;
  }

  delay(10);
}
