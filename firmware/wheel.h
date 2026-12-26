#pragma once
#include "deck.h"
#pragma GCC optimize("O3")  // These loops touch every pixel of every frame.

inline float ease(float t) {  // Fast start, soft landing.
  t = t < 0 ? 0 : t > 1 ? 1 : t;
  return 1 - (1 - t) * (1 - t) * (1 - t);
}

// Paint one pixel with partial coverage, for smooth edges.
inline void dab(uint16_t *to, uint32_t color, float cover) {
  if (cover <= 0) return;
  *to = Deck::pack(cover >= 1 ? color : Deck::mix(Deck::spread(*to), color, (uint32_t)(cover * 32)));
}

// A square root within 0.2%. The library's is too slow to use per pixel.
inline float root(float x) {
  if (x <= 0) return 0;
  int32_t bits;
  memcpy(&bits, &x, 4);
  bits = 0x5f3759df - (bits >> 1);
  float y;
  memcpy(&y, &bits, 4);
  return x * y * (1.5f - .5f * x * y * y);
}

// A bent line that can be drawn as far as "share" of its length.
struct Stroke {
  struct Part { float x, y, dx, dy, scale, end; } part[2];
  int parts = 0;

  Stroke(const float (*p)[2], int points, float share) {
    float total = 0;
    for (int i = 1; i < points; i++) total += hypotf(p[i][0] - p[i-1][0], p[i][1] - p[i-1][1]);
    float left = total * share;
    for (int i = 1; i < points && left > 0; i++) {
      const float dx = p[i][0] - p[i-1][0], dy = p[i][1] - p[i-1][1], length = hypotf(dx, dy);
      part[parts++] = {p[i-1][0], p[i-1][1], dx, dy, 1 / (length * length), fminf(left / length, 1)};
      left -= length;
    }
  }

  float distance(float x, float y) const {
    float best = 1e6f;
    for (int i = 0; i < parts; i++) {
      const Part &p = part[i];
      const float ax = x - p.x, ay = y - p.y;
      float t = (ax * p.dx + ay * p.dy) * p.scale;
      t = t < 0 ? 0 : t > p.end ? p.end : t;
      const float bx = ax - p.dx * t, by = ay - p.dy * t, d = bx * bx + by * by;
      if (d < best) best = d;
    }
    return root(best);
  }
};

// A list the knob moves through, with an end on each side.
struct Stops {
  int count = 0, target = 0;
  float position = 0;

  int within(int i) const { return i < 0 ? 0 : i > count - 1 ? count - 1 : i; }

  void place(int index, bool snap) {
    target = within(index);
    if (snap) position = target;
  }

  void turn(int delta) {
    const int asked = target + delta;
    target = within(asked);
    // Nudge the end of the list, so the click is still felt.
    if (asked != target) position += asked > target ? .22f : -.22f;
    position = fmaxf(target - 3, fminf(target + 3, position));
  }

  // The marker runs from 9 to 3 o'clock, or sits at the top for one choice.
  float heading() const { return count > 1 ? 180 + position * 180 / (count - 1) : 270; }
};

// Choices that roll through a fixed highlight as the knob turns. The Mac sends
// each choice once as a mask of its text.
struct Wheel : Stops {
  static constexpr int SLOTS = 24, WIDE = 344, TALL = 160;
  static constexpr int LEFT = 52, WIDTH = 376, HEIGHT = 216;
  static constexpr uint32_t ART = WIDE * TALL;
  enum { CHECKBOX = 1, CHECKED = 2, COMMITS = 4, LEAVES = 8 };

  struct Text { uint16_t wide, tall, label; } text[SLOTS] = {};  // label: rows before the detail
  uint8_t *art = nullptr;
  uint8_t slot[SLOTS], flags[SLOTS];
  float check[SLOTS] = {};
  bool on = false;
  int top = 192, focus = 262;
  bool above = false;  // Show the choices before the current one too.
  bool gauge = false;  // The arc across the top lights up instead of having a marker.
  float filled = 180;  // The angle it is lit up to.
  static constexpr int INNER = 198, OUTER = 234, DIM = 13;  // Its radii, and the brightness of the rest out of 32.
  uint32_t accent = 0, fill = 0, quiet = 0, white = 0;
  float age = 9, press = 0, flash = 0, flashed = 0;
  bool down = false;
  bool leaving = false;  // Sliding away, until the Mac sends the next page.
  float left = 0;        // For how long.
  float rested = 0;      // How long the first choice has been current.

