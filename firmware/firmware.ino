// Elecrow DHE03921D. Pinout, RGB timings and power sequence from
// https://www.elecrow.com/wiki/2.1_Arduino_LVGL_Rotary_Guide.html
#include <Arduino_GFX_Library.h>
#include <Wire.h>
#include <hal/usb_serial_jtag_ll.h>
#include "deck.h"
#include "encoder.h"
#include "standby.h"
#include "swipe.h"
#include "wheel.h"
#include <esp_rom_crc.h>
#include <miniz.h>

Arduino_SWSPI bus(GFX_NOT_DEFINED, 16, 2, 1, GFX_NOT_DEFINED);
Arduino_ESP32RGBPanel panel(
  40, 7, 15, 41,
  46, 3, 8, 18, 17, 14, 13, 12, 11, 10, 9, 5, 45, 48, 47, 21,
  1, 10, 4, 20, 1, 10, 4, 20, 0, 12000000, false, 0, 0, 480 * 20);
Arduino_RGB_Display display(480, 480, &panel, 0, true, &bus, GFX_NOT_DEFINED,
                            st7701_type5_init_operations, sizeof(st7701_type5_init_operations));

constexpr uint32_t PIXELS = 480 * 480, LIMIT = 512 + PIXELS * 2;
constexpr int ROWS = 24, BANDS = 480 / ROWS;
uint16_t *pixels;  // Everything except the icons, which are drawn on top.
uint16_t *strip, *band, *spare;
uint8_t *packet;    // As received, compressed.
uint8_t *unpacked;
tinfl_decompressor *inflater;
uint32_t shown = 0, lastContact = 0;
bool touchOK = false;
volatile int rotation = 0;
int32_t turned = 0;  // Every click since boot, so the Mac can say which it has seen.
int lean = 0;
Swipe swipe;

// At most one of these is on. Each animates over its own part of the picture.
Deck deck;
Wheel wheel;
Orb orb;
Reader reader;
Deck knob;  // Only lends its ring marker to the wheel.
struct { char view; bool ready, snap; uint8_t count, index, size, y; int32_t seen; uint8_t slot[Deck::MOST]; uint16_t color[Deck::MOST]; } next;
struct Span { int16_t left, right; } dirty[BANDS];
bool painting = false, stripDirty = false;
Deck::Box marked;  // Where the marker is on the glass.
float lit = 180;   // How far the arc is lit on the glass.
struct { bool on; uint32_t began; int top, bottom; } entering;  // Rows of a new page fading in.
int drift = 14;  // How far new text moves up, or down if negative.
int rise = 0, reach = 212;  // How far below its place the new text is, and the radius that it stays within.
uint32_t glow = 32;         // Its brightness, up to 32.
uint32_t fadeSums[480];     // The same as rowSums, for rows that are fading in.
uint32_t ignored = 0;       // Skip the rest of the spin that left a menu. Zero when there is none.
uint32_t hold = 0;  // Keep a pressed choice on the glass until this time.
uint32_t slowest = 0;  // Longest icon frame since the last PING, in microseconds.

bool expander(uint8_t pins) {
  Wire.beginTransmission(0x21);
  Wire.write(pins);
  return Wire.endTransmission() == 0;
}

int touchX = 0, touchY = 0;

int fingers() {
  Wire.beginTransmission(0x15);
  Wire.write(0x02);  // CST8xx finger count
  if (Wire.endTransmission(false) || Wire.requestFrom(0x15, 5) != 5) return -1;
  uint8_t raw[5];
  for (uint8_t &b : raw) b = Wire.read();
  if ((raw[0] & 15) == 1) {
    touchX = (raw[1] & 15) << 8 | raw[2];
    touchY = max(((raw[3] & 15) << 8 | raw[4]) - 20, 0);  // Elecrow's correction for this glass.
  }
  return raw[0] & 15;
}

bool guiding = false;  // The standby screen is showing how to install the helper.

// Unpacks into its own memory, as a transfer from the Mac may be underway.
void standby(bool guide = false) {
  guiding = guide;
  shown = 0;
  deck.on = wheel.on = orb.on = reader.on = entering.on = painting = false;
  size_t in = guide ? sizeof GUIDE : sizeof WAITING, out = PIXELS * 2;
  uint16_t *art = (uint16_t*)ps_malloc(out);
  tinfl_init(inflater);
  if (art && tinfl_decompress(inflater, guide ? GUIDE : WAITING, &in, (uint8_t*)art, (uint8_t*)art, &out,
                              TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF) == TINFL_STATUS_DONE && out == PIXELS * 2)
    display.draw16bitRGBBitmap(0, 0, art, 480, 480);
  else display.fillScreen(0);
  free(art);
}

