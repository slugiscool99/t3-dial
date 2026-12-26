#pragma once
#include <stdint.h>

// Each detent is half a quadrature cycle. A contact bouncing back across an edge
// cancels that edge instead of producing a turn in the opposite direction.
struct Encoder {
  uint8_t last = 0;
  int8_t travel = 0;

  void begin(uint8_t ab) {
    last = ab;
    travel = 0;
  }

  inline __attribute__((always_inline)) int update(uint8_t ab) {
    const uint8_t changed = last ^ ab;
    if (!changed) return 0;
    // A two-bit jump lost an intermediate state. Discard this partial step.
    if (changed == 3) travel = 0;
    else travel += ((last >> 1) ^ (ab & 1)) ? 1 : -1;
    last = ab;
    // The DHE03921D stops at 00 and 11. A USB reconnect may sample
    // 01 or 10 mid-turn. That partial first move only synchronizes us.
    if (ab != 0 && ab != 3) return 0;
    const int step = travel == 2 ? 1 : travel == -2 ? -1 : 0;
    travel = 0;
    return step;
  }
};
