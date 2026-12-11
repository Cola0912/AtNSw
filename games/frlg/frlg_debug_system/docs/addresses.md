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
| Alloc / Free / AllocZeroed | 0x08002B04 / 0x08002B18 / 0x08002B2C | ゲーム内のヒープ（0x02000000〜0x0201C000） |
| CalcCRC16WithTable | 0x08047FD8 | 表 0x08214820、初期値 0x1121、多項式 0x8408 |
| RamScript の検査値 | 0x0806CD58 | SB1+0x3620 から **1000 バイト** |
| GetRamScript | 0x0806CE34 | 目印・マップ・NPC 番号・検査値が合えば SB1+0x3624 を返す |
| ScriptReadWord | 0x0806C9B8 | スクリプトから 32 ビット読む |
| スクリプト命令表 | 0x081662A0 | 212 個。0x23 = callasm |
| 標準スクリプト表 | 0x08166D34 | 10 個。4 番が「文章＋ボタン待ち」 |
| gObjectEvents | 0x02036D68 | 1 個 0x24 バイト × 16。+8 NPC 番号・+9/+10 マップ・+0x10 いまの座標 |

LG はまだ何も確かめていない。FR の値を使い回さない。