// The other core draws every second band of the wheel, or of text that is fading in.
SemaphoreHandle_t helpStart, helpDone;
int helpTop = 0;
bool helpFade = false;

void help(void *) {
  while (true) {
    xSemaphoreTake(helpStart, portMAX_DELAY);
    if (helpFade) for (int r = 0; r < ROWS; r++) rising(spare + r * 480, helpTop + r, 0, 480);
    else wheel.draw(spare, helpTop, helpTop + ROWS);
    xSemaphoreGive(helpDone);
  }
}

Encoder encoder;

uint8_t IRAM_ATTR phases() {
  return (digitalRead(42) << 1) | digitalRead(4);
}

void IRAM_ATTR turn() {
  rotation += encoder.update(phases());
}

void setup() {
  Serial.setRxBufferSize(49152);
  Serial.begin(115200);
  // A reset during a read can leave a chip holding the data line. Clock it free.
  pinMode(38, INPUT_PULLUP);
  pinMode(39, OUTPUT_OPEN_DRAIN);
  for (int i = 0; i < 18; i++) { digitalWrite(39, i & 1); delayMicroseconds(10); }
  Wire.begin(38, 39);
  Wire.setTimeOut(12);
  // PCF8574 pins 5 (switch) and 2 (touch IRQ) must stay released after reset.
  if (!expander(0xfa)) {
    while (true) { Serial.println("ERROR no PCF8574"); delay(1000); }
  }
  delay(100);
  expander(0xea); delay(120);
  expander(0xfa); delay(120);
  expander(0xfb); delay(100);
  expander(0xfa); delay(120);
  expander(0xfb); delay(120);
  expander(0xff); delay(120);
  pixels = (uint16_t*)ps_malloc(PIXELS * 2);
  packet = (uint8_t*)ps_malloc(LIMIT);
  deck.art = (uint16_t*)ps_calloc(Deck::SLOTS, Deck::ART * 2);
  wheel.art = (uint8_t*)ps_calloc(Wheel::SLOTS, Wheel::ART);
  reader.art = (uint8_t*)ps_malloc(Reader::WIDTH * Reader::ROWS);
  reader.back = (uint8_t*)ps_malloc(Reader::WIDTH * Reader::ROWS);
  strip = (uint16_t*)malloc(Deck::WIDTH * Deck::HEIGHT * 2);
  band = (uint16_t*)malloc(480 * ROWS * 2);
  spare = (uint16_t*)malloc(480 * ROWS * 2);  // malloc aligns to words, as push needs.
  unpacked = (uint8_t*)ps_malloc(LIMIT);
  inflater = (tinfl_decompressor*)malloc(sizeof(tinfl_decompressor));
  if (!pixels || !packet || !unpacked || !inflater || !deck.art || !wheel.art || !reader.art || !reader.back || !strip || !band || !spare || !display.begin()) {
    while (true) { Serial.println("ERROR panel or PSRAM"); delay(1000); }
  }
  bus.beginWrite();
  bus.writeCommand(0x36);
  bus.write(0x08);
  bus.endWrite();
  helpStart = xSemaphoreCreateBinary();
  helpDone = xSemaphoreCreateBinary();
  xTaskCreatePinnedToCore(help, "help", 6144, nullptr, 1, nullptr, 0);
  standby();
  ledcAttach(6, 5000, 8);
  ledcWrite(6, 190);
  expander(0xf7);
  touchOK = fingers() >= 0;
  pinMode(42, INPUT);
  pinMode(4, INPUT);
  encoder.begin(phases());
  attachInterrupt(42, turn, CHANGE);
  attachInterrupt(4, turn, CHANGE);
}

// Drag length for one step. Lists follow the finger, and other pages turn over. Zero ignores drags.
int stride() {
  if (reader.on) return reader.step;
  if (wheel.on) return 56;
  return deck.on || orb.on || !shown ? 0 : 100;
}

float pull() { return swipe.dragging && stride() ? swipe.lean(stride()) : lean * .3f; }

void leave(uint32_t now) {
  wheel.leave();
  hold = now + 110;  // Finish most of the slide before the next page.
}

void step(int delta) {
  const uint32_t now = millis();
  if (ignored && (int32_t)(now - ignored) < 0) { ignored = now + 250; return; }
  ignored = 0;
  if (wheel.on && wheel.leaving) return;
  if (wheel.on && wheel.leaves(delta)) {
    Serial.println("LEAVE");
    leave(now);
    ignored = now + 300;
    return;
  }
  turned += delta;
  if (wheel.on) wheel.turn(delta);
  else if (reader.on) reader.turn(delta);
  else deck.turn(delta);
  Serial.printf("TURN %d %ld\n", delta, (long)turned);
}

