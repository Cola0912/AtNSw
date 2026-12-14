# 第 3 世代の希少ポケモン 出典の一覧

[RARE_POKEMON_GEN3.md](RARE_POKEMON_GEN3.md) の根拠。PKHeX は `external/ref/PKHeX`（kwsch/PKHeX master 86d58ed、2026-12-12 に clone。コミットしない）。

## PKHeX のソース（主な根拠）

| ファイル | 分かったこと |
|---|---|
| `PKHeX.Core/Legality/Encounters/Data/Gen3/EncountersWC3.cs` | 配信の一覧（親・ID・作り方・色違いの決まり・技・言語）。WISHMKR は `BACD_R`・`Shiny.Random`、CHANNEL は `Channel`・`Shiny.Random`、きのみ修正は `BACD_RBCD`・`Shiny.Always`。PCNY Wish Eggs・PCJP Egg Present・ポケパークのタマゴは `Method_2`。配信の時期はコメントにある物だけ |
| `PKHeX.Core/Legality/Encounters/Templates/Gen3/Gifts/EncounterGift3.cs` | 配信の PID の作り方（色違いを直す式・必ず色違いにする式）。タマゴは孵した人の ID と比べて作り、孵すと親が孵した人になる（`SetForceHatchDetails`） |
| `.../Templates/Gen3/Gifts/EncounterGift3NY.cs`・`EncounterGift3JPN.cs` | ポケモンセンターの配信機（NY・日本）は `Shiny.Never` |
| `PKHeX.Core/Legality/RNG/ClassicEra/Gen3/Wishmkr.cs` | WISHMKR の seed |
| `.../ClassicEra/Gen3/ChannelJirachi.cs` | CHANNEL の作り方（SID も乱数） |
| `.../ClassicEra/Gen3/PCJPFifthAnniversary.cs` | ポケセン5周年タマゴの重み付きの表（TS は必ず色違い） |
| `.../ClassicEra/Gen3/MystryMew.cs` | MYSTRY ミュウの決まった seed |
| `PKHeX.Core/Legality/Encounters/Data/Gen3/Encounters3Colo.cs` | コロシアムのダーク 48 種・カードe＋ 3 匹・最初のパートナー・贈り物 |
| `.../Templates/Gen3/Colo/EncounterShadow3Colo.cs` | コロシアムのダークは `Shiny.Random`。カードe＋は日本版だけ（場所 128）、PID の相関なし、性格・性別固定 |
| `.../Data/Gen3/Encounters3ColoShadow.cs` | カードe＋のチームの決まり（トゲピー・メリープ・ハッサム） |
| `.../Templates/Gen3/Colo/EncounterStarter3Colo.cs` | エーフィ・ブラッキーは `Shiny.Never`・男 |
| `.../Templates/Gen3/Colo/EncounterGift3Colo.cs` | アゲトセレビィなどの贈り物は `Shiny.Never` |
| `.../Data/Gen3/Encounters3XD.cs` | XD のダーク 90 件・贈り物（イーブイ・御三家）・交換 |
| `.../Templates/Gen3/XD/EncounterShadow3XD.cs` | XD のダークは `Shiny.Never`（コメント「Different from Colosseum!」） |
| `.../Templates/Gen3/XD/EncounterStatic3XD.cs` | XD の贈り物は `Shiny.Random` |
| `.../Data/Gen3/Encounters3RSE.cs`・`Encounters3FRLG.cs` | 固定シンボル（さいはてのミュウ＝エメラルド、へそのいわ、たんじょうのしま、みなみのことう） |
| `.../Templates/Gen3/EncounterStatic3.cs` | 固定シンボルは Method 1・`Shiny.Random` |
| `PKHeX.Core/Legality/Verifiers/Ribbons/RibbonRules.cs`・`RibbonVerifierEvent3.cs` | リライブしたダークにはナショナルリボンが必須。アースリボンはコロシアム・XD のバトルやま |

## 手元の計算

- `frlg_debug_system/tools/installer/dist3.py`
  - `wishmkr_shiny_seeds()`: 16 ビットを全部調べて 9 通り。
  - `build_shiny_events()`: WISHMKR 9 匹と CHANNEL 1 匹を作る。
- `frlg_debug_system/tools/installer/dist3_check.py --shiny`: 作った物を作り方どおりにもう一度作って確かめる（10 匹とも問題なし）。
- `frlg_debug_system/tools/analysis/rare_gen3.py`: きのみ修正・ポケセン5周年・ポケパーク DS の色違いの数。

## ネットの情報（照らし合わせ用）

- WISHMKR の色違いは 9 通り: https://www.smogon.com/forums/threads/shiny-jirachi-legality-in-pastgens.3746034
- 色違い WISHMKR の一覧ファイル: https://projectpokemon.org/home/files/file/1696-event-wishmkr-shiny-jirachi/
- PID の例（C90E8744 しんちょう・7B053548 ようき）: https://www.reddit.com/r/pokemonrng/comments/1avo158/

## 依頼にあったが、まだ読んでいない資料

依頼の 11 章の資料のうち、次の 5 つはまだ読んでいない。配信期間・地域を埋めるときに読む。

- PokéFinder: https://github.com/Admiral-Fish/PokeFinder
- Project Pokémon の第 3 世代配信セーブ集: https://projectpokemon.org/home/files/file/3277-pokemon-generation-iii-event-compilation-savefiles/
- Bulbapedia の第 3 世代のゲーム連動配信と PCNY の一覧
- pokemonhistorian の PCNY 研究
- Smogon のコロシアム・XD の仕組みの解説
