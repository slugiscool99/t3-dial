#pragma once
#include <math.h>
#include <stdint.h>
#include <string.h>

// The row of project icons and the marker on the ring. They live on the dial so
// that they follow the knob without waiting for the Mac. Colors are 16-bit with a 6-bit green channel.
struct Deck {
  static constexpr int ICON = 84, HALF = ICON / 2, SLOTS = 64, MOST = 250;
  static constexpr int LEFT = 70, TOP = 48, WIDTH = 340, HEIGHT = 96;
  static constexpr uint32_t ART = ICON * ICON + HALF * HALF;

  uint16_t *art = nullptr;  // SLOTS icons, each followed by a half-size copy
  uint8_t slot[MOST];
  uint16_t color[MOST];     // The marker takes the color of the thread it is on.
  int count = 0, target = 0;
  bool on = false;
  float position = 0, ring = 270, size = ICON, y = 98, goalSize = ICON, goalY = 98;

  uint16_t *icon(int i) { return art + i * ART; }

  static uint32_t spread(uint16_t c) { return (c | (uint32_t)c << 16) & 0x07e0f81f; }
  static uint32_t mix(uint32_t a, uint32_t b, uint32_t w) {  // w is 0 to 32
    return ((a * (32 - w) + b * w) >> 5) & 0x07e0f81f;
  }
  static uint16_t pack(uint32_t c) { return c | c >> 16; }

  // Average each 2 x 2 block, so small icons do not shimmer.
  void shrink(int i) {
    uint16_t *from = icon(i), *to = from + ICON * ICON;
    for (int r = 0; r < HALF; r++)
      for (int c = 0; c < HALF; c++) {
        const uint16_t *p = from + r * 2 * ICON + c * 2;
        *to++ = pack(mix(mix(spread(p[0]), spread(p[1]), 16),
                         mix(spread(p[ICON]), spread(p[ICON + 1]), 16), 16));
      }
  }

  void place(int index, bool snap) {
    target = ((index % count) + count) % count;
    if (snap || !on) {
      position = target;
      ring = home();
      size = goalSize;
      y = goalY;
    }
    limit();
    on = true;
  }

  // Turning past either end carries on in the same direction. Shift the drawn
  // position by a lap so that it approaches the target from the correct side.
  void turn(int delta) {
    if (!on || count < 2) return;
    target += delta;
    for (; target >= count; target -= count) { position -= count; ring -= 360; }
    for (; target < 0; target += count) { position += count; ring += 360; }
    limit();
  }

  // Degrees between threads, and the marker's resting angle. Threads run from
  // 9 to 3 o'clock across the top. The way back underneath has no track.
  float spacing() const { return count > 1 ? 180.f / (count - 1) : 0; }
  float home() const { return count > 1 ? 180 + target * spacing() : 270; }

  // A long jump of the icons would be a blur, so only show the end of it. The
  // marker makes the whole trip.
  void limit() {
    if (position < target - 3) position = target - 3;
    if (position > target + 3) position = target + 3;
  }

  // Ease toward the target. Lean is how far the knob is into the next click.
  bool advance(float seconds, float lean) {
    const float goal = target + (count > 1 ? lean : 0);
    const float share = 1 - expf(-seconds / .05f);
    bool moved = false;
    float *value[] = {&position, &ring, &size, &y};
    const float end[] = {goal, home() + lean * fminf(spacing(), 27), goalSize, goalY};
    const float close[] = {.003f, .1f, .2f, .2f};
    for (int i = 0; i < 4; i++) {
      if (*value[i] == end[i]) continue;
      moved = true;
      const float left = end[i] - *value[i];
      float move = left * share;
      if (value[i] == &ring) {
        // Slow the trip underneath enough to see it, unless more clicks follow.
        const float most = fmaxf(750, (fabsf(left) - 180) * 20) * seconds;
        move = fmaxf(-most, fminf(most, move));
      }
      *value[i] += move;
      if (fabsf(end[i] - *value[i]) < close[i]) *value[i] = end[i];
    }
    return moved;
  }

  struct Box { int left, top, right, bottom; };

  float angle() const { return ring * (float)M_PI / 180; }

  // Blend the colors of the two threads the marker is between.
  uint32_t markerColor() const {
    if (count < 2) return spread(color[0]);
    float at = fmodf(ring, 360);
    if (at < 0) at += 360;
    if (at < 180) return mix(spread(color[count - 1]), spread(color[0]), at / 180 * 32);
    at = (at - 180) / spacing();
    int low = at;
    if (low > count - 2) low = count - 2;
    return mix(spread(color[low]), spread(color[low + 1]), fminf(at - low, 1) * 32);
  }

  Box markerBox() const {
    const float x = 240 + cosf(angle()) * 225, y = 240 + sinf(angle()) * 225;
    const int reach = 21;
    return {(int)fmaxf(x - reach, 0), (int)fmaxf(y - reach, 0),
            (int)fminf(x + reach, 480), (int)fminf(y + reach, 480)};
  }