// Fill the choice right away if it finishes something.
void choose(uint32_t now) {
  if (!wheel.on || wheel.leaving) return;
  if (wheel.flags[wheel.target] & Wheel::LEAVES) return leave(now);
  if (!(wheel.flags[wheel.target] & Wheel::COMMITS)) return;
  wheel.commit();
  hold = now + 130;
}

// Defer a touch until release. Pressing the whole display often touches it too.
void inputs() {
  static bool raw, pressed, touched, cancelled;
  static uint32_t sampled, changed, released, started, clickFrame, pressedAt, felt, swiped;
  uint32_t now = millis();
  noInterrupts();
  int delta = rotation;
  rotation = 0;
  lean = encoder.travel;
  interrupts();
  if (delta) {
    cancelled = true;
    step(delta);
  }
  if (now - sampled < 10) return;
  sampled = now;
  if (Wire.requestFrom(0x21, 1) != 1) return;
  bool down = !(Wire.read() & 32);
  if (down != raw) {
    raw = down;
    changed = now;
    if (down) { clickFrame = shown; cancelled = false; }
    wheel.down = down;
  }
  if (raw != pressed && now - changed > 30) {
    pressed = raw;
    pressedAt = now;
    if (!pressed && !cancelled && clickFrame && shown == clickFrame) {
      Serial.printf("OPEN %lu\n", (unsigned long)shown);
      choose(now);
    }
  }
  // Holding acts right away, and then the release does nothing. Choices always wait for the release.
  if (pressed && raw && !cancelled && !wheel.on && now - pressedAt >= 500 && clickFrame && shown == clickFrame) {
    cancelled = true;
    Serial.printf("HOLD %lu\n", (unsigned long)shown);
  }
  if (pressed || raw || delta) { touched = false; swipe = {}; released = now; return; }
  if (!touchOK || now - released < 200) return;
  int n = fingers();
  const int length = stride();
  if (n == 1 && !touched) {
    touched = true;
    started = felt = now;
    swipe.begin(touchX, touchY);
  } else if (n == 1 && length) {
    int steps = swipe.move(touchX, touchY, now - felt, length);
    // Turning past the end of a menu leaves it. Swiping only stops there.
    if (wheel.on) steps = wheel.within(wheel.target + steps) - wheel.target;
    felt = now;
    if (steps) step(steps);
    // One drag changes to one other message at most.
    if (reader.on && reader.leaving) swipe.spent = true;
  }
  if (n == 0 && touched) {
    touched = false;
    if (swipe.dragging) {
      // A flick stops at the end of the list. It never opens another message.
      const Stops *list = wheel.on ? (Stops*)&wheel : reader.on ? (Stops*)&reader : nullptr;
      const int more = length ? swipe.end(length) : 0;
      swipe = {};
      const int steps = list && list->count ? list->within(list->target + more) - list->target : 0;
      if (steps) step(steps);
      swiped = now;
      return;
    }
    // A finger that skips while swiping must not count as a tap.
    if (now - started >= 20 && now - started < 700 && started - swiped > 200) {
      Serial.printf("TAP %d %d\n", touchX, touchY);
      if (wheel.above) choose(now);  // A tap chooses in menus, but leaves a question.
    }
    released = now;
  }
}

// Return the size after decompression, or zero if the data is damaged.
uint32_t inflate(uint32_t bytes) {
  size_t in = bytes, out = LIMIT;
  tinfl_init(inflater);
  const tinfl_status status = tinfl_decompress(inflater, packet, &in, unpacked, unpacked, &out,
                                               TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF);
  return status == TINFL_STATUS_DONE && out >= 514 && !(out & 1) ? out : 0;
}

// A 256-entry BGR565 palette followed by (run length, palette index) pairs. In
// a delta, index 255 keeps the pixels and a zero length skips 256 at a time.
bool decode(uint16_t *to, uint32_t total, uint32_t bytes, bool delta) {
  uint16_t *palette = (uint16_t*)unpacked;
  uint32_t pos = 0;
  for (uint32_t i = 512; i < bytes; i += 2) {
    const uint32_t length = unpacked[i], index = unpacked[i + 1];
    const bool skip = delta && (!length || index == 255);
    uint32_t end = pos + (length || !delta ? length : index * 256);
    if (end > total || end == pos) return false;
    if (skip) { pos = end; continue; }
    if (delta) {
      for (uint32_t y = pos / 480; y <= (end - 1) / 480; y++) {
        const int left = y == pos / 480 ? pos % 480 : 0;
        const int right = y == (end - 1) / 480 ? (end - 1) % 480 + 1 : 480;
        auto &d = dirty[y / ROWS];
        if (left < d.left) d.left = left;
        if (right > d.right) d.right = right;
      }
    }
    while (pos < end) to[pos++] = palette[index];
  }
  return pos == total;
}

