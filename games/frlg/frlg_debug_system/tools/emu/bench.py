"""実機とそっくり同じ ROM・セーブを mGBA で動かし、ペイロードを試す台。

  from bench import Bench, B_, SELECT
  with Bench() as b:
      b.to_field()                       # タイトルから「つづきから」でフィールドまで（約 25 秒）
      b.write(0x03004864, payload)       # 常駐コードを置く
      b.u32w(0x03002740, 0x03004865)     # VBlank の割り込み表に入れる
      b.press(B_ | SELECT, 100)          # 100 フレーム押しっぱなし
      print(b.shot())                    # 画面を PNG で取る

ボタンの入れ方: mGBA の GDB スタブは 1 回止めるのに 55 ms かかるので、毎フレーム止めると 18 fps
しか出ない。そこで ReadKeys が読む定数（ROM 0x0800061C = 0x04000130）を RAM の番地に書き換え、
そこへ押しているキーを書く。こうすると**止めずに**操作でき、60 fps のまま動かせる。
フレーム単位で正確に合わせたいとき（乱数調整など）は step_frames() を使う（18 fps）。
"""
import shutil
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAME = HERE.parents[2]
ROOT = GAME.parents[1]
MGBA = ROOT / 'external' / 'toolchains' / 'mgba' / 'mGBA-0.10.5-win64' / 'mGBA.exe'
ROM8 = GAME / 'data' / 'research' / 'rom' / 'switch_jp_fr.gba'
# Switch 版は 0x08C00000 より先のデータも使う（戦闘の準備が 0x08C0051C などを LZ77 で展開する。2026-12-13
# 書き込みの見張りで分かった）。8 MB の像だと先が無く、展開の大きさがでたらめになって戦闘・パソコンが真っ黒になる。
# だから 16 MB の読み出し像があればそちらを使う（docs/red_event_research.md §6）。
ROM16 = GAME / 'data' / 'research' / 'rom' / 'switch_jp_fr_16m.bin'
ROM = ROM16 if ROM16.exists() else ROM8
def _newest_save():
    """data/research/save/switch_jp_fr_<時>-<分>.sav のうち、プレイ時間がいちばん長いもの（tools/installer/dump_save2.py が作る）"""
    import re
    best = None
    for p in (GAME / 'data' / 'research' / 'save').glob('switch_jp_fr_*.sav'):
        m = re.fullmatch(r'switch_jp_fr_(\d+)-(\d+)\.sav', p.name)
        if m and (best is None or (int(m[1]), int(m[2])) > best[0]):
            best = ((int(m[1]), int(m[2])), p)
    return best[1] if best else GAME / 'data' / 'research' / 'save' / 'switch_jp_fr_74-20.sav'


SAV = _newest_save()
WORK = Path.home() / 'AppData' / 'Local' / 'Temp' / 'frlg_bench'

sys.path.insert(0, str(HERE))
from gdbrsp import Rsp  # noqa: E402

A, B_, SELECT, START, RIGHT, LEFT, UP, DOWN, R, L = 1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80, 0x100, 0x200

READ_KEYS_LIT = 0x0800061C      # ReadKeys が ldr で読む定数（中身 0x04000130）
READ_KEYS_BP = 0x080005E6       # ldrh r1,[r0] の直後。1 フレームに 1 回通る
FAKE_KEYS = 0x086C1400          # ROM の後ろの空き（ゲームは ROM を書かないので消えない。
                                # EWRAM に置くと起動時に消される＝全ボタン押しっぱなしになる）
GMAIN = 0x030022E0
HELD, NEW, CB1 = GMAIN + 0x28, GMAIN + 0x2A, GMAIN
FIELD_CB1 = 0x08059605
VBLANK_SLOT = 0x03002740
ORIG_VBLANK = 0x0800071D
RNG = 0x03004230
SB1PTR, SB2PTR = 0x03004238, 0x0300423C
KEYINPUT = 0x04000130
FAKE_HW = 0x086C1410            # 自作ペイロードが読むキーの出どころ（ROM の空き）


