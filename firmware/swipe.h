#pragma once
#include <math.h>
#include <stdint.h>
#include <stdlib.h>

// Turns a vertical drag into the same steps as the knob. A finger that stays
// within SLOP, or moves sideways, is left to count as a tap.
struct Swipe {
  static constexpr int SLOP = 16, FLICK = 3;
  bool dragging = false;
  bool spent = false;  // This drag did its work. Ignore it until the finger lifts.
  int startX = 0, startY = 0, last = 0;
  float travel = 0, speed = 0;  // Pixels past the current step, and pixels per millisecond. Up is positive.

  void begin(int x, int y) {
    *this = {};
    startX = x;
    startY = last = y;
  }

  // The steps to take now. "step" is the drag length for one, in pixels.
  int move(int x, int y, uint32_t ms, int step) {
    if (!dragging) {
      const int up = startY - y, side = abs(x - startX);
      if (abs(up) <= SLOP || abs(up) <= side) return 0;
      dragging = true;
      last = startY - (up > 0 ? SLOP : -SLOP);  // Start without a jump.
    }
    const float up = last - y;
    last = y;
    if (spent || !ms) return 0;
    speed += (up / ms - speed) * fminf(1, ms / 40.f);
    travel += up;
    // Step a little past halfway, so a finger resting there does not flip back and forth.
    int steps = 0;
    for (; travel > step * .6f; travel -= step) steps++;
    for (; travel < step * -.6f; travel += step) steps--;
    return steps;
  }

  // How far the list is pulled toward the next step.
  float lean(int step) const { return dragging && !spent ? travel / step : 0; }

  // The finger lifted. Returns how many more steps a flick carries on for.
  int end(int step) {
    const float carried = dragging && !spent && fabsf(speed) > .4f ? travel + speed * 150 : 0;
    *this = {};
    const int steps = lroundf(carried / step);
    return steps > FLICK ? FLICK : steps < -FLICK ? -FLICK : steps;
  }
};