  bool load(int i, const uint8_t *data, uint32_t bytes) {
    Text t;
    if (bytes < sizeof t) return false;
    memcpy(&t, data, sizeof t);
    if (!t.wide || t.wide > WIDE || !t.label || t.label > t.tall || t.tall > TALL ||
        bytes != sizeof t + (uint32_t)t.wide * t.tall) return false;
    text[i] = t;
    memcpy(art + i * ART, data + sizeof t, t.wide * t.tall);
    return true;
  }

  void enter() {
    age = 0;
    flash = press = flashed = rested = 0;
    leaving = false;
    for (int i = 0; i < count; i++) check[i] = flags[i] & CHECKED ? 1 : 0;
  }

  // True when a click should leave: back past a Back that comes first, after resting on it. A fast spin only reaches it.
  bool leaves(int delta) const {
    return delta < 0 && count && target == 0 && flags[0] & LEAVES && rested >= .2f;
  }

  void leave() {
    leaving = true;
    left = 0;
  }

  void turn(int delta) {
    if (leaving) return;
    const int old = target;
    Stops::turn(delta);
    if (target != old) rested = 0;
  }

  // The first choice lights some of the arc, and the last one all of it.
  float fill_to() const { return 180 + 180 * fmaxf(0, fminf(1, (position + 1) / (count > 0 ? count : 1))); }

  // Dim the arc past the angle it is lit up to. "to" holds this area of the screen.
  static void shade(uint16_t *to, const Deck::Box &area, float filled) {
    const float at = fminf(filled, 360) * (float)M_PI / 180, c = cosf(at), s = sinf(at);
    for (int y = area.top; y < area.bottom && y < 240; y++) {
      const float dy = y + .5f - 240;
      const int outer = ceilf(root(OUTER * OUTER - dy * dy)), inner = root(INNER * INNER - dy * dy);
      uint16_t *row = to + (y - area.top) * (area.right - area.left) - area.left;
      const int end = area.right < 240 + outer ? area.right : 240 + outer;
      for (int x = area.left > 240 - outer ? area.left : 240 - outer; x < end; x++) {
        if (x >= 240 - inner && x < 240 + inner) {  // Skip the middle.
          x = 239 + inner;
          continue;
        }
        const float past = c * dy - s * (x + .5f - 240);  // In pixels, with a soft edge.
        if (past <= 0 || !row[x]) continue;
        const uint32_t light = past >= 6 ? DIM : 32 - (uint32_t)(past * (32 - DIM) / 6);
        row[x] = Deck::pack(Deck::mix(0, Deck::spread(row[x]), light));
      }
    }
  }

  void commit() { flash = 1; flashed = .5f; }

  // Ease toward the target. Lean is how far the knob is into the next click.
  bool advance(float seconds, float lean) {
    bool moved = age < .6f || leaving;
    age += seconds;
    rested += seconds;
    if (leaving) {
      left += seconds;
      if (left > .8f) enter();  // Nothing came, so return.
      return moved;
    }
    auto glide = [&](float &value, float goal, float time) {
      if (value == goal) return;
      moved = true;
      value += (goal - value) * (1 - expf(-seconds / time));
      if (fabsf(goal - value) < .004f) value = goal;
    };
    glide(position, target + (count > 1 ? lean : 0), .055f);
    glide(filled, fill_to(), .045f);
    glide(press, down, .035f);
    if (flashed > 0) flashed -= seconds;  // Wait for the Mac, but not forever.
    else glide(flash, 0, .08f);
    for (int i = 0; i < count; i++) glide(check[i], flags[i] & CHECKED ? 1 : 0, .07f);
    return moved;
  }

  float box(int k) const { return fmaxf(76, text[slot[k]].tall + 32); }

  struct Place { float y, scale, light, middle; };  // y is the middle of the label

  // The highlight grows downward under a question, or both ways in a menu.
  float middle(int k) const { return above ? focus : focus - 38 + box(k) / 2; }

