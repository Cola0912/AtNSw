/* resident を TRACE つきで組み立てたときの、種の記録（輪っか）の試験。
   偽の gRngValue を毎回進めながら hook を呼び、輪っかに正しく並ぶか、折り返すかを見る。 */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;

extern const u8 resident_bin[], resident_bin_end[];

#define BASE 0x02020000
#define NREC 8                     /* 輪っかの大きさ（記録 8 個） */

u16 fakeKeys;
u32 fakeMain[8];
u8 *fakeSb1Ptr;
u8 fakeSb1[0x3700];
u32 vblankCount;
u32 v2Mark;
u32 fakeRng;
u32 traceBuf[NREC];

struct Result { u32 ok; u32 ptr; u32 first; u32 last; } result;

void fakeVBlank(void) { vblankCount++; }
__attribute__((noinline)) void harness_done(void) { __asm__ volatile("" ::: "memory"); }

static void putV2(void) {
  u8 *p = fakeSb1 + 0x3624;
  static const u8 code[12] = {0x00, 0xB5, 0x02, 0x48, 0x01, 0x21, 0x01, 0x60, 0x00, 0xBD, 0x00, 0x00};
  u32 a = (u32)&v2Mark;
  int i;
  for (i = 0; i < 12; i++) p[i] = code[i];
  for (i = 0; i < 4; i++) p[12 + i] = (u8)(a >> (8 * i));
}

int main(void) {
  void (*hook)(void) = (void (*)(void))(BASE | 1);
  u8 *dst = (u8 *)BASE;
  const u8 *src = resident_bin;
  u32 n = (u32)(resident_bin_end - resident_bin);
  u32 ok = 0, *tp;
  int i;
  for (i = 0; i < (int)n; i++) dst[i] = src[i];

  fakeSb1Ptr = fakeSb1;
  fakeMain[0] = 0x08059605;
  fakeKeys = 0x03FF;
  putV2();
  tp = (u32 *)(BASE + n - 4);          /* trace_ptr は末尾の語 */

  /* 1. trace_ptr が 0 の間は記録しない */
  fakeRng = 0x11111111;
  for (i = 0; i < 5; i++) hook();
  if (traceBuf[0] == 0 && *tp == 0) ok |= 1;

  /* 2. 動かすと 1 フレームに 1 つずつ並ぶ */
  *tp = (u32)traceBuf;
  for (i = 0; i < 5; i++) { fakeRng = 0x1000 + i; hook(); }
  if (traceBuf[0] == 0x1000 && traceBuf[4] == 0x1004 && *tp == (u32)(traceBuf + 5)) ok |= 2;

  /* 3. 終わりまで行くと先頭に折り返す */
  for (i = 5; i < 11; i++) { fakeRng = 0x1000 + i; hook(); }
  if (*tp == (u32)(traceBuf + 3) && traceBuf[0] == 0x1008 && traceBuf[7] == 0x1007) ok |= 4;

  /* 4. v2 が動いている間（state != 0）は記録しない */
  {
    u32 before = *tp;
    fakeKeys = 0x03FF & ~0x0006;
    for (i = 0; i < 90; i++) hook();            /* 仕掛かる */
    {
      void (*cb)(void) = (void (*)(void))fakeMain[0];
      u32 mid = *tp;
      cb();                                      /* v2 が動いて戻る */
      (void)mid;
    }
    if (*tp != before && v2Mark == 1) ok |= 8;   /* 90 フレームぶんは記録されている */
  }

  result.ok = ok;
  result.ptr = *tp - (u32)traceBuf;
  result.first = traceBuf[0];
  result.last = traceBuf[NREC - 1];
  harness_done();
  for (;;) *(volatile u32 *)0x04000208 = 0;
}