extern uint32_t rowSums[Reader::HEIGHT];

bool marking() { return deck.on || wheel.on || reader.on; }

bool gauging() { return reader.on || (wheel.on && wheel.gauge); }

float &filled() { return reader.on ? reader.filled : wheel.filled; }

const Deck &marker() {
  if (deck.on) return deck;
  knob.count = 1;
  knob.position = 0;
  knob.color[0] = Deck::pack(wheel.accent);
  knob.ring = wheel.heading();
  return knob;
}

// Draw what shows the place in a list: a marker on the ring, or the light in the arc.
void mark(uint16_t *rows, const Deck::Box &area) {
  if (gauging()) Wheel::shade(rows, area, filled());
  else if (marking()) marker().drawMarker(rows, area);
}

// The part of the screen that is drawn on top of the picture.
Deck::Box live() {
  if (deck.on) return {Deck::LEFT, Deck::TOP, Deck::LEFT + Deck::WIDTH, Deck::TOP + Deck::HEIGHT};
  if (wheel.on) return {Wheel::LEFT, wheel.top, Wheel::LEFT + Wheel::WIDTH, wheel.top + Wheel::HEIGHT};
  if (reader.on) return {Reader::LEFT, Reader::TOP, Reader::LEFT + Reader::WIDTH, Reader::TOP + Reader::HEIGHT};
  if (orb.on) return {Orb::LEFT, Orb::TOP, Orb::LEFT + Orb::WIDTH, Orb::TOP + Orb::HEIGHT};
  return {0, 0, 0, 0};
}

void soil(const Deck::Box &box) {
  for (int y = box.top; y < box.bottom; y++) {
    Span &d = dirty[y / ROWS];
    d.left = min<int>(d.left, box.left);
    d.right = max<int>(d.right, box.right);
  }
}

void enter(int top, int bottom, int radius = 212) {
  reach = radius;
  rise = drift = 14;
  glow = 0;
  memset(fadeSums, 0, sizeof fadeSums);
  entering.on = true;
  entering.began = millis();
  entering.top = top;
  entering.bottom = bottom;
}

void blit(int left, int top, int right, int height) {
  if (left >= right) return;
  for (int r = 0; r < height; r++)
    memcpy(band + r * (right - left), pixels + (top + r) * 480 + left, (right - left) * 2);
  mark(band, {left, top, right, top + height});
  display.draw16bitRGBBitmap(left, top, band, right - left, height);
}

uint8_t staged[20 + Wheel::SLOTS * 2];

void readWheel() {
  uint16_t place[2], color[4];
  int32_t seen;
  memcpy(place, staged + 4, 4);
  memcpy(&seen, staged + 8, 4);
  memcpy(color, staged + 12, 8);
  wheel.count = staged[0];
  wheel.above = staged[2];
  wheel.gauge = staged[2] == 2;
  wheel.top = place[0];
  wheel.focus = place[1];
  wheel.accent = Deck::spread(color[0]);
  wheel.fill = Deck::spread(color[1]);
  wheel.quiet = Deck::spread(color[2]);
  wheel.white = Deck::spread(color[3]);
  for (int i = 0; i < wheel.count; i++) {
    wheel.slot[i] = staged[20 + i * 2];
    wheel.flags[i] = staged[21 + i * 2];
  }
  const bool fresh = staged[3];
  // Clicks the Mac had not heard about yet still count.
  wheel.place(staged[1] + (turned - seen), fresh);
  wheel.flashed = 0;
  if (!fresh) return;
  wheel.enter();
  enter(24, wheel.top, wheel.gauge ? Wheel::INNER : 212);
}

struct __attribute__((packed)) Pages { uint16_t rows, step; uint8_t count, index, fresh, spare; int32_t seen; uint16_t first, last, white, more; } pages;
bool wasReading = false;