  // Where choice i rests while choice k is current.
  Place rest(int i, int k) const {
    static const float scales[] = {1, .8f, .66f, .6f}, lights[] = {1, .5f, .24f, 0};
    const Text &t = text[slot[i]];
    if (i == k) return {middle(k) - (t.tall - t.label) / 2.f, 1, 1, middle(k)};
    const int way = i > k ? 1 : -1, away = (i - k) * way;
    float edge = box(k) / 2 + 13, y = 0, scale = 1;
    for (int n = 1; n <= away && n <= 3; n++) {
      scale = scales[n];
      const float half = text[slot[k + n * way]].label * scale / 2;
      y = edge + half;
      edge = y + half + 9;
    }
    y = middle(k) + y * way;
    return {y, scale, away > 3 || (way < 0 && !above) ? 0 : lights[away], y};
  }

  // Draw rows y0 to y1 of the screen into an area WIDTH pixels wide.
  void draw(uint16_t *to, int y0, int y1) const {
    memset(to, 0, (y1 - y0) * WIDTH * 2);
    if (!count) return;
    const float at = position < 0 ? 0 : position > count - 1 ? count - 1 : position;
    const int low = at, high = low + 1 < count ? low + 1 : low;
    const float part = at - low, over = (at - position) * 60;
    const float tall = (box(low) + (box(high) - box(low)) * part) * (1 - .06f * press);
    // Leaving carries on in the direction of the turn.
    const float away = leaving ? fminf(left / .15f, 1) : 0, stay = 1 - away, slide = 80 * away * (2 - away);
    const float in = ease(age / .26f) * stay;
    if (stay <= 0) return;
    const float center = middle(low) + (middle(high) - middle(low)) * part + slide;
    highlight(to, y0, y1, center, (WIDTH / 2) * (1 - .035f * press) * (.86f + .14f * in), tall / 2, in);
    for (int i = low - 3 < 0 ? 0 : low - 3; i < count && i <= high + 3; i++) {
      const Place a = rest(i, low), b = rest(i, high);
      const float away = fabsf(i - at);
      // Later choices arrive slightly after earlier ones.
      const float show = ease((age - .05f * fminf(away, 3)) / .3f);
      Place p = {a.y + (b.y - a.y) * part + over + (1 - show) * 46 + slide,
                 (a.scale + (b.scale - a.scale) * part) * (1 - .035f * press),
                 (a.light + (b.light - a.light) * part) * show * stay,
                 a.middle + (b.middle - a.middle) * part + over + (1 - show) * 46 + slide};
      if (p.light < .02f) continue;
      const float current = away < 1 ? 1 - away : 0;
      write(to, y0, y1, i, p, current);
      if (flags[i] & CHECKBOX) tick(to, y0, y1, i, p);
    }
  }

  void highlight(uint16_t *to, int y0, int y1, float center, float w, float h, float light) const {
    const uint32_t color = Deck::mix(0, Deck::mix(fill, accent, (uint32_t)(flash * 32)), (uint32_t)(light * 32));
    const float r = fminf(30, h);
    for (int y = y0; y < y1; y++) {
      const float dy = fabsf(y + .5f - center);
      if (dy > h + .5f) continue;
      const float qy = fmaxf(dy - (h - r), 0);
      uint16_t *row = to + (y - y0) * WIDTH;
      for (int x = 0; x < WIDTH / 2; x++) {
        const float qx = fmaxf(WIDTH / 2 - x - .5f - (w - r), 0);
        const float cover = qx || qy ? r + .5f - root(qx * qx + qy * qy) : 1;
        if (cover <= 0) continue;
        dab(row + x, color, cover);
        row[WIDTH - 1 - x] = row[x];
        if (qx == 0) {  // The rest of the row is flat.
          for (int k = x + 1; k < WIDTH - 1 - x; k++) row[k] = row[x];
          break;
        }
      }
    }
  }

  // Fade at the edges of the wheel rather than cutting letters in half.
  float edge(int y) const {
    return fminf(1, fminf(y + 1 - top, top + HEIGHT - y) / 20.f);
  }