V2_DIRS = {0: UP, 1: UP | RIGHT, 2: RIGHT, 3: DOWN | RIGHT, 4: DOWN, 5: DOWN | LEFT, 6: LEFT, 7: UP | LEFT}


def v2_keys(b, cmd=False):
    """hexpad v2 の 1 バイト（または命令）に対応するボタン。tools/installer/hexpad2_io.keys_for と同じ並び。
    下 3 ビットが十字キーなので、どのバイトにも必ず方向が入る（命令 00 = UP+START）"""
    k = V2_DIRS[b & 7]
    for bit, m in ((3, A), (4, B_), (5, R), (6, L), (7, SELECT)):
        if b >> bit & 1:
            k |= m
    return k | (START if cmd else 0)


def patch_keyinput(code, addr=FAKE_HW):
    """ペイロードの中の KEYINPUT 定数を、こちらから書ける番地に差し替える。

    mGBA は KEYINPUT（0x04000130）への書き込みを受け付けないので、
    常駐コードのように KEYINPUT を直に読むものは、このすり替えで試す。
    返り値 (差し替えたコード, 差し替えた数)"""
    b = bytearray(code); n = 0
    for i in range(0, max(0, len(b) - 3), 4):
        if struct.unpack_from('<I', b, i)[0] == KEYINPUT:
            struct.pack_into('<I', b, i, addr); n += 1
    return bytes(b), n

import winio  # noqa: E402