  // Draw the part of the marker that falls inside an area of the screen.
  void drawMarker(uint16_t *to, const Box &area) const {
    const Box box = markerBox();
    const int left = area.left > box.left ? area.left : box.left;
    const int right = area.right < box.right ? area.right : box.right;
    const int top = area.top > box.top ? area.top : box.top;
    const int bottom = area.bottom < box.bottom ? area.bottom : box.bottom;
    if (left >= right || top >= bottom) return;
    const uint32_t paint = markerColor();
    const float c = cosf(angle()), s = sinf(angle());
    for (int y = top; y < bottom; y++) {
      uint16_t *out = to + (y - area.top) * (area.right - area.left) + left - area.left;
      for (int x = left; x < right; x++, out++) {
        // A rounded bar 14 pixels wide, lying along the ring.
        const float dx = x + .5f - 240, dy = y + .5f - 240;
        const float across = dx * c + dy * s - 225;
        if (fabsf(across) >= 7.5f) continue;
        const float along = fmaxf(fabsf(dy * c - dx * s) - 11.6f, 0);
        const float cover = 7.5f - sqrtf(across * across + along * along);
        if (cover > 0) *out = pack(mix(spread(*out), paint, cover >= 1 ? 32 : (uint32_t)(cover * 32)));
      }
    }
  }

  // Draw over a WIDTH x HEIGHT copy of the background, farthest icons first.
  void draw(uint16_t *strip) {
    // Distance from the current thread: size, offset, drop and brightness.
    // Keep in step with PLACES in screen.py.
    static const float places[4][4] = {
      {1, 0, 0, 1}, {.6f, .98f, .1f, .5f}, {.4f, 1.6f, .31f, .28f}, {.3f, 1.85f, .4f, 0}};
    int low = ceilf(position - 3), high = floorf(position + 3);
    while (low <= high) {
      const int i = position - low > high - position ? low++ : high--;
      // The list ends, so nothing shows past it at rest. Between the two ends,
      // one end of the list fades out as the other fades in.
      const int lap = i >= 0 ? i / count : -((count - 1 - i) / count);
      const float past = fmaxf(lap * count - position, position - (lap * count + count - 1));
      const float shown = 1 - fmaxf(past, 0);
      if (shown <= 0) continue;
      const float offset = i - position, away = fabsf(offset);
      const int step = away < 2 ? (int)away : 2;
      float v[4];
      for (int k = 0; k < 4; k++)
        v[k] = places[step][k] + (places[step + 1][k] - places[step][k]) * (away - step);
      const float side = size * v[0];
      sprite(strip, icon(slot[i - lap * count]), 240 + copysignf(size * v[1], offset) - side / 2 - LEFT,
             y + size * v[2] - side / 2 - TOP, side, lroundf(v[3] * shown * 32));
    }
  }

  static void sprite(uint16_t *strip, const uint16_t *from, float left, float top,
                     float side, uint32_t light) {
    int span = ICON;
    if (side < ICON * .55f) { from += ICON * ICON; span = HALF; }
    struct Column { int16_t at; uint8_t weight, cover; } columns[ICON + 2];
    const float ratio = span / side;
    // Map an output pixel to two source pixels, a blend, and edge coverage.
    auto map = [&](int out, float start) {
      float at = (out + .5f - start) * ratio - .5f;
      float cover = fminf(fminf(out + 1 - start, start + side - out), 1);
      at = at < 0 ? 0 : at > span - 1 ? span - 1 : at;
      Column c;
      c.at = at;
      c.weight = (at - c.at) * 32;
      if (c.at >= span - 1) { c.at = span - 2; c.weight = 32; }
      c.cover = cover <= 0 ? 0 : (uint8_t)(cover * 32);
      return c;
    };
    int x0 = floorf(left), x1 = ceilf(left + side);
    int y0 = floorf(top), y1 = ceilf(top + side);
    if (x0 < 0) x0 = 0;
    if (y0 < 0) y0 = 0;
    if (x1 > WIDTH) x1 = WIDTH;
    if (y1 > HEIGHT) y1 = HEIGHT;
    if (x1 - x0 > ICON + 2) x1 = x0 + ICON + 2;
    for (int x = x0; x < x1; x++) columns[x - x0] = map(x, left);
    for (int r = y0; r < y1; r++) {
      const Column row = map(r, top);
      const uint16_t *a = from + row.at * span, *b = a + span;
      uint16_t *out = strip + r * WIDTH + x0;
      for (int x = x0; x < x1; x++, out++) {
        const Column &c = columns[x - x0];
        uint32_t color = mix(mix(spread(a[c.at]), spread(a[c.at + 1]), c.weight),
                             mix(spread(b[c.at]), spread(b[c.at + 1]), c.weight), row.weight);
        color = mix(0, color, light);
        const uint32_t cover = c.cover * row.cover >> 5;
        *out = pack(cover == 32 ? color : mix(spread(*out), color, cover));
      }
    }
  }
};