  void write(uint16_t *to, int y0, int y1, int i, const Place &p, float current) const {
    const Text &t = text[slot[i]];
    const uint8_t *mask = art + slot[i] * ART;
    const float shift = flags[i] & CHECKBOX ? 18 : 0;
    const float left = 240 + shift * p.scale - t.wide * p.scale / 2 - LEFT;
    const float start = p.y - t.label * p.scale / 2, step = 1 / p.scale;
    const float detail = fmaxf(0, current * 2.4f - 1.4f);
    const int rows = detail > 0 ? t.tall : t.label;
    const int first = fmaxf(y0, floorf(start) - 1), last = fminf(y1, ceilf(start + rows * p.scale) + 1);
    if (first >= last) return;
    const uint32_t dark = 0;
    const uint32_t bold = Deck::mix(white, dark, (uint32_t)(flash * current * 32));
    const uint32_t soft = Deck::mix(quiet, dark, (uint32_t)(flash * current * 32));
    struct Column { int16_t at; uint8_t weight; } columns[WIDTH];
    int x0 = floorf(left), x1 = ceilf(left + t.wide * p.scale);
    if (x0 < 0) x0 = 0;
    if (x1 > WIDTH) x1 = WIDTH;
    const int32_t stride = step * 65536, most = (t.wide - 1) << 16;
    const int32_t from = lroundf(((x0 + .5f - left) * step - .5f) * 65536);
    for (int x = x0; x < x1; x++) {
      int32_t u = from + (x - x0) * stride;  // In 1/65536 of a source pixel.
      u = u < 0 ? 0 : u > most ? most : u;
      columns[x] = {(int16_t)(u >> 16), (uint8_t)(u >> 11 & 31)};
    }
    for (int y = first; y < last; y++) {
      const float v = (y + .5f - start) * step - .5f;
      if (v <= -1 || v >= t.tall) continue;
      const float light = p.light * edge(y) * (v < t.label ? 1 : detail);
      const uint32_t strength = light * 256;
      if (!strength) continue;
      const int above = v < 0 ? 0 : (int)v, below = above + 1 < t.tall ? above + 1 : above;
      const uint32_t weight = v < 0 ? 0 : (uint32_t)((v - above) * 32);
      const uint8_t *a = mask + above * t.wide, *b = mask + below * t.wide;
      const uint32_t color = v < t.label ? bold : soft;
      // Copy the two rows to fast memory. Most of each is empty.
      uint8_t near[WIDE + 1], next[WIDE + 1];
      memcpy(near, a, t.wide);
      near[t.wide] = near[t.wide - 1];
      if (weight) {
        memcpy(next, b, t.wide);
        next[t.wide] = next[t.wide - 1];
      }
      uint16_t *out = to + (y - y0) * WIDTH + x0;
      for (int x = x0; x < x1; x++, out++) {
        const Column c = columns[x];
        const uint8_t *p = near + c.at, *q = next + c.at;
        uint32_t sum;
        if (weight) {
          if (!(p[0] | p[1] | q[0] | q[1])) continue;
          sum = (p[0] * (32 - c.weight) + p[1] * c.weight) * (32 - weight)
              + (q[0] * (32 - c.weight) + q[1] * c.weight) * weight;
        } else {
          if (!(p[0] | p[1])) continue;
          sum = (p[0] * (32 - c.weight) + p[1] * c.weight) * 32;
        }
        const uint32_t cover = (sum >> 10) * strength >> 8;
        if (cover > 3) *out = Deck::pack(Deck::mix(Deck::spread(*out), color, (cover + 4) >> 3));
      }
    }
  }

  void tick(uint16_t *to, int y0, int y1, int i, const Place &p) const {
    static const float mark[3][2] = {{-5.5f, .5f}, {-1.5f, 4.5f}, {6, -4.5f}};
    const float cx = 240 - 156 * p.scale - LEFT, on = check[i];
    // A small bounce as the check lands.
    const float r = 14 * p.scale * (1 + .22f * sinf(on * (float)M_PI));
    if (p.middle + r + 1 < y0 || p.middle - r - 1 > y1) return;
    const Stroke check_mark(mark, 3, (on - .3f) / .7f);
    const float shrink = 1 / p.scale;
    for (int y = y0; y < y1; y++) {
      const uint32_t color = Deck::mix(0, accent, (uint32_t)(p.light * edge(y) * 32));
      const float dy = y + .5f - p.middle;
      if (fabsf(dy) > r + 1) continue;
      for (int x = fmaxf(cx - r - 1, 0); x < cx + r + 1; x++) {
        const float dx = x + .5f - cx, d = root(dx * dx + dy * dy);
        const float hole = (r - 2.4f) * (1 - on);
        uint16_t *out = to + (y - y0) * WIDTH + x;
        dab(out, color, fminf(r + .5f - d, hole > 0 ? d - hole + .5f : 1));
        if (on > .3f) dab(out, 0, 2.f - check_mark.distance(dx * shrink, dy * shrink));
      }
    }
  }
};

