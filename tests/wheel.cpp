#include "../firmware/wheel.h"
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <vector>

int main() {
  std::vector<uint8_t> art(Wheel::SLOTS * Wheel::ART);
  Wheel w;
  w.art = art.data();
  auto text = [&](int slot, uint16_t wide, uint16_t tall, uint16_t label) {
    std::vector<uint8_t> data(6 + wide * tall, 255);
    const uint16_t head[] = {wide, tall, label};
    memcpy(data.data(), head, 6);
    return w.load(slot, data.data(), data.size());
  };
  // Reject text that would not fit its slot.
  assert(!text(0, 346, 40, 40) && !text(0, 100, 162, 40) && !text(0, 100, 40, 42) && !text(0, 0, 40, 40));
  const uint16_t sizes[][3] = {{100, 34, 34}, {344, 160, 68}, {24, 28, 28}, {296, 82, 34}, {200, 68, 68}};
  for (int i = 0; i < 5; i++) assert(text(i, sizes[i][0], sizes[i][1], sizes[i][2]));
  w.white = w.accent = Deck::spread(0xffff);
  w.fill = Deck::spread(0x1082);
  w.count = 5;
  for (int i = 0; i < 5; i++) { w.slot[i] = i; w.flags[i] = Wheel::CHECKBOX | (i & 1 ? Wheel::CHECKED : 0); }
  w.place(9, true);
  assert(w.target == 4 && w.position == 4);
  w.enter();

  // The end of the list pushes back, then settles.
  w.turn(1);
  assert(w.target == 4 && w.position > 4);
  int frames = 0;
  while (w.advance(.016f, 0)) assert(++frames < 80);
  assert(w.position == 4 && w.heading() == 360);
  w.turn(-20);
  assert(w.target == 0 && w.position <= 3);

  // A press that gets no reply lets go again.
  w.commit();
  for (int i = 0; i < 120; i++) w.advance(.016f, 0);
  assert(w.flash == 0 && w.check[1] == 1 && w.check[0] == 0);

  // Turning back past a Back that comes first leaves, unless it is the rest of a spin.
  w.enter();
  w.flags[0] = Wheel::LEAVES;
  w.turn(9);
  w.turn(-9);
  assert(w.target == 0 && !w.leaves(-1));
  for (int i = 0; i < 20; i++) w.advance(.016f, 0);
  assert(w.leaves(-1) && !w.leaves(1));
  w.leave();
  w.turn(1);
  assert(w.target == 0);
  std::vector<uint16_t> view(Wheel::WIDTH * Wheel::HEIGHT);
  auto lit = [&] {
    w.draw(view.data(), w.top, w.top + Wheel::HEIGHT);
    uint64_t sum = 0;
    for (uint16_t p : view) sum += p >> 5 & 63;
    return sum;
  };
  uint64_t light = lit();
  for (int i = 0; i < 9; i++) {  // It only fades, without springing back.
    w.advance(.016f, 0);
    const uint64_t now = lit();
    assert(now <= light);
    light = now;
  }
  w.advance(.016f, 0);
  assert(!lit());
  for (int i = 0; i < 90; i++) w.advance(.016f, 0);
  assert(!w.leaving && lit());  // Without a reply the menu returns.

  // The arc lights up from the left, and the last choice fills it.
  std::vector<uint16_t> sky(480 * 240);
  auto bright = [&](int from, int to) {
    int sum = 0;
    for (int at = from; at <= to; at++) {
      const float a = at * (float)M_PI / 180;
      sum += sky[(int)(240 + sinf(a) * 225) * 480 + (int)(240 + cosf(a) * 225)] == 0xffff;
    }
    return sum;
  };
  float before_light = 180;
  for (int i = 0; i < w.count; i++) {
    w.place(i, true);
    for (int k = 0; k < 60; k++) w.advance(.016f, 0);
    assert(w.filled > before_light);
    before_light = w.filled;
    std::fill(sky.begin(), sky.end(), 0xffff);
    for (int y = 0; y < 240; y += 24) w.shade(sky.data() + y * 480, {0, y, 480, y + 24}, w.filled);
    const int edge = w.filled;
    assert(bright(181, edge - 1) == edge - 181);
    if (edge < 355) assert(!bright(edge + 3, 359));
    assert(sky[239 * 480 + 240] == 0xffff);  // The middle is left alone.
    std::vector<uint16_t> piece(36 * 24, 0xffff);  // A part looks the same as the whole.
    w.shade(piece.data(), {8, 120, 44, 144}, w.filled);
    for (int y = 0; y < 24; y++) assert(!memcmp(&piece[y * 36], &sky[(120 + y) * 480 + 8], 72));
  }
  assert(w.filled == 360);

  // Every position stays in bounds. Run with -fsanitize=address.
  std::vector<uint16_t> area(Wheel::WIDTH * 24);
  for (bool above : {false, true})
    for (int count : {1, 2, 5})
      for (float press : {0.f, 1.f})
        for (float age : {0.f, .1f, 9.f})
          for (float p = -.6f; p < count; p += .07f) {
            w.above = above;
            w.top = above ? 144 : 192;
            w.focus = above ? 240 : 246;
            w.count = count;
            w.position = p;
            w.press = w.flash = press;
            w.age = age;
            for (int y = w.top; y < w.top + Wheel::HEIGHT; y += 24) w.draw(area.data(), y, y + 24);
          }

  std::vector<uint8_t> paper(Reader::WIDTH * Reader::ROWS, 255);
  std::vector<uint16_t> window(Reader::WIDTH * 24);
  Reader r;
  r.art = paper.data();
  r.white = w.white;
  assert(!r.load(0, paper.data(), 100) && !r.load(Reader::ROWS, paper.data(), Reader::WIDTH));
  for (int rows : {(int)Reader::HEIGHT, Reader::HEIGHT + 10, 1000, (int)Reader::ROWS}) {
    r.rows = rows;
    r.count = 1 + (rows - Reader::HEIGHT + r.step - 1) / r.step;
    r.place(r.count - 1, true);
    assert(r.offset() == rows - Reader::HEIGHT);  // The end is reachable.
    r.place(0, true);
    assert(r.offset() == 0);
    for (float age : {0.f, .1f, 9.f})
      for (float p = -.6f; p < r.count; p += .17f) {
        r.age = age;
        r.position = p;
        for (int y = Reader::TOP; y < Reader::TOP + Reader::HEIGHT; y += 24) r.draw(window.data(), y, y + 24);
      }
  }

  // A click past the end slides one way only, then the next page follows it in.
  std::vector<uint8_t> behind(paper.size());
  r.back = behind.data();
  r.rows = 240;
  r.count = 1;
  r.more = Reader::AFTER;
  r.age = 9;
  r.place(0, true);
  int before = r.offset();
  auto rising = [&](float lean) {
    r.advance(.016f, lean);
    assert(r.offset() >= before);
    before = r.offset();
  };
  for (int i = 0; i < 6; i++) rising(.3f);
  assert(before > 5);
  r.turn(1);
  for (int i = 0; i < 8; i++) rising(0);
  assert(before > 40);
  assert(r.load(0, paper.data(), Reader::WIDTH) && r.art == paper.data());  // Still out of sight.
  r.place(0, true);
  r.open(true, 1);
  assert(r.art == behind.data() && r.offset() == -44);
  before = -44;
  for (int i = 0; i < 20; i++) rising(0);
  assert(r.offset() == 0);
  // Scrolling lights only this page's stretch of the arc.
  r.first = 200;
  r.last = 240;
  r.count = 4;
  for (int i = 0; i < 4; i++) {
    r.place(i, true);
    for (int k = 0; k < 60; k++) r.advance(.016f, 0);
    assert(r.filled == 210 + i * 10);
  }
  r.count = 1;
  r.place(0, true);
  // Without another page the end pushes back. Without a reply the page returns.
  r.turn(-1);
  assert(!r.leaving && r.position < 0);
  r.turn(1);
  for (int i = 0; i < 90; i++) r.advance(.016f, 0);
  assert(!r.leaving && r.offset() == 0);

  std::vector<uint16_t> face(Orb::WIDTH * 24);
  for (int end : {Orb::DONE, Orb::FAILED})
    for (bool waited : {false, true}) {
      Orb o;
      if (waited) o.set(Orb::BUSY, w.accent);
      for (int i = 0; waited && i < 90; i++) assert(o.advance(.016f));
      o.set(end, w.accent);
      int frames = 0;
      do for (int y = Orb::TOP; y < Orb::TOP + Orb::HEIGHT; y += 24) o.draw(face.data(), y, y + 24);
      while (o.advance(.016f) && ++frames < 80);
      assert(frames < 80);
      o.draw(face.data(), 168, 192);
      assert(face[12 * Orb::WIDTH + 30] == 0xffff);  // The disc is filled.
    }
  puts("wheel ok");
}
