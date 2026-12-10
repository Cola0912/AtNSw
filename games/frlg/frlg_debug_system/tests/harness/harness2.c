/* hexpad2 の試験用 ROM（自作）。ゲームの関数の代役と、run_harness2.py が作るキーの台本（script2.h） */
typedef unsigned char u8; typedef unsigned short u16; typedef unsigned int u32;
#define REG(a) (*(volatile u16 *)(a))
#include "script2.h"   /* NSCRIPT と script[][2] = {押しているボタン, フレーム数} */

extern const u8 hexpad_bin[]; extern const u8 hexpad_bin_end[];

struct Result { u32 magic, done, addWindow, fill, prints, removeWin, removeArg, copyBg, copyArg, frames, ret, calls, pal;
                u32 st[NSCRIPT]; };
volatile struct Result result __attribute__((section(".ewram_res")));
volatile u16 fakeMain[0x40] __attribute__((aligned(4)));   /* gMain の代役。+0x2C held, +0x2E new, +0x30 new */
u8 testmem[64] __attribute__((aligned(4)));
u16 fakePlttU[0x200] __attribute__((aligned(4))); u16 fakePlttF[0x200] __attribute__((aligned(4)));   /* 色の表の写し元の代役 */

static u32 frame, si, left;
static u16 held, prev;

int AddWindow(const void *t) { result.addWindow++; return 0; }
void FillWindowPixelBuffer(int w, int c) { result.fill++; }
void AddTextPrinterParameterized3(int w, int f, int x, int y, const u8 *col, int sp, const u8 *s) { result.prints++; }
void RemoveWindow(int w) { result.removeWin++; result.removeArg = w; }
void CopyBgTilemapBufferToVram(int bg) { result.copyBg++; result.copyArg = bg; }
__attribute__((used, noinline)) int add4(int a, int b, int c, int d) { result.calls++; return a + b + c + d + 0x1000; }

static u32 digit(u16 t) { return t == 0xF08F ? 0 : (t >= 0xE090 && t <= 0xE09E) ? (u32)(t - 0xE08F) : 0xF; }   /* 色のマス */

void ReadKeys(void) {
  frame++;
  if (left == 0) {
    if (si < NSCRIPT) {
      volatile u16 *m = (volatile u16 *)0x0600F800;    /* 0 行目: 結果 12-13 列、値 15-22 列 */
      u32 v = (digit(m[12]) << 4) | digit(m[13]), i;
      for (i = 17; i <= 22; i++) v = (v << 4) | digit(m[i]);
      result.st[si] = v;
      if (si == 2) result.pal = (fakePlttU[0xE5] == 0x03FF) | ((fakePlttF[0xEF] == 0x7E00) << 1) | ((*(volatile u16 *)0x050001CA == 0x03FF) << 2);                               /* 結果 8 ビット + 値の下 24 ビット */
      held = script[si][0]; left = script[si][1]; si++;
    } else {
      held = ((frame >> 3) & 1) ? 0 : (0x08 | 0x40);   /* 台本が尽きたら START+↑（終わる）を繰り返す */
      left = 1;
    }
  }
  left--;
  fakeMain[0x2C/2] = held;
  fakeMain[0x2E/2] = held & ~prev;
  fakeMain[0x30/2] = held & ~prev;
  prev = held;
}

__attribute__((noinline)) void harness_done(void) { result.done = 1; __asm__ volatile("" ::: "memory"); }

int main(void) {
  u32 i;
  result.magic = 0x48504144;
  { u32 k = 1; for (i = 0; i < 16; i++) { testmem[i] = 0x11 * k; k++; } }   /* 11 22 … FF 00 */
  for (i = 16; i < 64; i++) testmem[i] = 0;
  for (i = 0; i < 0x200; i++) { fakePlttU[i] = i * 5; fakePlttF[i] = i * 5; ((volatile u16 *)0x05000000)[i] = i * 5; }
  u8 *dst = (u8 *)0x02030000;
  for (i = 0; i < (u32)(hexpad_bin_end - hexpad_bin); i++) dst[i] = hexpad_bin[i];
  REG(0x04000004) = 0x0008; REG(0x04000200) = 0x0001; REG(0x04000208) = 1; REG(0x04000000) = 0x0100;
  int (*fn)(void) = (int (*)(void))((u32)dst | 1);
  result.ret = fn();
  result.frames = frame;
  for (i = 0; i < 0x200; i++) if (fakePlttU[i] != (u16)(i * 5) || fakePlttF[i] != (u16)(i * 5) || ((volatile u16 *)0x05000000)[i] != (u16)(i * 5)) result.pal |= 0x100;
  harness_done();
  for (;;) ;
}
