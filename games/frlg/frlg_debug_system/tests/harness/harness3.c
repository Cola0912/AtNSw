/* romdump の試験用 ROM（自作）。ReadKeys の代役で、毎フレーム BG0 の画面（30×20）をバイトに直して記録する */
typedef unsigned char u8; typedef unsigned short u16; typedef unsigned int u32;
#define REG(a) (*(volatile u16 *)(a))
#define NF 8
struct Result { u32 magic, ret, frames, dispcnt, bd, bdU, bdF; u8 shot[NF][20][30]; };
volatile struct Result result __attribute__((section(".ewram_res")));
volatile u16 fakeMain[0x40] __attribute__((aligned(4)));
u16 fakePlttU[0x200] __attribute__((aligned(4))); u16 fakePlttF[0x200] __attribute__((aligned(4)));
extern const u8 romdump_bin[]; extern const u8 romdump_bin_end[];
static u32 frame;

void ReadKeys(void) {
  u32 r, c;
  if (frame < NF) {
    volatile u16 *m = (volatile u16 *)0x0600F800;
    for (r = 0; r < 20; r++) for (c = 0; c < 30; c++) {
      u16 t = m[r * 32 + c];
      result.shot[frame][r][c] = (t >= 0xE08F && t <= 0xE18E) ? (u8)(t - 0xE08F) : (t == 0xF08F ? 0xEE : 0xFF);
    }
  }
  frame++;
  fakeMain[0x2C / 2] = 0;
}

__attribute__((noinline)) void harness_done(void) { __asm__ volatile("" ::: "memory"); }

int main(void) {
  u32 i;
  result.magic = 0x524F4D44;
  for (i = 0; i < 0x200; i++) { fakePlttU[i] = 0x1234; fakePlttF[i] = 0x1234; }
  REG(0x05000000) = 0x1234;
  u8 *dst = (u8 *)0x02030000;
  for (i = 0; i < (u32)(romdump_bin_end - romdump_bin); i++) dst[i] = romdump_bin[i];
  REG(0x04000004) = 0x0008; REG(0x04000200) = 0x0001; REG(0x04000208) = 1; REG(0x04000000) = 0x1F40;
  u32 (*fn)(u32, u32, u32) = (u32 (*)(u32, u32, u32))((u32)dst | 1);
  result.ret = fn(0x08000000, 3, 2);
  result.frames = frame; result.dispcnt = REG(0x04000000); result.bd = REG(0x05000000);
  result.bdU = fakePlttU[0]; result.bdF = fakePlttF[0];
  harness_done();
  for (;;) ;
}