void openReader() {
  reader.rows = pages.rows;
  reader.step = pages.step;
  reader.count = pages.count;
  reader.white = Deck::spread(pages.white);
  reader.first = pages.first / 10.f;
  reader.last = pages.last / 10.f;
  reader.place(pages.index + (turned - pages.seen), pages.fresh);
  reader.more = pages.more;
  reader.open(pages.fresh, pages.fresh == 2 ? -1 : 1);
  if (pages.fresh && !wasReading) enter(24, Reader::TOP, Wheel::INNER);
}

bool paint(uint32_t bytes, bool delta) {
  for (Span &d : dirty) d = delta ? Span{480, 0} : Span{0, 480};
  if (!decode(pixels, PIXELS, bytes, delta)) return false;
  const bool was = marking(), gauged = gauging();
  const Deck::Box before = live();
  const char view = next.ready ? next.view : 0;
  const bool menu = wheel.on && wheel.above, page = wheel.on || reader.on || orb.on;
  const float light = gauged ? filled() : 180, heading = gauged ? light : wheel.heading();
  const bool same = view == 'K' ? deck.on : view == 'W' ? wheel.on : view == 'R' ? reader.on : view == 'O' && orb.on;
  deck.on = deck.on && view == 'K';
  wheel.on = view == 'W';
  wasReading = reader.on;
  reader.on = view == 'R';
  orb.on = orb.on && view == 'O';
  if (entering.on && !same) {
    // Draw what the fade had not finished.
    entering.on = false;
    glow = 32;
    rise = 0;
    soil({0, entering.top, 480, entering.bottom});
  }
  if (view == 'K') {
    deck.count = next.count;
    memcpy(deck.slot, next.slot, next.count);
    memcpy(deck.color, next.color, next.count * 2);
    deck.goalSize = next.size;
    deck.goalY = next.y;
    // Clicks the Mac had not heard about yet still count.
    deck.place(next.index + (turned - next.seen), next.snap);
    if (page) enter(Deck::TOP + Deck::HEIGHT, 408, 196);  // Clear of the status along the edge.
    if (menu) {
      rise = drift = -14;  // Follow the menu, which slid down.
      // Grow the icon from its size in the menu, and bring the marker along.
      deck.size = 40;
      deck.y = Deck::TOP + 20;
      deck.ring = heading;
    }
  } else if (view == 'W') {
    readWheel();
  } else if (view == 'R') {
    openReader();
  } else if (view == 'O') {
    orb.set(next.count, Deck::spread(next.color[0]));
    if (next.snap) enter(Orb::TOP + Orb::HEIGHT, 384);
  }
  if (gauging()) filled() = light;  // Carry on from the last page, or light up from the start.
  if (!gauged) lit = 180;
  // The arc and the marker change pixels that both pictures may share.
  if (gauging() != gauged) soil({0, 0, 480, 264});
  if (marking() && (!was || gauged)) marked = marker().markerBox();
  stripDirty = true;
  next.ready = false;
  if (was && !gauged && !marking()) soil(marked);
  const Deck::Box after = live();
  if (memcmp(&before, &after, sizeof after)) {
    soil(before);
    memset(rowSums, 0, sizeof rowSums);
  }
  return painting = true;
}

// Paint one band per call so the icons keep moving in between.
void paintBand() {
  const Deck::Box area = live();
  for (int i = 0; i < BANDS; i++) {
    auto &d = dirty[i];
    if (d.left >= d.right) continue;
    const int top = i * ROWS;
    if (entering.on && top >= entering.top && top < entering.bottom) {
      // The fade draws these rows.
    } else if (top >= area.top && top < area.bottom) {
      blit(d.left, top, min<int>(d.right, area.left), ROWS);
      blit(max<int>(d.left, area.right), top, d.right, ROWS);
      stripDirty = true;
    } else blit(d.left, top, d.right, ROWS);
    d = {480, 0};
    return;
  }
  painting = false;
  Serial.printf("ACK %lu\n", (unsigned long)shown);
}

// Copy part of a row of the page, while it rises into place. The ring stays put.
void rising(uint16_t *to, int y, int left, int width) {
  const uint16_t *from = pixels + y * 480;
  const int half = root(reach * reach - (y - 240) * (y - 240));  // Zero above the circle.
  const int a = max(left, 240 - half), b = min(left + width, 240 + half);
  if (!entering.on || glow >= 32 || a >= b) { memcpy(to, from + left, width * 2); return; }
  // This memory is slow, so read each pixel only once.
  memcpy(to, from + left, (a - left) * 2);
  memcpy(to + b - left, from + b, (left + width - b) * 2);
  uint16_t *text = to + a - left;
  if (y + rise < entering.bottom) memcpy(text, from + rise * 480 + a, (b - a) * 2);
  else memset(text, 0, (b - a) * 2);
  for (int x = 0; x < b - a; x++) if (text[x]) text[x] = Deck::pack(Deck::mix(0, Deck::spread(text[x]), glow));
}

