#include "../firmware/deck.h"
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <vector>

int main() {
  std::vector<uint16_t> art(Deck::SLOTS * Deck::ART), strip(Deck::WIDTH * Deck::HEIGHT);
  Deck d;
  d.art = art.data();
  for (int i = 0; i < 9; i++) {
    for (int p = 0; p < Deck::ICON * Deck::ICON; p++) d.icon(i)[p] = 0x1000 + i * 77 + p;
    d.shrink(i);
    d.slot[i] = i;
    d.color[i] = 0xffff;
  }
  d.count = 9;
  d.place(4, true);
  assert(d.position == 4 && !d.advance(.016f, 0));

  // At rest the current icon is a pixel-exact copy.
  d.draw(strip.data());
  for (int r = 0; r < Deck::ICON; r++)
    for (int c = 0; c < Deck::ICON; c++)
      assert(strip[(98 - 42 - Deck::TOP + r) * Deck::WIDTH + 240 - 42 - Deck::LEFT + c] == d.icon(4)[r * Deck::ICON + c]);

  // A half-turned knob leans at once. Letting go returns to the same thread.
  assert(d.advance(.016f, .3f) && d.position > 4.05f && d.position < 4.3f);
  for (int i = 0; i < 60; i++) d.advance(.016f, 0);
  assert(d.position == 4);

  // Fast clicks add up, wrap, and never leave the icons far behind.
  for (int i = 0; i < 7; i++) d.turn(1);
  assert(d.target == 2 && fabsf(d.position - d.target) <= 3);
  int frames = 0;
  while (d.advance(.016f, 0)) assert(++frames < 40);
  assert(d.position == 2 && d.ring == d.home());

  // Turning past an end goes underneath in the same direction, not back over
  // the top. The icons keep their direction too.
  for (int way : {1, -1}) {
    d.place(way > 0 ? 8 : 0, true);
    d.turn(way);
    assert(d.target == (way > 0 ? 0 : 8));
    float ring = d.ring, position = d.position;
    bool bottom = false;
    while (d.advance(.016f, 0)) {
      assert((d.ring - ring) * way >= 0 && (d.position - position) * way >= 0);
      ring = d.ring;
      position = d.position;
      bottom |= sinf(d.angle()) > .8f;
    }
    assert(bottom && d.position == d.target && d.ring == d.home());
    // Straight back again, as a clockwise and a counterclockwise lap cancel.
    d.turn(-way);
    while (d.advance(.016f, 0)) {}
    assert(d.target == (way > 0 ? 8 : 0) && d.ring == d.home());
  }
  // At rest at the end, nothing shows past the last icon.
  d.place(8, true);
  std::fill(strip.begin(), strip.end(), 0);
  d.draw(strip.data());
  for (int r = 0; r < Deck::HEIGHT; r++)
    for (int c = 240 + 43 - Deck::LEFT; c < Deck::WIDTH; c++) assert(!strip[r * Deck::WIDTH + c]);
  // A jump chosen on the Mac stays on the track.
  d.place(0, false);
  while (d.advance(.016f, 0)) assert(sinf(d.angle()) < .01f);

  // Every position and size stays in bounds. Run with -fsanitize=address.
  for (int count : {1, 2, 3, 9})
    for (float size : {64.f, 71.3f, 84.f})
      for (float p = -count - .3f; p < 2 * count; p += .013f) {
        d.count = count;
        d.position = p;
        d.size = size;
        d.y = size == 84 ? 98 : 84;
        d.draw(strip.data());
        d.ring = p * 47;
        const Deck::Box box = d.markerBox();
        std::vector<uint16_t> area((box.right - box.left) * (box.bottom - box.top));
        d.drawMarker(area.data(), box);
        int lit = 0;
        for (uint16_t c : area) lit += c == 0xffff;
        // The whole bar is inside its box and on the screen.
        assert(lit > 420 && lit < 500);
      }
  puts("deck ok");
}
