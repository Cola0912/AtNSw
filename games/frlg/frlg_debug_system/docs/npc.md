# 独自 NPC・独自イベント（RamScript）

セーブデータの中には「RamScript」という、**話しかけたときに走るスクリプトを 1 本だけ持てる場所**がある。
もとは配布イベント（e カードや ふしぎなおくりもの）のための仕組みで、いまは空にしてある（995 バイト）。
ここに自分で組んだスクリプトを置けば、ゲーム中の好きな NPC が**自分のコード**を実行するようになる。

## 置き場所と決まり（ROM から読み取った switch_jp_fr の作り）

| 番地 | 中身 |
|---|---|
| SB1+0x361C | 検査値（CRC16 を 32 ビットに広げた物） |
| SB1+0x3620 | 目印 0x33 |
| SB1+0x3621 | マップ組（SB1+4 と一致すること） |
| SB1+0x3622 | マップ番号（SB1+5 と一致すること） |
| SB1+0x3623 | 話しかけた NPC の番号（local id）と一致すること |
| SB1+0x3624 | スクリプト本体（最大 995 バイト） |

- `GetRamScript` 0x0806CE34 … 上の 4 つが全部合い、検査値も合ったときだけ SB1+0x3624 を返す。
  どれか違えば、その NPC の本来のスクリプトが動く（**壊れていても安全側に倒れる**）。
  検査値が違ったときは RamScript を 0 で消す（0x0806CD7C）。
- 検査値 0x0806CD58 … `CalcCRC16WithTable(SB1+0x3620, 1000)`。表は 0x08214820、初期値 0x1121、
  最後に反転。多項式 0x8408 から作った表と完全に一致する（＝ PC 側で同じ値を出せる）。
  **1000 バイト**であって、pokefirered の `sizeof(struct RamScriptData)` = 999 ではない。

## スクリプトの命令（命令表 0x081662A0、212 個）

| 番号 | 命令 | 使い方 |
|---|---|---|
| 0x02 | end | スクリプトを終える |
| 0x03 | return | 呼び出し元へ戻る |
| 0x08 | gotostd | 標準スクリプトへ飛ぶ |
| 0x09 | callstd | 標準スクリプトを呼ぶ（表 0x08166D34、4 番が「文章＋ボタン待ち」） |
| 0x0F | loadword | 0 番の引き出しに 32 ビット値を入れる（文章の番地） |
| **0x23** | **callasm** | **スクリプトから 32 ビットの番地を読んで、そこを呼ぶ（Thumb は +1）** |

`msgbox` は `loadword 0, <文章の番地>` ＋ `callstd 4` の組み合わせ。文章はスクリプトの後ろに置き、
番地は SB1 から計算する（`ramscript.talk()` がやる）。

## 使い方

```powershell
python frlg_debug_system/tests/device/run_device_npc.py --walk        # 近い NPC に仕掛けて話しかける
python frlg_debug_system/tests/device/run_device_npc.py --clear       # 元の NPC に戻す
```

- `tools/installer/ramscript.py` … 検査値の計算、スクリプトの組み立て、v2 経由の書き込み
- `tools/installer/gametext.py` … 日本語をゲームの文字コードへ
- `tools/installer/objects.py` … いまのマップに出ている NPC の一覧（gObjectEvents 0x02036D68）
- `src/ram_writer/npc_launch.s` … callasm から呼ばれる飛び台（印を立てる／セーブの stage1 を呼ぶ）

## 気をつけること

- RamScript は**セーブに残る**。レポートを書いたあとで別の NPC に仕掛け直したいときは、先に `--clear`。
- 仕掛けた NPC の本来の用事（看護師の回復など）はその間できなくなる。消せば元に戻る。
- 文章の番地は SB1 の値から計算している。SB1 が動くと文章が化けるので、立ち上げ直したら入れ直す。
- callasm で呼ぶコードは**スクリプトの処理の中で動く**。長く止めると画面が固まるので、重い処理は
  「stage1 を呼ぶ」版の飛び台から始める（そちらは転送の受け口なので止まってよい）。