uint32_t rowSums[Reader::HEIGHT];  // What each row of the wheel or message last looked like. Zero is unknown.

// Copying to the glass is slow, so send only the rows that changed.
void push(const uint16_t *rows, int top, int left, int width, uint32_t *sums) {
  int first = -1;
  for (int r = 0; r <= ROWS; r++) {
    bool changed = false;
    if (r < ROWS) {
      const uint32_t *p = (const uint32_t*)(rows + r * width);
      uint32_t sum = 1;
      for (int i = 0; i < width / 2; i++) sum = (sum ^ p[i]) * 16777619;
      sum |= 1;
      uint32_t &old = sums[r];
      changed = sum != old;
      old = sum;
    }
    if (changed && first < 0) first = r;
    if (!changed && first >= 0) {
      display.draw16bitRGBBitmap(left, top + first, (uint16_t*)rows + first * width, width, r - first);
      first = -1;
    }
  }
}

void push(const uint16_t *rows, int top) {
  const Deck::Box area = live();
  push(rows, top, area.left, area.right - area.left, rowSums + top - area.top);
}

void fade() {
  const float at = ease((millis() - entering.began) / 240.f);
  rise = (1 - at) * drift;
  glow = at * 32;
  helpFade = true;
  for (int top = entering.top; top < entering.bottom; top += ROWS * 2) {
    const bool both = top + ROWS < entering.bottom;
    if (both) {
      helpTop = top + ROWS;
      xSemaphoreGive(helpStart);
    }
    for (int r = 0; r < ROWS; r++) rising(band + r * 480, top + r, 0, 480);
    if (both) xSemaphoreTake(helpDone, portMAX_DELAY);
    for (int y = top; y <= top + ROWS && y < entering.bottom; y += ROWS) {
      uint16_t *rows = y == top ? band : spare;
      mark(rows, {0, y, 480, y + ROWS});
      push(rows, y, 0, 480, fadeSums + y);
    }
  }
  helpFade = false;
  entering.on = glow < 32;
}

// Redraw only the part of the arc that the light passed over since the last frame.
void sweep(bool faded) {
  const float now = filled();
  if (lit == now) return;
  const float from = max(min(lit, now) - 2, 178.f), to = min(max(lit, now) + 3, 362.f);
  lit = now;
  const Deck::Box area = live();
  Span part[BANDS][2];  // Left and right of the middle.
  for (auto &p : part) p[0] = p[1] = {480, 0};
  for (float at = from; at < to + 1; at++) {
    const float c = cosf(at * (float)M_PI / 180), s = sinf(at * (float)M_PI / 180);
    const int a = 240 + c * Wheel::INNER, b = 240 + c * Wheel::OUTER;
    const int low = 240 + s * Wheel::OUTER - 4, high = 240 + s * Wheel::INNER + 4;
    for (int i = max(low, 0) / ROWS; i <= min(high, 239) / ROWS; i++) {
      Span &p = part[i][c > 0];
      p.left = max(min<int>(p.left, min(a, b) - 4), 0);
      p.right = min(max<int>(p.right, max(a, b) + 4), 480);
    }
  }
  for (int i = 0; i * ROWS < 240; i++) {
    const int top = i * ROWS;
    if (faded && top >= entering.top && top < entering.bottom) continue;  // The fade drew these rows.
    if (top >= area.top) {  // Stay clear of the choices or the message.
      part[i][0].right = min<int>(part[i][0].right, area.left);
      part[i][1].left = max<int>(part[i][1].left, area.right);
    }
    for (const Span &p : part[i]) blit(p.left, top, p.right, ROWS);
  }
}

