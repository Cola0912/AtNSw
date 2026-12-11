/* resident（L+R+SELECT で v2 を呼ぶ常駐コード）の試験。
   偽の KEYINPUT・gMain・gSaveBlock1Ptr・元の VBlank 処理・偽の v2 を用意して、
   仕掛かる条件と、1 回で外れること、v2 が呼ばれることを確かめる。 */
typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;

extern const u8 resident_bin[], resident_bin_end[];

/* resident を置く場所（run_harness5.py の BASE と合わせる） */
#define BASE 0x02020000

u16 fakeKeys;              /* 偽の REG_KEYINPUT（押されていると 0） */
u32 fakeMain[8];           /* 偽の gMain。[0] が callback1 */
u8 *fakeSb1Ptr;            /* 偽の gSaveBlock1Ptr */
u8 fakeSb1[0x3700];
u32 vblankCount;           /* 元の VBlank 処理が呼ばれた回数 */
u32 v2Mark;                /* 偽の v2 が動いた印 */

struct Result {
  u32 ok;                  /* 1 ビットずつの合否 */
  u32 vblank;
  u32 v2;
  u32 cb;
  u32 saved;
  u32 state;
} result;

void fakeVBlank(void) { vblankCount++; }
__attribute__((noinline)) void harness_done(void) { __asm__ volatile("" ::: "memory"); }

static void putV2(void) {
  /* fakeSb1+0x3624 に小さな Thumb の関数を置く:
       push {lr} / ldr r0,[pc,#8] / movs r1,#1 / str r1,[r0] / pop {pc} / (詰め) / &v2Mark  */
  u8 *p = fakeSb1 + 0x3624;
  static const u8 code[12] = {0x00, 0xB5, 0x02, 0x48, 0x01, 0x21, 0x01, 0x60, 0x00, 0xBD, 0x00, 0x00};
  u32 a = (u32)&v2Mark;
  int i;
  for (i = 0; i < 12; i++) p[i] = code[i];
  for (i = 0; i < 4; i++) p[12 + i] = (u8)(a >> (8 * i));
}

int main(void) {
  void (*hook)(void) = (void (*)(void))(BASE | 1);
  u32 *saved = (u32 *)(BASE + ((u32)0));  /* あとで上書きする */
  int i;
  u8 *dst = (u8 *)BASE;
  const u8 *src = resident_bin;
  u32 n = (u32)(resident_bin_end - resident_bin);
  u32 ok = 0;
  for (i = 0; i < (int)n; i++) dst[i] = src[i];
  (void)saved;

  fakeSb1Ptr = fakeSb1;
  putV2();

  /* 1. 何も押していない → 仕掛からない */
  fakeMain[0] = 0x08059605;
  fakeKeys = 0x03FF;
  for (i = 0; i < 40; i++) hook();
  if (vblankCount == 40 && fakeMain[0] == 0x08059605) ok |= 1;

  /* 2. B が離れている → 仕掛からない */
  fakeKeys = 0x03FF & ~0x0004;
  for (i = 0; i < 40; i++) hook();
  if (fakeMain[0] == 0x08059605) ok |= 2;

  /* 3. 短く押しただけ（89 フレーム）→ 仕掛からない */
  fakeKeys = 0x03FF & ~0x0006;
  for (i = 0; i < 89; i++) hook();
  if (fakeMain[0] == 0x08059605) ok |= 4;

  /* 4. 90 フレーム目で仕掛かる */
  hook();
  if (fakeMain[0] != 0x08059605 && (fakeMain[0] & 1)) ok |= 8;
  result.cb = fakeMain[0];

  /* 5. そのまま押し続けても二重には仕掛けない */
  {
    u32 cb = fakeMain[0];
    for (i = 0; i < 40; i++) hook();
    if (fakeMain[0] == cb) ok |= 16;
  }

  /* 6. 本編の繰り返しが callback1 を呼ぶ → v2 が動き、callback1 が戻る */
  {
    void (*cb)(void) = (void (*)(void))fakeMain[0];
    cb();
    if (v2Mark == 1 && fakeMain[0] == 0x08059605) ok |= 32;
  }

  /* 7. callback1 が ROM でなければ仕掛からない */
  fakeKeys = 0x03FF;
  for (i = 0; i < 5; i++) hook();           /* いったん離す */
  fakeMain[0] = 0x03001234;
  fakeKeys = 0x03FF & ~0x0006;
  for (i = 0; i < 40; i++) hook();
  if (fakeMain[0] == 0x03001234) ok |= 64;

  /* 8. callback1 が 0（ヘルプ画面など）なら仕掛からない */
  fakeKeys = 0x03FF;
  for (i = 0; i < 5; i++) hook();
  fakeMain[0] = 0;
  v2Mark = 0;
  fakeKeys = 0x03FF & ~0x0006;
  for (i = 0; i < 90; i++) hook();
  if (fakeMain[0] == 0) ok |= 128;

  /* 9. v2 の先頭が push でなければ呼ばない（でも callback1 は戻す） */
  fakeKeys = 0x03FF;
  for (i = 0; i < 5; i++) hook();
  fakeSb1[0x3625] = 0x00;
  v2Mark = 0;
  fakeMain[0] = 0x08059605;
  fakeKeys = 0x03FF & ~0x0006;
  for (i = 0; i < 90; i++) hook();
  {
    void (*cb)(void) = (void (*)(void))fakeMain[0];
    if (fakeMain[0] == 0x08059605) ok |= 0;  /* 仕掛かっていない場合はここで落ちる */
    cb();
    if (v2Mark == 0 && fakeMain[0] == 0x08059605) ok |= 256;
  }

  result.ok = ok;
  result.vblank = vblankCount;
  result.v2 = v2Mark;
  result.state = *(u32 *)(BASE + n - 8);
  result.saved = *(u32 *)(BASE + n - 12);
  harness_done();
  for (;;) *(volatile u32 *)0x04000208 = 0;   /* 止める */
}