class Bench:
    def __init__(self, rom=ROM, sav=SAV, scale=2, work=WORK, fake_keys=True):
        self.work = Path(work); self.work.mkdir(parents=True, exist_ok=True)
        for p in self.work.glob('*.png'): p.unlink()
        self.rom = self.work / 'fr.gba'
        shutil.copy(rom, self.rom)                      # 元のバックアップは触らない
        if sav is not None:
            shutil.copy(sav, self.rom.with_suffix('.sav'))
        self.mg = subprocess.Popen([str(MGBA), '-g', f'-{scale}', '-C', 'pauseOnFocusLost=0', str(self.rom)])
        for _ in range(40):
            time.sleep(0.25)
            try:
                self.r = Rsp(); break
            except OSError:
                continue
        else:
            raise RuntimeError('mGBA に繋がらない')
        self.frame = 0
        self.fake = False
        self._stop = threading.Event()
        self._dlg = threading.Thread(target=self._watch_dialogs, daemon=True)
        self._dlg.start()
        if fake_keys:
            self.r.write(FAKE_KEYS, (0x3FF).to_bytes(4, 'little'))
            self.r.write(READ_KEYS_LIT, FAKE_KEYS.to_bytes(4, 'little'))
            self.fake = True

    def _watch_dialogs(self):
        """mGBA のモーダル（BIOS の警告など）は出たままだとエミュレーションごと止まるので閉じ続ける"""
        while not self._stop.wait(0.3):
            try:
                n = winio.close_dialogs(self.mg.pid)
                if n:
                    self.dialogs_closed = getattr(self, 'dialogs_closed', 0) + n
            except Exception:
                pass

    # --- 走らせる ---
    def run(self, seconds):
        """60 fps のまま走らせる（止めない）"""
        self.r.cont(); time.sleep(seconds); self.r.interrupt()
        self.frame += int(seconds * 59.73)
        return self.frame

    def step_frames(self, n, keys=None):
        """フレーム単位できっちり進める（18 fps）。keys を渡すとその間だけ押す"""
        self.r.bp(READ_KEYS_BP)
        try:
            self.r.cont(); self.r.wait_stop(30)
            for _ in range(n):
                if keys is not None:
                    self.r.set_reg(1, 0x3FF ^ keys)
                self.r.cont(); self.r.wait_stop(30)
                self.frame += 1
        finally:
            self.r.bp_del(READ_KEYS_BP)
        return self.frame

    # --- ボタン ---
    def hold(self, keys):
        if not self.fake:
            raise RuntimeError('fake_keys=False では hold は使えない')
        self.r.write(FAKE_KEYS, (0x3FF ^ keys).to_bytes(4, 'little'))

    def press(self, keys, frames=10, after=20):
        """keys を frames フレーム押して離し、after フレーム待つ（止めずに動かす）"""
        self.hold(keys); self.run(frames / 59.73)
        self.hold(0)
        if after:
            self.run(after / 59.73)
        return self.frame

    def hold_hw(self, keys):
        """patch_keyinput で差し替えたペイロード向けに、押しているキーを置く"""
        self.u32w(FAKE_HW, 0x3FF ^ keys)

    def press_hw(self, keys, frames, at):
        """本物の KEYINPUT を毎フレーム書く。常駐コードのように KEYINPUT を直に読むものを試す用。
        at はそのコードの入口（毎フレーム必ず通る所）。キーを読む前に書き込みたいので、そこで止める"""
        self.r.bp(at)
        try:
            for _ in range(frames):
                self.r.cont(); self.r.wait_stop(30)
                self.r.write(0x04000130, (0x3FF ^ keys).to_bytes(2, 'little'))
                self.frame += 1
        finally:
            self.r.bp_del(at)
        return self.frame

    def v2_press(self, byte, cmd=False, frames=6, after=12):
        """開いている hexpad v2 に 1 バイト（cmd=True なら命令）を入れる"""
        return self.press(v2_keys(byte, cmd), frames, after)

    def stream(self, seq):
        """1 フレームに 1 つずつキーを差し替えて流す（高速入力の試験用。すき間なし）"""
        self.r.bp(READ_KEYS_BP)
        try:
            self.r.cont(); self.r.wait_stop(30)
            for keys in seq:
                self.r.set_reg(1, 0x3FF ^ keys)
                self.r.cont(); self.r.wait_stop(30)
                self.frame += 1
        finally:
            self.r.bp_del(READ_KEYS_BP)
        return self.frame

    # --- 読み書き ---
    def read(self, a, n): return self.r.read(a, n)
    def write(self, a, d): self.r.write(a, d)
    def u32(self, a): return self.r.u32(a)
    def u16(self, a): return self.r.u16(a)
    def u32w(self, a, v): self.r.write(a, v.to_bytes(4, 'little'))

    # --- 段取り ---
    def pos(self):
        sb1 = self.u32(SB1PTR)
        return self.u16(sb1), self.u16(sb1 + 2)

    def to_field(self, tries=40, settle=12):
        """タイトル →「つづきから」→ あらすじ → 動けるフィールドまで。
        A はタイトルでもメニューでも「次へ」。あらすじの字送りは B（物に話しかけないため）"""
        self.run(12.0)                                   # ロゴと導入
        for i in range(tries):
            if self.u32(CB1) == FIELD_CB1:
                break
            self.press(START if i % 2 == 0 else A, 10, 40)   # タイトルは START、メニューは A
        else:
            raise RuntimeError(f'フィールドに出られない（cb1 = {self.u32(CB1):08X}）')
        for _ in range(settle):                          # あらすじが終わって動けるようになるまで
            p0 = self.pos()
            self.press(DOWN, 16, 16)
            if self.pos() != p0:
                self.press(UP, 16, 16)                   # 試しに動いた分を戻す
                return self.frame
            self.press(B_, 10, 40)
        raise RuntimeError('あらすじが終わらない（動けない）')

    def shot(self, wait=1.3):
        """mGBA に画面を保存させて、その PNG の場所を返す（止めていると描かないので走らせる）"""
        before = set(self.work.glob('*.png'))
        for i in range(5):
            self.r.cont()
            hwnd = winio.main_window(self.mg.pid)
            if hwnd:
                winio.focus(hwnd)        # 前面でないと Qt が F12 を拾わない
                winio.tap(hwnd, 0x7B, hold_ms=150 + 50 * i)      # F12 = 画面を保存
            time.sleep(wait + 0.4 * i)
            self.r.interrupt()
            new = sorted(set(self.work.glob('*.png')) - before)
            if new:
                return new[-1]
        return None

    def close(self):
        self._stop.set()
        try:
            self.r.close()
        except Exception:
            pass
        self.mg.kill()

    def __enter__(self): return self
    def __exit__(self, *a): self.close()