void animate() {
  static uint32_t last, finished;
  const uint32_t now = millis();
  // Leave time between frames, or a spin would hold up the next title.
  if (!(deck.on || wheel.on || orb.on || reader.on) || now - last < 14 || now - finished < 6) return;
  const float seconds = min<uint32_t>(now - last, 40) / 1000.f;
  last = now;
  const bool moved = deck.on ? deck.advance(seconds, lean * .3f)
    : wheel.on ? wheel.advance(seconds, pull()) : reader.on ? reader.advance(seconds, pull()) : orb.advance(seconds);
  if (!moved && !stripDirty && !entering.on) return;
  stripDirty = false;
  const uint32_t began = micros();
  const bool faded = entering.on;
  if (faded) fade();
  if (orb.on) {
    for (int y = Orb::TOP; y < Orb::TOP + Orb::HEIGHT; y += ROWS) {
      orb.draw(band, y, y + ROWS);
      display.draw16bitRGBBitmap(Orb::LEFT, y, band, Orb::WIDTH, ROWS);
    }
    slowest = max<uint32_t>(slowest, micros() - began);
    finished = millis();
    return;
  }
  // Each area is composed off screen, so moving the marker does not flicker.
  if (gauging()) sweep(faded);
  else if (marking()) {
  const Deck::Box box = marker().markerBox();
  Deck::Box both = {min(box.left, marked.left), min(box.top, marked.top),
                    max(box.right, marked.right), max(box.bottom, marked.bottom)};
  if ((both.right - both.left) * (both.bottom - both.top) <= 480 * ROWS)
    blit(both.left, both.top, both.right, both.bottom - both.top);
  else for (const Deck::Box &b : {marked, box}) blit(b.left, b.top, b.right, b.bottom - b.top);
  marked = box;
  }
  if (reader.on) {
    for (int y = Reader::TOP; y < Reader::TOP + Reader::HEIGHT; y += ROWS) {
      reader.draw(band, y, y + ROWS);
      push(band, y);
    }
    slowest = max<uint32_t>(slowest, micros() - began);
    finished = millis();
    return;
  }
  if (wheel.on) {
    const int end = wheel.top + Wheel::HEIGHT;
    for (int y = wheel.top; y < end; y += ROWS * 2) {
      const bool both = y + ROWS < end;
      if (both) {
        helpTop = y + ROWS;
        xSemaphoreGive(helpStart);
      }
      wheel.draw(band, y, y + ROWS);
      if (both) xSemaphoreTake(helpDone, portMAX_DELAY);
      push(band, y);
      if (both) push(spare, y + ROWS);
    }
    slowest = max<uint32_t>(slowest, micros() - began);
    finished = millis();
    return;
  }
  for (int r = 0; r < Deck::HEIGHT; r++)
    rising(strip + r * Deck::WIDTH, Deck::TOP + r, Deck::LEFT, Deck::WIDTH);
  deck.drawMarker(strip, {Deck::LEFT, Deck::TOP, Deck::LEFT + Deck::WIDTH, Deck::TOP + Deck::HEIGHT});
  deck.draw(strip);
  display.draw16bitRGBBitmap(Deck::LEFT, Deck::TOP, strip, Deck::WIDTH, Deck::HEIGHT);
  slowest = max<uint32_t>(slowest, micros() - began);
  finished = millis();
}

bool readDeck(uint32_t bytes) {
  next.count = packet[0];
  if (!next.count || next.count > Deck::MOST || bytes != 9u + next.count * 3) return false;
  next.index = packet[1];
  next.size = packet[2];
  next.y = packet[3];
  memcpy(&next.seen, packet + 4, 4);
  next.snap = packet[8];
  memcpy(next.slot, packet + 9, next.count);
  memcpy(next.color, packet + 9 + next.count, next.count * 2);
  for (int i = 0; i < next.count; i++) if (next.slot[i] >= Deck::SLOTS) return false;
  next.view = 'K';
  return next.ready = true;
}

// The choices take effect together with the picture that follows them.
bool stageWheel(uint32_t bytes) {
  if (bytes < 22 || !packet[0] || packet[0] > Wheel::SLOTS || bytes != 20u + packet[0] * 2) return false;
  for (int i = 0; i < packet[0]; i++) {
    const uint8_t slot = packet[20 + i * 2];
    if (slot >= Wheel::SLOTS || !wheel.text[slot].wide) return false;
  }
  if (packet[4] % ROWS || packet[5] || packet[4] + Wheel::HEIGHT > 480) return false;
  memcpy(staged, packet, bytes);
  next.view = 'W';
  return next.ready = true;
}

bool stageReader(uint32_t bytes) {
  if (bytes != sizeof pages) return false;
  memcpy(&pages, packet, sizeof pages);
  if (!pages.count || !pages.rows || pages.rows > Reader::ROWS) return false;
  next.view = 'R';
  return next.ready = true;
}

bool stageOrb(uint32_t bytes) {
  if (bytes != 4 || packet[0] > Orb::FAILED) return false;
  next.count = packet[0];
  next.snap = packet[1];
  memcpy(next.color, packet + 2, 2);
  next.view = 'O';
  return next.ready = true;
}

bool readIcon(uint32_t slot, uint32_t bytes) {
  if (!decode(deck.icon(slot), Deck::ICON * Deck::ICON, bytes, false)) return false;
  deck.shrink(slot);
  return true;
}