// A message on one tall strip that scrolls behind a window.
struct Reader : Stops {
  static constexpr int LEFT = 72, TOP = 96, WIDTH = 336, HEIGHT = 312, ROWS = 4096;
  uint8_t *art = nullptr;   // WIDTH x ROWS of coverage
  uint8_t *back = nullptr;  // The next message loads here, out of sight.
  bool loaded = false;
  bool on = false;
  int rows = 0, step = 72;
  uint32_t white = 0;
  enum { BEFORE = 1, AFTER = 2 };
  int more = 0;     // Which sides have another page.
  int leaving = 0;  // Sliding out toward one, until the Mac sends it.
  float left = 0;   // For how long.
  float age = 9, from = 1;
  float first = 180, last = 360;  // This page's stretch of the arc across the top, which lights up as it scrolls.
  float filled = 180;             // The angle it is lit up to.

  bool load(uint32_t row, const uint8_t *data, uint32_t bytes) {
    if (!bytes || bytes % WIDTH || row + bytes / WIDTH > ROWS) return false;
    memcpy(back + row * WIDTH, data, bytes);
    return loaded = true;
  }

  void turn(int delta) {
    if (leaving) return;
    const int asked = target + delta, way = delta > 0 ? 1 : -1;
    if (asked != within(asked) && more & (way > 0 ? AFTER : BEFORE)) {
      leaving = way;
      left = 0;
    } else Stops::turn(delta);
  }

  // Show a page. A fresh one follows the old one in from side "way".
  void open(bool fresh, int way) {
    if (loaded) {
      uint8_t *old = art;
      art = back;
      back = old;
      loaded = false;
    }
    if (fresh || leaving) {
      age = 0;
      from = fresh ? way : -leaving;
    }
    leaving = 0;
  }

  bool advance(float seconds, float lean) {
    bool moved = age < .4f;
    age += seconds;
    if (leaving) {
      moved = true;
      left += seconds;
      if (left > .8f) open(false, 0);  // Nothing came, so return.
    }
    const bool leans = count > 1 || more & (lean > 0 ? AFTER : BEFORE);
    const float end = target + (leans ? lean : 0);
    if (!leaving && position != end) {
      moved = true;
      position += (end - position) * (1 - expf(-seconds / .07f));
      if (fabsf(end - position) < .004f) position = end;
    }
    const float goal = first + (last - first) * fmaxf(0, fminf(1, (position + 1) / (count > 0 ? count : 1)));
    if (filled != goal) {
      moved = true;
      filled += (goal - filled) * (1 - expf(-seconds / .06f));
      if (fabsf(goal - filled) < .1f) filled = goal;
    }
    return moved;
  }

  // The first row in the window. The last stop shows the end of the message.
  int offset() const {
    const int most = rows > HEIGHT ? rows - HEIGHT : 0;
    const float at = position < 0 ? 0 : position > count - 1 ? count - 1 : position;
    const int low = at;
    const float a = fminf(low * step, most), b = fminf((low + 1) * step, most);
    return lroundf(a + (b - a) * (at - low) + (position - at) * 60 - (1 - ease(age / .22f)) * 44 * from
                   + leaving * ease(left / .16f) * 44);
  }

  void draw(uint16_t *to, int y0, int y1) const {
    const int from = offset();
    const float in = ease(age / .22f) * (leaving ? fmaxf(0, 1 - left / .12f) : 1);
    memset(to, 0, (y1 - y0) * WIDTH * 2);
    uint16_t shade[33];
    int made = -1;
    for (int y = y0; y < y1; y++) {
      const int row = y - TOP + from;
      if (row < 0 || row >= rows) continue;
      // Fade lines out at the edges of the window.
      const int light = 32 * in * fminf(1, fminf(y + 1 - TOP, TOP + HEIGHT - y) / 26.f);
      if (light != made) {
        for (int i = 0; i <= 32; i++) shade[i] = Deck::pack(Deck::mix(0, white, i * light >> 5));
        made = light;
      }
      const uint8_t *mask = art + row * WIDTH;
      uint16_t *out = to + (y - y0) * WIDTH;
      for (int x = 0; x < WIDTH; x++) if (mask[x] > 3) out[x] = shade[(mask[x] + 4) >> 3];
    }
  }
};

