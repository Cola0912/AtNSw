/* dense の試験用 ROM（自作）。ReadKeys の代役で、毎フレーム タイル 0x38〜 の点をバイトに戻して記録する */
typedef unsigned char u8; typedef unsigned short u16; typedef unsigned int u32;
#define REG(a) (*(volatile u16 *)(a))
#define NF 7
struct Result { u32 magic, ret, frames, dispcnt, bd, bdF, mapok, pixok; u8 shot[NF][4560]; };
volatile struct Result result __attribute__((section(".ewram_res")));
volatile u16 fakeMain[0x40] __attribute__((aligned(4)));
u16 fakePlttU[0x200] __attribute__((aligned(4))); u16 fakePlttF[0x200] __attribute__((aligned(4)));
extern const u8 dense_bin[]; extern const u8 dense_bin_end[];
static u32 frame;

void ReadKeys(void) {
  u32 t, by, r, c;
  if (frame < NF) {
    volatile u16 *m = (volatile u16 *)0x0600F800;
    for (t = 0; t < 570; t++) for (by = 0; by < 4; by++) {
      u32 tile = t < 352 ? 0x38 + t : 0x21D + (t - 352);
      volatile u32 *v = (volatile u32 *)(0x06008000 + tile * 32);
      u32 w = v[by * 2], w2 = v[by * 2 + 1];
      if (w != w2 || ((w ^ (w >> 4)) & 0x0F0F0F0F)) result.pixok |= 1u << frame;   /* 2 行とも同じ・2 ドットずつ同じ */
      result.shot[frame][t * 8 + by * 2] = (u8)(((w & 15) << 4) | ((w >> 8) & 15));
      result.shot[frame][t * 8 + by * 2 + 1] = (u8)((((w >> 16) & 15) << 4) | ((w >> 24) & 15));
    }
    if (frame >= 1) for (r = 0; r < 20; r++) for (c = 0; c < 30; c++) {
      u32 i = r * 30 + c;
      if (r >= 19) continue;
      u16 want = (u16)(0xE000 + (i < 352 ? 0x38 + i : 0x21D + (i - 352)));
      if (m[r * 32 + c] != want) result.mapok |= 1u << frame;
    }
  }
  frame++;
  fakeMain[0x2C / 2] = 0;
}

__attribute__((noinline)) void harness_done(void) { __asm__ volatile("" ::: "memory"); }

int main(void) {
  u32 i;
  result.magic = 0x44454E53;
  for (i = 0; i < 0x200; i++) { fakePlttU[i] = 0x1234; fakePlttF[i] = 0x1234; }
  REG(0x05000000) = 0x1234;
  u8 *dst = (u8 *)0x02030000;
  for (i = 0; i < (u32)(dense_bin_end - dense_bin); i++) dst[i] = dense_bin[i];
  REG(0x04000004) = 0x0008; REG(0x04000200) = 0x0001; REG(0x04000208) = 1; REG(0x04000000) = 0x1F40;
  u32 (*fn)(u32, u32, u32, u32) = (u32 (*)(u32, u32, u32, u32))((u32)dst | 1);
  result.ret = fn(0x08000000, 3, 2, 0);
  result.frames = frame;
  { volatile u32 *v = (volatile u32 *)0x06008000;   /* 使ったタイルが 0 に戻ったか */
    for (i = 0x38 * 8; i < 0x198 * 8; i++) if (v[i]) result.pixok |= 0x10000;
    for (i = 0x21D * 8; i < 0x2F7 * 8; i++) if (v[i]) result.pixok |= 0x10000; } result.dispcnt = REG(0x04000000); result.bd = REG(0x05000000); result.bdF = fakePlttF[0];
  harness_done();
  for (;;) ;
}
