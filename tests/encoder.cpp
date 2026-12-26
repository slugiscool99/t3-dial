#include "../firmware/encoder.h"
#include <cassert>
#include <initializer_list>

int main() {
  const int phase[] = {0, 1, 3, 2};
  // Boot between stops, settle, move one notch and immediately reverse.
  // Picking the boot phase as the rest state loses both of these clicks.
  for (int boot : {1, 2}) {
    for (int stop : {0, 3}) {
      Encoder enc;
      enc.begin(boot);
      assert(enc.update(stop) == 0);
      int cw = stop == 3 ? 2 : 1;
      int ccw = cw ^ 3;
      for (int mid : {cw, ccw}) {
        int dir = mid == cw ? 1 : -1;
        assert(enc.update(mid) == 0);
        assert(enc.update(stop ^ 3) == dir);
        assert(enc.update(mid) == 0);
        assert(enc.update(stop) == -dir);
      }
    }
  }

  // The two physical detents are 00 and 11.
  for (int start = 0; start < 4; start += 2) {
    for (int dir = -1; dir <= 1; dir += 2) {
      Encoder enc;
      enc.begin(phase[start]);
      // Each edge can chatter, including the final edge at the detent.
      for (int step = 0; step < 100; ++step) {
        for (int i = 1; i <= 4; ++i) {
          int from = phase[(start + 4 + dir * (i-1)) % 4];
          int to = phase[(start + 4 + dir * i) % 4];
          assert(enc.update(to) == (i % 2 == 0 ? dir : 0));
          assert(enc.update(to) == 0);
          assert(enc.update(from) == 0);
          assert(enc.update(to) == 0);
        }
      }
      // Reverse immediately after one click, without crossing a second.
      assert(enc.update(phase[(start + 1) % 4]) == 0);
      assert(enc.update(phase[(start + 2) % 4]) == 1);
      assert(enc.update(phase[(start + 1) % 4]) == 0);
      assert(enc.update(phase[start]) == -1);
      // Abandoned turns, a missing phase and reversal.
      assert(enc.update(phase[(start + 1) % 4]) == 0);
      assert(enc.update(phase[start]) == 0);
      assert(enc.update(phase[(start + 2) % 4]) == 0);
      assert(enc.update(phase[(start + 1) % 4]) == 0);
      // After a lost edge pair, the next complete detent still counts.
      assert(enc.update(phase[start]) == -1);
      for (int i = 1; i <= 4; ++i)
        assert(enc.update(phase[(start + 4 - dir * i) % 4]) == (i % 2 == 0 ? -dir : 0));
    }
  }
}
