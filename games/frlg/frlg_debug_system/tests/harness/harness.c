/* hexpad の試験用 ROM（自作）。ゲームの関数の代役と、決めた順番のキー入力 */
typedef unsigned char u8; typedef unsigned short u16; typedef unsigned int u32;
#define REG(a) (*(volatile u16 *)(a))

extern const u8 hexpad_bin[]; extern const u8 hexpad_bin_end[];

struct Result { u32 magic, done, addWindow, fill, prints, removeWin, removeArg, copyBg, copyArg, frames, ret; u16 st[64]; };
volatile struct Result result __attribute__((section(".ewram_res")));
volatile u16 fakeMain[0x40] __attribute__((aligned(4)));   /* gMain の代役。+0x30 にキーを入れる */
u8 testmem[64] __attribute__((aligned(4)));

/* キーの台本: {フレーム, キー}。A=1 B=2 SELECT=4 START=8 R=0x10 L=0x20 U=0x40 D=0x80 R=0x100 L=0x200 */
#define RT 0x10
#define KA 1
#define KB 2
#define KL 0x200
#define KR 0x100
#define UP 0x40
#define DN 0x80
#define LT 0x20
#define ST 8
static const u16 script[][2] = {
  /* アドレスを testmem に（実行時に main が台本の数字を差し込む） */
  {10,RT},{12,RT},{14,RT},{16,RT},{18,RT},{20,RT},{22,RT},{24,RT},{26,UP},
  /* 書く: 11 → 5A */
  {30,RT|KA},{32,RT|KA},{34,RT|KA|KL},{36,RT|KB|KR},{38,DN},
  /* 変更前の値が違う: 33 → 77（testmem[1] は 22） */
  {42,RT|KA|KB},{44,RT|KA|KB},{46,RT|KA|KB|KL},{48,RT|KA|KB|KL},{50,DN},
  /* 個数が違う: 3 けたで ↓ */
  {54,RT},{56,RT},{58,RT},{60,DN},
  /* 書けない場所 08000000 */
  {64,RT},{66,RT|KR},{68,RT},{70,RT},{72,RT},{74,RT},{76,RT},{78,RT},{80,UP},
  {84,RT},{86,RT},{88,RT},{90,RT},{92,DN},
  /* 消す・ページ送り・戻る */
  {96,RT|KA},{98,LT},{100,DN},{102,UP},
  {110,ST},
};
static u32 frame, si;
static u16 patched[sizeof(script)/4][2];

int AddWindow(const void *t) { result.addWindow++; return 0; }
void FillWindowPixelBuffer(int w, int c) { result.fill++; }
void AddTextPrinterParameterized3(int w, int f, int x, int y, const u8 *col, int sp, const u8 *s) { result.prints++; }
void RemoveWindow(int w) { result.removeWin++; result.removeArg = w; }
void CopyBgTilemapBufferToVram(int bg) { result.copyBg++; result.copyArg = bg; }
void ReadKeys(void) {
  u16 k = 0;
  frame++;
  if (si < sizeof(script)/4 && patched[si][0] == frame) {
    volatile u16 *m = (volatile u16 *)0x0600F800;   /* 直前の操作の結果（0 行目 20・21 列） */
    result.st[si] = (u16)(((m[20] - 0xF0A0) << 4) | (m[21] - 0xF0A0));
    k = patched[si][1]; si++;
  }
  fakeMain[0x30/2] = k;
  if (frame > 2000) { /* 終わらないときの安全弁 */ fakeMain[0x30/2] = ST; }
}

__attribute__((noinline)) void harness_done(void) { result.done = 1; __asm__ volatile("" ::: "memory"); }

int main(void) {
  u32 i, a = (u32)testmem, n;
  result.magic = 0x48504144;
  { u32 k = 1; for (i = 0; i < 64; i++) { testmem[i] = 0x11 * k; k = (k == 15) ? 1 : k + 1; } }   /* 11 22 33 … */
  for (i = 0; i < sizeof(script)/4; i++) { patched[i][0] = script[i][0]; patched[i][1] = script[i][1]; }
  for (i = 0; i < 8; i++) {          /* 最初の 8 回の → に testmem のアドレスのけたを入れる */
    n = (a >> (28 - 4*i)) & 0xF;
    patched[i][1] = RT | ((n & 1) ? KA : 0) | ((n & 2) ? KB : 0) | ((n & 4) ? KL : 0) | ((n & 8) ? KR : 0);
  }
  /* RAM へ写して実行（実機と同じく RAM の上で動かす） */
  u8 *dst = (u8 *)0x02030000;
  for (i = 0; i < (u32)(hexpad_bin_end - hexpad_bin); i++) dst[i] = hexpad_bin[i];
  REG(0x04000004) = 0x0008;          /* VBlank の割り込みを出す */
  REG(0x04000200) = 0x0001;          /* IE */
  REG(0x04000208) = 1;               /* IME */
  REG(0x04000000) = 0x0100;          /* BG0 を表示 */
  int (*fn)(void) = (int (*)(void))((u32)dst | 1);
  result.ret = fn();
  result.frames = frame;
  harness_done();
  for (;;) ;
}
