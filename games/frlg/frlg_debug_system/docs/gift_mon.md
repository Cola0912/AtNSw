# 配布ポケモン（優先順位 8 の下ごしらえ）

第 3 世代のポケモン 1 匹は 80 バイト（手持ちは後ろに 20 バイト足して 100 バイト）。
本体 48 バイトは **PID ^ おやの ID** で XOR してあり、12 バイトずつ 4 つの塊を PID % 24 の順に
並べてある。検査値はほどいた 48 バイトを 16 ビットずつ足した物。

- `tools/installer/pokemon.py` … 読み書き（decode / encode）と、配布用に 1 匹作る `make()`。
  性格 = PID % 25、色違い = TID^SID^PID上^PID下 < 8、経験値は 6 種類の曲線に対応。
- `tools/analysis/savefile.py` … セーブファイル（128 KiB）を区画に分け、新しい方の組から
  SaveBlock1・SaveBlock2・ボックスを取り出す。
- `tools/installer/give_mon.py` … 作った 80 バイトを**空いている箱の枠**に書く（v2 経由）。

## 確かめたこと（PC 上、2026-12-12）

本物のセーブ（switch_jp_fr_74-20.sav）に入っている 36 匹すべてで
**検査値が合い、読んで書き直すと 1 バイトも違わない**（`tests/test_pokemon.py`）。
手持ちは SaveBlock1+0x34 が数、+0x38 から 100 バイトずつ。
ボックスは gPokemonStoragePtr(0x03004240) の先 +4 から 80 バイト × 30 × 14 箱。

## 使い方

```powershell
python frlg_debug_system/tools/installer/give_mon.py --species 151 --level 5 --shiny --nature 11
```

既定では作って見せるだけ。`--write` を付けると実機の空き枠に書く（RAM のみ。残すならレポート）。

## 触らない所

箱 1・3・12・13・14 は編集環境（0xFFC9・ピカチュウ・完成版エディタ）なので、道具の側で拒否する。
空（80 バイトぜんぶ 0）の枠にしか書かない。

## NPC が配る（最小形）

`src/ram_writer/gift_mon.s`（92 バイト、位置に依存しない）は、用意しておいた 80 バイトを
指定した箱の**空き枠**に写し、入れた枠の番号を印に書く。RamScript から

    文章（msgbox）→ callasm(gift_mon) → 終わり

と並べれば、**NPC に話しかけるとポケモンをもらえる**。

- エミュレーター `tests/emu/run_emu_gift.py` … 合格（箱 5 の 1 番目に色違いミュウ、検査値も一致）
- 実機 `tests/device/run_device_gift.py --obj 4 --box 5` … `--undo` で入れた 1 匹を消せる

## 図鑑の旗（2026-12-12、本物のセーブから割り出し）

| 置き場所 | 中身 |
|---|---|
| SaveBlock2+0x18 | 図鑑の構造体（+2 が全国図鑑の合図 0xDA） |
| SaveBlock2+0x28 | 捕まえた（52 バイト、種族番号-1 のビット） |
| SaveBlock2+0x5C | 見た |
| SaveBlock1+0x05F8 | 見た（控え 1） |
| SaveBlock1+0x3A18 | 見た（控え 2） |

「見た」は 3 か所が同じでないといけない。`tools/installer/dex.py` の `register()` が 4 か所まとめて
立てる（`give_mon.py --dex`）。本物のセーブで、捕まえた ⊆ 見た、控え 2 つが一致、ヒトカゲは
捕まえた・フシギダネは見ただけ…と筋が通っていることを確認（`tests/test_dex.py`）。

## これから

- ゲーム本来の givemon（スクリプト命令 **0x79**、引数は 種族 u16・レベル u8・道具 u16 ＋ 予備 9 バイト）
  を使う形。手持ちが満杯のときの扱いや「おや」の扱いを game 任せにできるが、PID は選べない。
  giveegg は 0x7A（0x080A4CA0 を呼ぶ）。
- NPC のスクリプトから図鑑の旗も立てる（いまは PC 側から立てる）