// The USB port can miss that a line is waiting, which holds up an ACK until the next
// one. Remind it until the Mac answers.
void nudge() {
  static uint32_t last;
  if (millis() - last < 20) return;
  last = millis();
  usb_serial_jtag_ll_txfifo_flush();
  usb_serial_jtag_ll_ena_intr_mask(USB_SERIAL_JTAG_INTR_SERIAL_IN_EMPTY);
}

void loop() {
  static char line[64];
  static char kind;
  static uint32_t used, bytes, id, base, crc, received, lastByte;
  inputs();
  animate();
  nudge();
  if (painting) { paintBand(); return; }
  if (bytes && !hold && millis() - lastByte > 1200) { bytes = 0; Serial.println("NACK"); }
  if (shown && millis() - lastContact > 15000) standby();
  // An installed helper answers within seconds of power on.
  if (!shown && !guiding && !bytes && millis() - lastContact > 10000) standby(true);
  if (hold && (int32_t)(millis() - hold) < 0) { delay(1); return; }
  hold = 0;
  if (!Serial.available()) { delay(1); return; }
  lastByte = millis();
  if (bytes) {
    // Read in small pieces, so a large transfer cannot hold up the icons.
    received += Serial.read(packet + received, min(min(bytes - received, (uint32_t)Serial.available()), (uint32_t)8192));
    if (received == bytes) {
      bool ok = esp_rom_crc32_le(0, packet, bytes) == crc;
      if (ok && kind == 'K') ok = readDeck(bytes);
      else if (ok && kind == 'W') ok = stageWheel(bytes);
      else if (ok && kind == 'R') ok = stageReader(bytes);
      else if (ok && kind == 'O') ok = stageOrb(bytes);
      else if (ok) {
        const uint32_t size = inflate(bytes);
        if (!size) ok = false;
        else if (kind == 'I') ok = readIcon(id, size);
        else if (kind == 'P') ok = reader.load(id, unpacked, size);
        else if (kind == 'T') ok = wheel.load(id, unpacked, size);
        else ok = (kind == 'F' || base == shown) && paint(size, kind == 'D');
      }
      if (ok) {
        lastContact = millis();
        // The ACK follows once the whole picture is on the glass.
        if (painting) shown = id;
      } else {
        next.ready = false;
        Serial.println("NACK");
      }
      bytes = 0;
    }
    return;
  }
  char c = 0;
  while (Serial.available() && (c = Serial.read()) != '\n')
    if (used < sizeof(line) - 1) line[used++] = c;
  if (c != '\n') return;
  line[used] = 0;
  used = 0;
  received = 0;
  if (!strcmp(line, "PING")) {
    lastContact = millis();
    Serial.printf("DIAL1 %lu touch=%d psram=%u stops=00/11 ab=%d deck=6 icons=%luus\n", (unsigned long)shown, touchOK, ESP.getPsramSize(), phases(), (unsigned long)slowest);
    slowest = 0;
  } else if (sscanf(line, "FULL %u %u %u", &id, &bytes, &crc) == 3 &&
             id && bytes && bytes <= LIMIT) {
    kind = 'F';
  } else if (sscanf(line, "DELTA %u %u %u %u", &base, &id, &bytes, &crc) == 4 &&
             id && bytes && bytes <= LIMIT) {
    kind = 'D';
  } else if (sscanf(line, "ICON %u %u %u", &id, &bytes, &crc) == 3 &&
             id < Deck::SLOTS && bytes && bytes <= LIMIT) {
    kind = 'I';
  } else if (sscanf(line, "TEXT %u %u %u", &id, &bytes, &crc) == 3 &&
             id < Wheel::SLOTS && bytes && bytes <= LIMIT) {
    kind = 'T';
  } else if (sscanf(line, "WHEEL %u %u", &bytes, &crc) == 2 && bytes && bytes <= sizeof(staged)) {
    kind = 'W';
  } else if (sscanf(line, "PAPER %u %u %u", &id, &bytes, &crc) == 3 &&
             id < Reader::ROWS && bytes && bytes <= LIMIT) {
    kind = 'P';
  } else if (sscanf(line, "READER %u %u", &bytes, &crc) == 2 && bytes == sizeof pages) {
    kind = 'R';
  } else if (sscanf(line, "ORB %u %u", &bytes, &crc) == 2 && bytes == 4) {
    kind = 'O';
  } else if (sscanf(line, "DECK %u %u", &bytes, &crc) == 2 && bytes >= 12 && bytes <= 9u + Deck::MOST * 3) {
    kind = 'K';
  } else bytes = 0;
}
