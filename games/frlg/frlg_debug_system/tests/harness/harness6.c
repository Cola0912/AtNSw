/* launcher2（常駐を入れてから v2 を開く飛び台）の試験。
   偽の gIntrTable[4]・gSaveBlock1Ptr・gSaveBlock2Ptr・偽の v2 を用意して、
   写す条件・写さない条件と、どの場合も v2 が呼ばれることを確かめる。 */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;

extern const u8 launcher_bin[], launcher_bin_end[];

#define LBASE 0x02020000          /* launcher2 を置く場所（run_harness6.py と合わせる） */
#define RES_BASE 0x02021000       /* 常駐の写し先 */
#define PAY_OFF 0xE74
#define RES_LEN 172
#define ORIG 0x08001234           /* 偽の「元の VBlank 処理」 */

u32 fakeSlot;                     /* 偽の gIntrTable[4] */
u8 *fakeSb1Ptr;
u8 *fakeSb2Ptr;
u8 fakeSb1[0x3700];
u8 fakeSb2[0x1000];
u32 v2Mark;

struct Result { u32 ok; u32 slot; u32 ret; u32 v2; } result;

__attribute__((noinline)) void harness_done(void) { __asm__ volatile("" ::: "memory"); }

static void putV2(void) {
  u8 *p = fakeSb1 + 0x3624;
  static const u8 code[12] = {0x00, 0xB5, 0x02, 0x48, 0x01, 0x21, 0x01, 0x60, 0x00, 0xBD, 0x00, 0x00};
  u32 a = (u32)&v2Mark;
  int i;
  for (i = 0; i < 12; i++) p[i] = code[i];
  for (i = 0; i < 4; i++) p[12 + i] = (u8)(a >> (8 * i));
}

static int payloadOk(void) {
  const u8 *d = (const u8 *)RES_BASE;
  int i;
  for (i = 0; i < RES_LEN; i++) if (d[i] != (u8)(i * 7 + 3)) return 0;
  return 1;
}

int main(void) {
  u32 (*launch)(void) = (u32 (*)(void))(LBASE | 1);
  u8 *dst = (u8 *)LBASE;
  const u8 *src = launcher_bin;
  u32 n = (u32)(launcher_bin_end - launcher_bin);
  u32 ok = 0, r;
  int i;
  for (i = 0; i < (int)n; i++) dst[i] = src[i];

  fakeSb1Ptr = fakeSb1;
  fakeSb2Ptr = fakeSb2;
  putV2();
  for (i = 0; i < RES_LEN; i++) fakeSb2[PAY_OFF + i] = (u8)(i * 7 + 3);

  /* 1. 元の値なら、写して gIntrTable[4] を書き換え、v2 を呼ぶ */
  for (i = 0; i < RES_LEN; i++) ((u8 *)RES_BASE)[i] = 0;
  fakeSlot = ORIG;
  v2Mark = 0;
  launch();
  if (payloadOk() && fakeSlot == (RES_BASE | 1) && v2Mark == 1) ok |= 1;
  result.slot = fakeSlot;

  /* 2. すでに入っているときは写さない（でも v2 は呼ぶ） */
  ((u8 *)RES_BASE)[0] = 0xAA;
  v2Mark = 0;
  launch();
  if (((u8 *)RES_BASE)[0] == 0xAA && fakeSlot == (RES_BASE | 1) && v2Mark == 1) ok |= 2;

  /* 3. 知らない値が入っているときは触らない（でも v2 は呼ぶ） */
  fakeSlot = 0x08009999;
  ((u8 *)RES_BASE)[0] = 0xBB;
  v2Mark = 0;
  launch();
  if (((u8 *)RES_BASE)[0] == 0xBB && fakeSlot == 0x08009999 && v2Mark == 1) ok |= 4;

  /* 4. v2 の先頭が push でなければ呼ばない（0 を返す）。常駐を入れる方は動く */
  fakeSb1[0x3625] = 0x00;
  fakeSlot = ORIG;
  for (i = 0; i < RES_LEN; i++) ((u8 *)RES_BASE)[i] = 0;
  v2Mark = 0;
  r = launch();
  result.ret = r;
  if (r == 0 && v2Mark == 0 && fakeSlot == (RES_BASE | 1) && payloadOk()) ok |= 8;

  result.ok = ok;
  result.v2 = v2Mark;
  harness_done();
  for (;;) *(volatile u32 *)0x04000208 = 0;
}
