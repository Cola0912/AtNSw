# VBlank 常駐（B+SELECT で v2 を開く）

## これは何か
GBA の割り込みの表（gIntrTable）の VBlank の口を自分のコードに差し替え、毎フレーム、ボタンと
gMain.callback1 を見張る。合図がそろうと gMain.callback1 を踏み台に差し替え、本編の繰り返しが
それを呼んだところで hexpad v2 を起動する。

パソコン（ボックス整理 → 0xFFC9 入れ替え → さようなら → SELECT）の手順 57 秒が、**3.1 秒**になる。

## 合図
**フィールドで B + SELECT を 1.5 秒（90 フレーム）押しっぱなし。**

- 短い押しは数えない。v2 自身の入力は 1 バイトがボタンの組で、90 ms（約 5 フレーム）しか押さないため。
  会話送りの B 連打でも開かない。
- L・R は使わない。このセーブのボタンモードでは、どちらもヘルプ画面を開いてしまう。
- フィールド（gMain.callback1 == 0x08059605）以外では開かない。v2 はフィールドの画面設定を前提に描くので、
  ほかの画面で開くと**何も見えないまま裏で動く**。そこへボタンを押すと v2 への入力になり、実機が落ちる（実際に落ちた）。

## 置き場所
| もの | アドレス |
|---|---|
| resident 本体（172 バイト） | 0x03004864〜0x0300490F |
| resident_tramp（踏み台） | 0x030048A8 |
| saved（元の callback1） | 0x03004904 |
| state（1 = v2 が動いている） | 0x03004908 |
| held（何フレーム押されたか） | 0x0300490C |
| gIntrTable[4]（VBlank の口） | 0x03002740（元の値 0x0800071D） |

ROM から参照されていない RAM を数え（tools/analysis/ram_refs.py）、目印を書いて
マップ移動・メニュー・パソコン・ヘルプ画面を通しても残ることを実機で確かめた（tools/analysis/probe_free_ram.py）。
ほかの候補: 0x03004924、0x0203A180、0x0203A300、0x02037B60。

## 入れ方・外し方
```
python frlg_debug_system/tools/installer/install_resident.py        # 入れる（v2 を開いた状態で）
python frlg_debug_system/tools/installer/install_resident.py --off  # gIntrTable[4] を元に戻す
```
コードを書き換えるときは必ず先に `--off`。生きている割り込み処理を書き換えると落ちる。

## 大事な注意
- **IWRAM なので、電源を切る・リセットすると消える。** セーブには入っていない。
  起動するたびに入れ直す（パソコン経由で v2 を開いてから install_resident.py）。
- ARM7TDMI の `pop {pc}` は ARM/Thumb を切り替えない。IntrMain は ARM で呼ぶので、
  戻りは `pop {r3}` + `bx r3`。これを間違えると起動直後に固まる（固まった）。
- 固まったときは HOME → X → 終了する → 起動し直す。本体更新を聞かれたら「このままはじめる」。
  セーブは無事（71:05 で確認済み）。

## 試験
`python frlg_debug_system/tests/harness/run_harness5.py` で、試験用 ROM の上で 9 項目を確かめる
（押していない／片方だけ／89 フレームでは開かない／90 フレーム目で開く／二重に仕掛けない／
踏み台が callback1 を戻して v2 を呼ぶ／フィールド以外では開かない／callback1 が 0 でも開かない／
v2 の先頭が push でなければ呼ばない）。
