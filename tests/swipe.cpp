#include "../firmware/swipe.h"
#include <cassert>
#include <cstdio>

// Drag from y0 to y1 at a speed in pixels per 10 ms, then rest. Returns the steps taken before lifting.
int drag(Swipe &s, int y0, int y1, int pace, int rest = 0, int sideways = 0) {
  int steps = 0, y = y0, x = 200;
  s.begin(x, y);
  while (y != y1) {
    const int left = abs(y1 - y), by = left < pace ? left : pace;
    y += y1 > y ? by : -by;
    x += sideways;
    steps += s.move(x, y, 10, 72);
    assert(fabsf(s.lean(72)) <= .601f);
  }
  while (rest--) steps += s.move(x, y, 10, 72);
  return steps;
}

int main() {
  Swipe s;
  // A tap may slide a little, and a sideways swipe is not a drag.
  assert(drag(s, 200, 216, 4) == 0 && !s.dragging && s.end(72) == 0);
  assert(drag(s, 200, 184, 4) == 0 && !s.dragging && s.end(72) == 0);
  assert(drag(s, 200, 120, 4, 0, 6) == 0 && !s.dragging && s.end(72) == 0);
  // Dragging up moves down the list, one step for each 72 pixels.
  assert(drag(s, 400, 400 - 16 - 144, 4, 20) == 2 && s.dragging && s.end(72) == 0);
  assert(drag(s, 100, 100 + 16 + 144, 4, 20) == -2 && s.end(72) == 0);
  // A flick carries on, but not far. Resting before lifting does not.
  int steps = drag(s, 300, 240, 12);
  assert(steps + s.end(72) >= 2);
  steps = drag(s, 240, 300, 12);
  assert(steps + s.end(72) <= -2);
  drag(s, 450, 50, 80);
  assert(s.end(72) == Swipe::FLICK);
  // Trembling at the point of a step takes it once.
  steps = drag(s, 400, 340, 4);
  assert(steps == 1);
  for (int i = 0; i < 20; i++) assert(s.move(200, 340 + (i & 1 ? 5 : 0), 10, 72) == 0);
  // After changing messages, the same finger does nothing more.
  s.spent = true;
  assert(s.move(200, 100, 10, 72) == 0 && s.lean(72) == 0 && s.end(72) == 0 && !s.spent);
  puts("swipe ok");
}
