# アドレス

実体は `profiles/<版>/profile.json`。ここでは要点だけ示す。値を変えるときはプロファイルを直し、根拠（evidence）と確かさ（status）を必ず書く。

| 名前 | FR（Switch・日本語） | 確かさ | 根拠 |
|---|---|---|---|
| gPokemonStoragePtr | 0x03004240 | source | flag3 |
| gSaveBlock2Ptr | 0x0300423C | derived | 宣言順・簡易版エディタのリテラル |
| gRngValue | 0x03004230 | confirmed_device | ROM 0x08047C90 の Random() が参照。実機で LCG の進み方を確認（2026-12-11） |
| gSaveBlock1Ptr | 0x03004238 | derived | 宣言順 |
| gMain（callback1） | 0x030022E0 | derived | 簡易版エディタが入口を書く場所 |
| gMain.newAndRepeatedKeys | 0x03002310 | derived | 完成版エディタがキーを読む場所 |
| AddWindow | 0x08004F6D | derived | 完成版エディタ |
| FillWindowPixelBuffer | 0x08004391 | derived | 完成版エディタ |

### ROM から読み取った物（switch_jp_fr、逆アセンブルで確定）

| 名前 | 番地 | 中身 |
|---|---|---|
| gIntrTable の VBlank 枠 | 0x03002740 | 元の値 0x0800071D |
| CB1_Overworld | 0x08059605 | ふだんの callback1 |
| ReadKeys | 0x080005E1 | キーを読む。定数 0x0800061C が 0x04000130 |
| Alloc / Free | 0x08002B18 / 0x08002B2C | ゲーム内のヒープ（0x02000000〜0x0201C000）。ScriptGiveMon が 100 バイト借りて返すのを見て確定（2026-12-12）。0x08002B04 も同じ並びにあるが役目は未確認 |
| CalcCRC16WithTable | 0x08047FD8 | 表 0x08214820、初期値 0x1121、多項式 0x8408 |
| RamScript の検査値 | 0x0806CD58 | SB1+0x3620 から **1000 バイト** |
| GetRamScript | 0x0806CE34 | 目印・マップ・NPC 番号・検査値が合えば SB1+0x3624 を返す |
| ScriptReadWord | 0x0806C9B8 | スクリプトから 32 ビット読む |
| スクリプト命令表 | 0x081662A0 | 212 個。0x23 = callasm |
| 標準スクリプト表 | 0x08166D34 | 10 個。4 番が「文章＋ボタン待ち」 |
| gObjectEvents | 0x02036D68 | 1 個 0x24 バイト × 16。+8 NPC 番号・+9/+10 マップ・+0x10 いまの座標 |

### 配布まわり（2026-12-12、0x0806EF7C から追った）

| 名前 | 番地 | 中身 |
|---|---|---|
| ScrCmd_givemon | 0x0806EF7D | 命令 0x79。引数 15 バイト（種族 u16・レベル u8・道具 u16・予備 u32 u32 u8） |
| ScrCmd_giveegg | 0x0806F00D | 命令 0x7A |
| ScriptGiveMon | 0x080A4C10 | 作って渡して図鑑まで立てる。戻り値 0 手持ち / 1 ボックス / 2 入らない |
| GiveMonToPlayer | 0x0804399C | 手持ちの空きを探す。無ければボックス |
| CreateMon | 0x08040954 | (mon, 種族, レベル, 個体値 32=ランダム, ...) |
| SetMonData / GetMonData | 0x08043204 / 0x08042AE8 | 12 = 持ち物、11 = 種族 |
| SpeciesToNationalPokedexNum | 0x0804611C | 種族番号 → 全国図鑑番号 |
| GetSetPokedexFlag | 0x0808C274 | 2 = 見たを立てる、3 = 捕まえたを立てる |
| VarGet | 0x08071524 | 0x4000 未満はそのままの値 |
| ScriptReadHalfword | 0x0806C9A0 | スクリプトから 16 ビット読む |
| gSpecialVar_Result | 0x02037000 | givemon の結果が u16 で入る |
| gPlayerParty | 0x020241E0 | いま遊んでいる手持ち（1 匹 100 バイト × 6） |
| gPlayerPartyCount | 0x02023F85 | 手持ちの数（u8）。SaveBlock1+0x34 の控えはレポート時にしか更新されない |

### 図鑑（2026-12-12、`docs/dex.md`）

| 名前 | 番地 | 中身 |
|---|---|---|
| GetSetPokedexFlag | 0x0808C274 | 入口。中身は 0x081091E4。0=見た判定 1=捕まえた判定 2=見たを立てる 3=捕まえたを立てる |
| GetKantoPokedexCount | 0x0808C2DC | 種族 1〜151 を数える。引数 0=見た 1=捕まえた |
| GetNationalPokedexCount | 0x0808C28C | 同上、全国 |
| 捕まえた / 見た | SB2+0x28 / SB2+0x5C | 52 バイト |
| 見たの控え 1 / 2 | SB1+0x05F8 / SB1+0x3A18 | 52 バイト。4 か所そろっていないと「捕まえた」と認められない |

LG はまだ何も確かめていない。FR の値を使い回さない。

### 特性と種族の表（2026-12-12、`docs/ability.md`）

| 名前 | 番地 | 中身 |
|---|---|---|
| gBaseStats | 0x0820AA94 | 種族ごと 28 バイト。+0x13 成長曲線、+0x16/+0x17 特性 1/2 |
| gBattleMons | 0x02023B40 | 戦闘中の 4 体ぶん。1 体 88 バイト。+0x00 種族、+0x20 特性、+0x21/+0x22 型、+0x28 HP、+0x2A レベル |
| setwildbattle | 命令 0xB6 → 0x0806F324 | 引数は u16 種族・u8 レベル・u16 持ち物。中身は CreateScriptedWildMon 0x080A4D90 |
| dowildbattle | 命令 0xB7 → 0x0806F358 | 中身は 0x080827FC |

gBattleMons の裏取り: 0x080114B8 と 0x0801158C に、この番地へ 0x20 を足した所から
1 バイト読み、0x58（88）刻みで 4 回繰り返すコードがある（4 体ぶんの特性を控える処）。

常駐を丸ごと書き換えずに処理を挟む手: 常駐の中にある「元の VBlank 処理（0x0800071D）」という
4 バイトの定数を、空き IWRAM に置いた自前の処理（最後に 0x0800071D へ抜ける）に向ける。
コードの並びが動かないので、v2 が常駐の踏み台から呼ばれている最中でも入れ替えられる。
実機では定数が 0x030048D8、自前の処理を 0x030049C0 に置いた（docs/ability.md）。
