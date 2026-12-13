# 初代レッド戦 調査記録（RED-0）

確かさの段階を、各項目の末尾に次の印で書く。

| 印 | 意味 |
|---|---|
| 【資料】 | pokefirered（英語版の分解ソース）などの資料で確かめた。日本語版の番地はまだ確かめていない |
| 【ROM】 | Switch 日本語版 FR の ROM 像（`data/research/rom/switch_jp_fr.gba`、版 0x0A）を逆アセンブルして確かめた |
| 【推定】 | 資料と ROM から筋が通るが、動かしてはいない |
| 【エミュ】 | mGBA（同じ ROM・セーブ）で動かして確かめた |
| 【実機】 | Switch 実機で確かめた |

## 1. 赤・緑の ROM（2026-12-13）

| ファイル（`F:\AutoNSW\実機データ\Game Boy\`） | 大きさ | SHA-1 | 対応 |
|---|---:|---|---|
| `Pokémon Red.gb` | 524 288 | `ef74c79cded14204ac79e77f4964d9cb25003120` | pokegreen `roms.sha1` の pokered11.gb（日本語 赤 V1.1） |
| `Pokémon Green.GB` | 524 288 | `4b97cd44aa3f0dd290bfe7b3ac17b7bd8270897b` | 同 pokegreen11.gb（日本語 緑 V1.1） |

- ヘッダ: タイトル `POKEMON RED`、仕向け 0（日本）、版 1。【ROM】
- 分解ソースは pokegreen（Narishma-gb）が V1.1 にバイト単位で対応する。素材の位置はここから引く。【資料】
- 初代のレッドの正面画像は `gfx/player/red.png`、フィールドの絵は `gfx/sprites/red.png`。【資料】
- ROM と取り出した素材は `games/frlg/.gitignore` で除外する（`frlg_debug_system/data/red_event/` は `*.json` だけ含める）。
- 確かめる道具: `tools/red_event/identify_rom.py`。

## 2. 戦闘の始め方の比較

| 方式 | 良い点 | 困る点 | 判定 |
|---|---|---|---|
| ふつうのトレーナー戦（`trainerbattle`） | 道具・賞金・負けたら目の前が真っ暗、が本来どおり | 相手の手持ちが ROM の `gTrainers` から作り直される（`CreateNPCTrainerParty`）。ROM は書けない | ✗ |
| トレーナータワー型 | 手持ちを作り直さない | 名前・せりふを `sTrainerTowerOpponent`（戦闘のときに確保）とマップから取る。せりふは EasyChat だけ | ✗ |
| **e-Reader 型（`special StartSpecialBattle`、0x8004=2）** | 手持ちを作り直さない。名前・クラス・絵を SB2 から取る。負けても真っ暗にならず台本へ戻る | 戦闘中に道具が使えない。賞金・経験値なし。図鑑の「見た」が立たない | **採用** |

e-Reader 型で決まること（pokefirered）【資料】:

- `CreateNPCTrainerParty` は `BATTLE_TYPE_EREADER_TRAINER` のとき手持ちを作り直さない（battle_main.c）。
- AI は `CHECK_BAD_MOVE | TRY_TO_FAINT | CHECK_VIABILITY`（いちばん強い組み合わせ）。
- 名前は `ereaderTrainer.name` の 5 文字、クラス名は `gFacilityClassToTrainerClass[trainerClass]`、
  絵は `gFacilityClassToPicIndex[trainerClass]`。`FACILITY_CLASS_RED`=134 → `TRAINER_PIC_RED`、`TRAINER_CLASS_PLAYER`。
- 勝つと `MUS_VICTORY_TRAINER` を鳴らし `BattleScript_BattleTowerTrainerBattleWon`（「〜に かった！」、
  負けたときの台詞は出さない）。負けると `BattleScript_EReaderOrSecretBaseTrainerEnd`（お金は減らない）。
- 戦闘のあと `CB2_FinishEReaderBattle` → 別れの文（EasyChat）を gStringVar4 に作るだけ →
  `CB2_ReturnToFieldContinueScriptPlayMapMusic` で台本へ戻る。
- 戦闘中に「バッグ」を選ぶと「つかえません」になる（`B_ACTION_USE_ITEM`）。**第 3 世代の通常のトレーナー戦と
  違う点**。直すなら戦闘中の常駐コードで型の旗を外す必要がある（RED-7 の宿題）。

## 3. 日本語版の番地（switch_jp_fr）

| 名前 | 番地 | 確かめ方 |
|---|---|---|
| 台本の命令表 | 0x081662A0 | 既存（docs/npc.md）【ROM】 |
| `ScrCmd_special` | 0x0806CFA4 | 命令 0x25【ROM】 |
| specials の表 | 0x08166644（444 個、pokefirered と同じ数） | `ScrCmd_special` の定数【ROM】 |
| `HealPlayerParty` | 0x080A4B4C（0 番） | 表【ROM】 |
| `GetBattleOutcome` | 0x080CF264（180 番） | 表。中身は `ldrb [gBattleOutcome]`【ROM】 |
| `StartSpecialBattle` | 0x080EB158（236 番） | 表。中身が pokefirered と同じ形【ROM】 |
| `gBattleOutcome` | 0x02023DE6 | `GetBattleOutcome` の定数【ROM】 |
| `sSpecialVar_0x8004_Copy` | 0x0203AA2C | `StartSpecialBattle` の定数【ROM】 |
| `gSpecialVar_0x8004` | 0x02036FF0 | 同【ROM】 |
| `gBattleTypeFlags` | 0x02022AA8 | 同（0x808 = EREADER｜TRAINER を書く）【ROM】 |
| `gTrainerBattleOpponent_A` | 0x020385DE | 同（0 を書く）【ROM】 |
| `gEnemyParty` | 0x02023F88 | 同（`ZeroEnemyPartyMons` 0x08040934 のあと `CreateBattleTowerMon` 0x08040FA4 の写し先）【ROM】 |
| SB2 `battleTower.ereaderTrainer` | SB2+0x4A0（手持ち 3 匹は +0x4D4、1 匹 0x2C） | 同（`0x4D4 + i*0x2C`）。英語版と同じ並び【ROM】 |
| `gFacilityClassToPicIndex` | 0x08209BB8 | pokefirered の表の 150 バイトをそのまま探して一致【ROM】 |
| `ScriptReadWord` | 0x0806C9B8 | 【ROM】 |
| `_call_via_r0` / `_call_via_r1` | 0x081C73A8 / 0x081C73AC（`bx r0` / `bx r1`） | 【ROM】 |
| `ScrCmd_callasm`（0x23） | 0x0806D00C | `ScriptReadWord` → `_call_via_r0`【ROM】 |
| `SetSaveBlocksPointers` の幅 | 0〜124（4 の倍数） | `Random() & 0x7C`（load_save.c）【資料】 |

## 4. どこに置かれても動く RamScript の作り

SaveBlock1 は**戦闘に入るとき**（`CB2_InitBattle` → `MoveSaveBlocks_ResetHeap`）と**フィールドに戻るとき**
（`InitOverworldBgs`）に、0〜124 バイトの範囲で置き直される【資料】。RamScript（SB1+0x3624）も一緒に動くので:

1. **文章**: `setvaddress 0` のあと `vmessage <差>`。`sAddressOffset = 0 − (setvaddress の番地)` になるので、
   `vmessage` は「setvaddress の番地＋差」を読む（scrcmd.c）【資料】。
2. **コード**: `callasm 0x081C73B1` ＋ `A0 E1`。`ScrCmd_callasm` は `ScriptReadWord` の直後に `_call_via_r0` を呼ぶ。
   `ScriptReadWord` は最後に `pop {r1}; bx r1` で戻るので **r1 は戻り先**（最初に r1 を使う形にしたら
   callasm を回り続けて固まった。2026-12-13【エミュ】）。残っているのは r2 = 引数の 3 バイト目、
   r3 = `ScriptContext`【ROM】。`0x081C73B0` は `bx r2`（`_call_via_r2`）。引数の 3 バイト目を 4 バイト境界に
   置いて ARM で入ると、引数の残り `1C 08` と次の `A0 E1` が `0xE1A0081C`（`mov r0, r12, lsl r8`、害なし）になり、
   その次から自分のコード（ARM で自分の番地を取って Thumb に切り替える）が続く。
   SaveBlock1 の置き直しは 4 の倍数なので、境界はくずれない【推定】。
3. **戦闘のあとの続き**: 台本の続きの番地（`ctx->scriptPtr`）は古い SB1 を指したまま残る。新しい SB1 では
   同じ番地に、台本の −124〜+124 バイトずれた所が来る。そこで `waitstate` の前後を次のようにした:
   - W−123〜W−3: `nop`（0x00）
   - W−2: `compare_local_to_value 0, 0`（3 バイト。W−1 と W を引数として飲み込む）
   - W: `waitstate`（コードがここへ `ctx->scriptPtr` を合わせる）
   - W+1〜W+124: `nop`
   - その先に「戦ったあと」（`setvaddress` からやり直す）
   ずれが +4k なら W−3−… の nop から入り、W−2 の命令で W を飛び越える。−4k なら W+1 より後ろの nop から入る。
   `module_builder.check_sled()` が 63 通りのずれを全部たどって確かめる。

置き場所:

| 何 | どこ | 大きさ | 残るか |
|---|---|---:|---|
| 台本＋コード＋見出し＋せりふ | SB1+0x3624（RamScript） | 542 / 995 | レポートで残る |
| レッドの手持ち | SB2+0x160（R/S の名残のバトルタワー記録 `records[]` の中） | 600 | レポートで残る |
| e-Reader トレーナーの見出し | SB2+0x4A0 | 0x34 | 戦うたびにコードが書き直す |

ほかに使っていない所（日本語版の ROM で、この番地を名指しする定数が 1 つも無いことを確かめた【ROM】）:
SB1+0x348C〜0x361B（400 バイト、`unused_348C`）、SB1+0x3A08（16 バイト、`recordMixingGift`）。
並びが英語版と同じことは、前後の 0x3120・0x361C・0x3A18・0x3D38 が日本語版でも使われていることで確かめた。

SB2+0x0B0〜0x4A0（`BattleTowerData` の記録部分）は FRLG では読む台本が無い（specials の 242〜257 番は
どのマップの台本からも呼ばれない）【資料】。新しく始めたときに 0 で消される（new_game.c）だけ。
既存の道具（stage1 SB2+0xB20、完成版エディタ SB2+0xC98〜0xE17、暗号の鍵 SB2+0xF20 以降）とは重ならない。

## 6. エミュレーターで戦闘が真っ黒になっていた理由（2026-12-13）

ユーザーから「エミュレーターだと戦闘やパソコンが黒い画面になる」「起動時に BIOS の警告が出る」と聞いた。調べた結果:

1. **ROM 像が 8 MB しかなかった**（主因）。戦闘の型 `gBattleTypeFlags` に書き込みの見張り（GDB Z2）を掛けると、
   `CB2_InitBattle`（0x08012ED0）の中の `LZ77UnCompWram`（svc 0x11、0x081C7370）が 0x3529215A を書いていた。
   展開元は 0x08C0051C・0x08C004D8 で、8 MB の像の外。mGBA は先を読めず、展開の大きさが 0x28F02 など
   でたらめになってメモリを上書きしていた。16 MB の読み出し像（`switch_jp_fr_16m.bin`）のその場所には
   まともな見出し（大きさ 0x1000・0x40）がある【エミュ】【ROM】。→ `tools/emu/bench.py` は 16 MB の像を使うように直した。
2. **Switch 版にしかない BIOS 命令**。ROM には本来の BIOS に無い svc 0x40・0x41・0x42・0x44・0x4C・0x62 の包み
   （0x0800C1F0〜0x0800C37C）がある【ROM】。mGBA の BIOS の代わり（HLE）はこれを知らないので
   「未実装の BIOS 呼び出し」と出る。何をする命令かはまだ分からない（Switch のエミュレーター側の機能と推定）。


## 7. 戦闘中の絵と、区画を読み書きする関数（2026-12-13、エミュと ROM で確認）

| もの | 番地 | 確かめ方 |
|---|---|---|
| gDisplayedStringBattle | 0x020228F8 | 戦闘の始めの文をエミュの RAM で探した。ROM から 57 回参照【エミュ】【ROM】 |
| BattleMainCB1 | 0x080153B9 | 戦闘中の gMain.callback1【エミュ】 |
| gMonSpritesGfxPtr | 0x02023F78 | 指す先が firstDecompressed・sprites[0..3]（0x2000 おき）の形【エミュ】 |
| gSprites | 0x020205B8 | ROM の参照 1165 回。敵のスプライトが (176,40) にいる【エミュ】【ROM】 |
| gBattlerSpriteIds | 0x02023CA0 | 英語版 −0xA4（gBattleMons と同じずれ）。中身が敵味方のスプライト番号【エミュ】 |
| gPlttBufferUnfaded / Faded | 0x02037128 / 0x02037528 | Faded が PRAM と同じ【エミュ】 |
| gMonFrontPicTable | 0x081EDF98 | ピカチュウを LZ77 で展開すると、戦闘中の sprites[1] と一致【ROM】【エミュ】 |
| gTrainerFrontPicTable | 0x081F2468 | 135 番（RED）が戦闘の始めの sprites[1] と一致【ROM】【エミュ】 |
| ReadFlash | 0x081C6071 | TryReadSpecialSaveSector（0x080DEDF4）から呼ばれる。(区画, 位置, 写し先, 長さ)【ROM】【エミュ】 |
| ProgramFlashSectorAndVerify | 0x081C626D | TryWriteSpecialSaveSector（0x080DEE4C）から呼ばれる。成功で 0【ROM】【エミュ】 |
| gSaveDataBuffer | 0x020399AC〜0x0203A9AB | TryRead の literal【ROM】。v2・fastboot の窓はこの中【エミュ】 |
| gDecompressionBuffer | 0x0201C000 | ROM の参照 26 回【ROM】 |

- 敵のトレーナーの絵も敵のポケモンの絵も、同じ sprites[1]（1 コマ 0x800）に展開され、スプライトの images は
  gMonSpritesGfxPtr+0x94（images[1]）を指す【エミュ】。だから「sprites[1] の中身の指紋」で何が出ているかが分かる。
- ポケモンのパレットは OBJ の battler 番号（敵は 1）と BG 8+battler、トレーナーの絵のパレットはタグで取った枠（エミュでは 6）。
- シングル戦では sprites[2]・[3] は使われない。区画 30・31 の中身（8192 バイト）は戦闘の始めに sprites[3] へ読む。

## 5. まだ分かっていないこと

- 日本語版で `FACILITY_CLASS_RED` のクラス名が何と出るか（「ポケモントレーナー」の見込み）【推定】。
- 敵側だけ初代の絵にする方法（RED-3）。`BattleLoadOpponentMonSpriteGfx` と `DecompressTrainerFrontPic` は
  位置（敵＝1）ごとにバッファを分けるので、種族ではなく位置で差し替えられる見込み【資料】。
- 曲（RED-5）・鳴き声（RED-6）。
