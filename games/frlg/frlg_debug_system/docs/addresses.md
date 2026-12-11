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

LG はまだ何も確かめていない。FR の値を使い回さない。
