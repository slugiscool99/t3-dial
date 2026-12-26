// Lets docs/screens.py draw with the firmware's own code. Data is laid out as in readWheel() and openReader().
#include "../firmware/wheel.h"
#include <vector>

static void marker(uint16_t *screen, uint32_t accent, float ring) {
  Deck knob;
  knob.count = 1;
  knob.color[0] = Deck::pack(accent);
  knob.ring = ring;
  knob.drawMarker(screen, {0, 0, 480, 480});
}

static uint32_t color(const uint8_t *data) {
  uint16_t c;
  memcpy(&c, data, 2);
  return Deck::spread(c);
}

template <class T> static void put(uint16_t *screen, const T &list, int left, int top, int width, int height) {
  std::vector<uint16_t> area(width * height);
  list.draw(area.data(), top, top + height);
  for (int y = 0; y < height; y++) memcpy(screen + (top + y) * 480 + left, &area[y * width], width * 2);
}

extern "C" bool wheel(uint16_t *screen, const uint8_t *data, const uint8_t **texts, const uint32_t *sizes) {
  std::vector<uint8_t> art(Wheel::SLOTS * Wheel::ART);
  Wheel w;
  w.art = art.data();
  uint16_t place[2];
  memcpy(place, data + 4, 4);
  w.count = data[0];
  w.above = data[2];
  w.top = place[0];
  w.focus = place[1];
  w.accent = color(data + 12);
  w.fill = color(data + 14);
  w.quiet = color(data + 16);
  w.white = color(data + 18);
  for (int i = 0; i < w.count; i++) {
    w.slot[i] = data[20 + i * 2];
    w.flags[i] = data[21 + i * 2];
    if (!w.load(w.slot[i], texts[i], sizes[i])) return false;
  }
  w.place(data[1], true);
  w.enter();
  w.age = 9;  // Skip the entrance.
  put(screen, w, Wheel::LEFT, w.top, Wheel::WIDTH, Wheel::HEIGHT);
  if (data[2] == 2) Wheel::shade(screen, {0, 0, 480, 240}, w.fill_to());
  else marker(screen, w.accent, w.heading());
  return true;
}

extern "C" void read(uint16_t *screen, const uint8_t *data, uint8_t *strip) {
  Reader r;
  uint16_t size[2], arc[2];
  memcpy(size, data, 4);
  memcpy(arc, data + 12, 4);
  r.art = strip;
  r.rows = size[0];
  r.step = size[1];
  r.count = data[4];
  r.white = color(data + 16);
  r.place(data[5], true);
  Wheel::shade(screen, {0, 0, 480, 240}, (arc[0] + (arc[1] - arc[0]) * (data[5] + 1.f) / r.count) / 10);
  put(screen, r, Reader::LEFT, Reader::TOP, Reader::WIDTH, Reader::HEIGHT);
}