// A spinner that closes into a check mark, or a cross if the action failed.
struct Orb {
  static constexpr int LEFT = 180, TOP = 120, WIDTH = 120, HEIGHT = 120;
  enum { BUSY, DONE, FAILED };
  bool on = false;
  int state = BUSY;
  uint32_t color = 0, busy = 0;
  float time = 0, ended = 0;

  void set(int to, uint32_t paint) {
    if (!on || to == BUSY) {
      if (!on || state != BUSY) time = 0;
      busy = paint;
      ended = 0;
    } else if (state == BUSY) ended = time;
    if (!on && to != BUSY) ended = time = 0;
    on = true;
    state = to;
    color = paint;
  }

  bool advance(float seconds) {
    time += seconds;
    return state == BUSY || time - ended < .8f;
  }

  void draw(uint16_t *to, int y0, int y1) const {
    static const float tick[3][2] = {{-16, 1}, {-5, 12}, {17, -12}};
    static const float slash[2][2] = {{-12, -12}, {12, 12}}, back[2][2] = {{12, -12}, {-12, 12}};
    const float since = state == BUSY ? 0 : time - ended;
    const float close = state == BUSY ? 0 : ease(since / .2f);
    const float full = state == BUSY ? 0 : ease((since - .1f) / .2f);
    const float drawn = state == BUSY ? 0 : ease((since - .2f) / .24f);
    const float pop = 1 + .1f * sinf(fminf(fmaxf(since - .1f, 0) / .34f, 1) * (float)M_PI);
    const float shake = state == FAILED ? sinf(since * 42) * 7 * fmaxf(0, 1 - since / .45f) : 0;
    const float spin = fminf(time, state == BUSY ? time : ended) * 5.4f;
    const float length = (1.5f + 1.0f * sinf(time * 3.1f)) * (1 - close) + 2 * (float)M_PI * close;
    const float R = 42 * pop, half = 4;
    const uint32_t paint = Deck::mix(busy, color, (uint32_t)(close * 32));
    const float tail = spin - length / 2, tx = cosf(tail) * R, ty = sinf(tail) * R;
    const float head = spin + length / 2, hx = cosf(head) * R, hy = sinf(head) * R;
    const float ax = cosf(spin), ay = sinf(spin), limit = length >= 6.28f ? -2 : cosf(length / 2);
    const float outer = R + half + 1, inner = R - half - 1;
    const float edge = full > 0 ? (R + 1) * (1 - full) : outer;  // The disc fills from here out.
    const Stroke first(state == DONE ? tick : slash, state == DONE ? 3 : 2,
                       state == DONE ? drawn : fminf(drawn * 2, 1));
    const Stroke second(back, 2, state == FAILED ? drawn * 2 - 1 : 0);
    const uint16_t flat = Deck::pack(paint);
    const uint32_t track = Deck::mix(0, paint, 6);
    memset(to, 0, (y1 - y0) * WIDTH * 2);
    for (int y = y0; y < y1; y++) {
      const float dy = y + .5f - TOP - HEIGHT / 2;
      for (int x = 0; x < WIDTH; x++) {
        const float dx = x + .5f - WIDTH / 2 - shake, square = dx * dx + dy * dy;
        if (square > outer * outer) continue;
        const bool rim = square > inner * inner;
        if (!rim && (full <= 0 || (edge > 1 && square < (edge - 1) * (edge - 1)))) continue;
        uint16_t *out = to + (y - y0) * WIDTH + x;
        const bool sign = drawn > 0 && fabsf(dx) < 22 && fabsf(dy) < 18;
        if (!rim && !sign && (edge < 0 || square > (edge + 1) * (edge + 1))) {
          *out = flat;
          continue;
        }
        const float d = root(square);
        if (rim) {
          dab(out, track, half - .5f - fabsf(d - R));
          float off = fabsf(d - R);
          if (dx * ax + dy * ay < d * limit)  // Beyond the ends, which are round.
            off = root(fminf((dx - tx) * (dx - tx) + (dy - ty) * (dy - ty),
                             (dx - hx) * (dx - hx) + (dy - hy) * (dy - hy)));
          dab(out, paint, half + .5f - off);
        }
        if (full > 0) dab(out, paint, fminf(d - edge + .5f, R + half + .5f - d));
        if (sign)
          dab(out, 0, 4.f - fminf(first.distance(dx, dy), second.distance(dx, dy)));
      }
    }
  }
};
