# FRLG 全マップデータベース・自律移動システム（frlg_navigation）

ポケモン ファイアレッド・リーフグリーン（FRLG）の全マップを、逆コンパイルプロジェクト pret/pokefirered のソースデータから構造化し、次の処理に使える形で提供する独立モジュール。

- SQLite / JSON / NumPy / CSV / PNG での出力
- 経路探索
- 画像認識
- コントローラ連携

メモリ読み取りやROM改変は行わない。実機のコントローラ・映像はリポジトリ共通の lib/autonsw（pabb2・capture）を使う。

## データの出典と注意

| 項目 | 値 |
|---|---|
| 出典 | https://github.com/pret/pokefirered |
| コミット | `ce6406d8c2eaf46d543c8a2606de0c3cb1951982`（2026-10-20） |
| 取得日時 | 2026-12-06T00:41:08+09:00 |
| ライセンス | リポジトリに LICENSE ファイルなし。ゲーム由来素材を含むため再配布不可として扱う |
| 対象 | 英語版 FireRed / LeafGreen（firered, firered_rev1, firered_switch ほか。sha1 は DB の source_metadata に記録） |
| 日本語版 | 対象外・未検証（`game_versions` に `UNVERIFIED` として記録） |

**`sources/`・`data/`・`logs/` はゲーム由来の素材を含むため、公開リポジトリに置かないこと**（`.gitignore` で除外済み）。
pokeemerald のデータは使っていない。値が分からないものは推測で埋めず、`UNKNOWN` とした。

## 使い方

```powershell
cd F:\AutoNSW\games\frlg
```
```powershell
git clone https://github.com/pret/pokefirered.git sources/pokefirered
```
```powershell
python scripts/build_database.py
```
```powershell
python scripts/render_maps.py
```
```powershell
python scripts/route.py MAP_PALLET_TOWN_PLAYERS_HOUSE_2F 4 6 MAP_PEWTER_CITY_POKEMON_CENTER_1F
```
```powershell
python scripts/viewer.py
```
```powershell
python -m unittest discover -s tests -v
```

- `build_database.py`：全マップを解析し、DB と JSON/NPZ/CSV を出力する（約19秒）。
- `render_maps.py`：画像とテンプレートを生成する（約40〜90秒）。
- `route.py`：経路探索。`--surf --cut --rock-smash --run --npc block_all|block_unflagged|ignore --ignore-trainers --costs '{"encounter":5}' --json 出力.json` を指定できる。同じマップ内だけを探索する場合は `--goal-xy X Y --in-map` を付ける。
- `viewer.py`：GUIビューア。
- `unittest`：自動テスト（40件）。

依存ライブラリ：Python 3.12、NumPy、OpenCV（cv2）、Pillow、SQLite（標準）、tkinter（標準）。外部API・有料サービスは使わない。

## ディレクトリ

```
src/common/paths.py           パス定義・UNKNOWN 定数
src/parsers/                  pokefirered の解析（maps, tilesets, behaviors, terrain, encounters, source_meta）
src/database/build.py         SQLite・各種エクスポート
src/rendering/render.py       マップ画像（11種類）、テンプレート、接続マップの結合画像
src/navigation/world.py       経路探索用データ（DB+NPZ から読込。ソース不要）
src/navigation/pathfind.py    移動規則・A*（マップ内）・階層探索（マップ間）・NPC閉塞の診断
src/viewer/app.py             tkinter ビューア
src/recognition, controller, simulation   未実装（次段階）
data/database/frlg_maps.sqlite             DB
data/processed/{npy,json,csv}/             マップ別 NPZ・JSON、表ごとの CSV
data/maps/<MAP_ID>/<種類>.png              マップ画像
data/maps/_stitched/                       接続マップの結合画像と配置JSON
data/templates/<MAP_ID>.png                認識用テンプレート（オーバーレイなし）
logs/                                      各処理のログ・テスト結果・経路のベンチマーク
```

## データの内容

- **maps**：ID、グループ／番号、英語名、地域名、マップ種別、屋内外、自転車・走行・あなぬけ・フラッシュの可否、そらをとぶの可否（マップ種別による判定のみ）、BGM、天候、階、戦闘背景、サイズ、タイルセット、出典ファイル。`name_ja` は `UNKNOWN`。
- **map_tiles**：全233,741マスについて、メタタイルID、衝突、高さ、動作属性（名前付き）、地形、遭遇種別、レイヤ種別、派生フラグ15種。
- 次の表も作成した：map_connections、warps（行き先座標まで解決済み）、npcs、trainers（視線距離・向き）、events（座標イベント・BGイベント）、event_flags、items、hidden_items、wild_encounters（FR/LG別）、tilesets、metatile_behaviors、behavior_functions、source_metadata、game_versions。
- 解析ルールは pokefirered のソースから写し、出典をコードのコメントに記した。代表的なもの：
  - map.bin のビット割当（`include/global.fieldmap.h`）
  - メタタイル属性（`src/fieldmap.c` の `sMetatileAttrMasks`）
  - 動作属性の判定関数（`src/metatile_behavior.c` を自動で集合化）

## NPC・フラグ・VAR の関係（イベントスクリプト解析）

`src/parsers/scripts.py` は、pokefirered のイベントスクリプト（465ファイル、5,369ラベル）を解析し、次の表を作る。

| 表 | 内容 |
|---|---|
| `npc_relations` | NPCごとの非表示フラグ、開始時に非表示か、スクリプト、戦うトレーナー（`TRAINER_*`）、起こり得る効果（立てる・下ろすフラグ、VAR代入、`removeobject`、アイテム、ポケモン、ワープ、メタタイル変更、special）、`removeobject` の対象（NPCとフラグまで解決） |
| `flag_relations` | フラグごとの立てる側、下ろす側、そのフラグで出る・消えるNPC、開始時に立っているか |
| `initial_flags` | ニューゲーム時に立つ49フラグ（`EventScript_ResetAllMapFlags`） |
| `event_relations` / `map_script_relations` | 座標・BGイベントとマップスクリプトの効果 |
| `scripts` / `script_commands` / `script_edges` | ラベル・命令・制御の流れ（goto/call/条件分岐/switch-case/map_script/トレーナー戦のイベントスクリプト） |

ソースで確認した規則：
- NPCは自分のフラグが立っていると出現しない（`TrySpawnObjectEvents`）。
- `removeobject` は対象の非表示フラグを立てる（`RemoveObjectEventByLocalIdAndMap`）。
- ニューゲームでは全フラグ・VARを0にしたうえで初期フラグを立てる（`src/new_game.c`）。
- `FLAG_TEMP_*` と `VAR_TEMP_*` はマップ遷移でクリアされる。

効果は「スクリプトから到達できる命令」を集めたもので、条件分岐は評価していない。起こり得る効果であって、必ず起こるとは限らない。

**ゲーム状態を使った経路探索**（`navigation/gamestate.py` の `GameState`）
- `GameState.new_game()` でニューゲーム直後の状態を作る。
- `Options(npc_policy="state", game_state=gs)` を指定すると、そのときに出ているNPCだけを障害物にし、倒したトレーナーの視線を外し、VARの値から座標イベントが起動するかを判定する。
- `VAR_TEMP_*` と、数値にできない代入があったVARは不明（UNKNOWN）として扱う。
- `gs.apply_effects(効果)` で、イベントを進めた後の状態を作れる。
- 経路がないときは、ふさいでいるNPCと座標イベントを返す。例：ニューゲームではマサラ北出口のオーキド博士のイベントで止まる。

```powershell
python scripts/npc_info.py --map MAP_MT_MOON_B2F
```
```powershell
python scripts/route.py MAP_PALLET_TOWN_PLAYERS_HOUSE_2F 4 6 MAP_ROUTE1 --new-game
```

## ストーリー再生（入力列のシミュレーションとNPC関係の反映）

ブログで公開されている Poke-Controller 用スクリプト（ジュナリ氏 `FRLG_Auto_Story.py` ver1.2.0）を参考にした。ストーリー中の「どこで誰に話しかけ、どのイベントが起き、どのフラグ・VARが変わるか」を、自作のシミュレータで再現する。

**ライセンス上の扱い**：元スクリプトは個人使用に限られ、頒布も派生プログラムの頒布も禁止されている（改変の有無を問わない）。そのため次のようにしている。
- 元スクリプトは実行していない。コードも複製していない。
- 抽出器 `scripts/import_junari_story.py` はローカルの原本を構文解析し、操作の種類・引数・行番号・ラベル文字列だけを `data/story_replay/actions.json` に書き出す。
- 抽出データと再生結果（`data/story_replay/`）は頒布しない。
- シミュレータ本体（`src/simulation/`）は pokefirered の仕様だけで動き、元スクリプトには依存しない。

**シミュレータ**（`src/simulation/fieldsim.py`）
- **1マス移動**：経路探索の `Planner.neighbors` を使う。ワープ、段差、マップ接続、扉から出たときの自動1歩も同じ規則で扱う。
- **座標イベント**：到着したマスで起動する。条件は、高さが一致する（またはイベント側が0）ことと、VAR が指定値であること（`GetCoordEventScriptAtPosition`）。
- **話しかけ**：次の順に相手を探す（BGイベントは向き条件付き）。
  1. 正面のオブジェクト
  2. カウンター越し（`MB_COUNTER`）のオブジェクト
  3. BGイベント・隠しアイテム
- **看板への歩き込み**：上下に歩いて次のマスに入ると起動する（`TrySetUpWalkIntoSignpostScript`）。
  - スクリプト付きの `MB_SIGNPOST`
  - ポケセン・ショップの看板（北向きのときだけ）
- **トレーナーの視線**：視線上に入ると、トレーナーが目の前まで来て戦闘になる。向きは `MOVEMENT_TYPE` 名に含まれる方向から決める。
- **マップ進入時のスクリプト**：
  - ワープでは `ON_TRANSITION` → `ON_LOAD` → `ON_WARP_INTO_MAP_TABLE` → `ON_FRAME_TABLE` の順に実行する。
  - 接続移動では `ON_TRANSITION` → `ON_FRAME_TABLE` の順に実行する。
  - 進入時に `FLAG_TEMP_*` と `VAR_TEMP_*` を0にし、`setobjectxyperm` の効果も消す（`LoadObjEventTemplatesFromHeader`）。
- **イベントスクリプトの実行**：主に次の命令を実行する。
  - 制御：goto / call / 条件分岐 / switch-case
  - 状態：setvar / addvar / copyvar、setflag / clearflag
  - オブジェクト：removeobject / addobject、setobjectxyperm、applymovement（プレイヤーとNPCの移動）
  - その他：warp、trainerbattle、setmetatile（衝突だけ）
- **定数**：`include/constants/*.h` から読む（`src/parsers/constants.py`）。
- **値が分からない分岐**：はい/いいえや手持ち確認の special などは推測しない。そこで実行を止めて「不確定」を返す。
- **はい/いいえを決めたい場合**：`Sim(yesno=[...])` または `Sim(yesno_default=1)` で明示する。使った仮定は結果に列挙される。

**再生**（`src/simulation/replay.py`）
- **長押しの移動**：ぶつかっても回数を消費する。
- **1マスずつ歩く操作**：cd=1 なら、先に向きだけ変える。
- **会話・メニュー中の入力**：方向キーとAボタンは、カーソル操作とメッセージ送りとみなす。
- **移動中に戦闘が起きた場合**：元スクリプトは同じ移動を繰り返す。そのとき位置がずれるかも調べる（`battle_move_unaligned`）。
- **ラベル照合**：元スクリプトのラベル（「〜と勝負」「〜を入手」「ポケモンセンターで回復」）と再生で起きた出来事を突き合わせ、一致率を出す。

**結果**（`logs/story_replay_summary.txt`）
- **一致した範囲**：story0〜story11（ニューゲーム〜クチバシティ・11ばんどうろ）。ラベル照合は 95/98 が一致した。
- **段階ごとの状態**：一致した段階では、終了時の `GameState` を `data/story_replay/states/<段階>.json` に保存する。`route.py --state` でそのまま使える。
  - 例：おつきみやま前（story5）の状態ではおつきみやまを通れない。化石を取った後（story6）の状態なら通れる。
- **一致しない範囲**：story12（サント・アンヌ号）以降は位置がずれる。
  - 原因：ワープの暗転中に残る長押し時間のうち、どれだけが移動に使われるかが分からない（UNKNOWN）。
  - `--warp-blackout 秒` で試せるが、一致する値は見つかっていない。
- **停止箇所**：story18 の「そらをとぶ」で再生を止める。行き先がメニューのカーソル位置で決まり、まだ対応していないため。

```powershell
python scripts/import_junari_story.py F:/AutoNSW/external/ref/junari_frlg/extracted/FRLG_Auto_Story.py
```
```powershell
python scripts/replay_story.py --stages story0-story11
```
```powershell
python scripts/route.py MAP_ROUTE4 12 6 MAP_CERULEAN_CITY --npc state --state data/story_replay/states/story6.json --run
```

## 画像（1マップにつき11種類）

| 種類 | 内容 |
|---|---|
| terrain | 地形（認識用テンプレートと同一） |
| passability | 通行可否 |
| collision | 衝突値 |
| elevation | 高さ |
| warps | ワープ |
| npcs | NPC |
| events | 座標・BG・隠しアイテム・アイテム |
| trainer_sight | トレーナーの視線 |
| attributes | 地形属性 |
| grid | グリッドと座標 |
| composite | 重ね合わせ |

このほか、接続マップの結合画像が7枚ある（カントー全域37マップ、ナナシマ各島）。

描画はソースの仕様どおり：主パレット0〜6、副パレット7〜12、0番色は透明、背景は黒。アニメーションタイルは初期フレームで描画する。

## 経路探索

### 状態とアルゴリズム
- 状態は (マップ, x, y, 高さ, 波乗り中か)。
- マップ内は A*（マンハッタン距離）で探索する。
- マップ間は階層探索：マップグラフで候補マップを絞り、タイル単位の Dijkstra で探す。見つからなければ候補を広げて再探索する。

### 再現している移動規則（ソースを確認済み）
- 衝突ビット、方向ブロック（今いるマスと進入先の両方を判定）、高さの不一致と高さの更新（高さ15は据え置き）。
- 段差ジャンプ（衝突判定より先に評価する）。
- 波乗りの開始と終了。
- ワープ4種：
  - 踏む型（扉・はしご・エスカレーター・洞窟入口・ワープパネル等）
  - 矢印型（方向を押す）
  - 階段型（左系は西、右系は東を押す）
  - 扉（北向きで正面の MB_WARP_DOOR）
- ワープ到着時の挙動：高さは0で初期化。水面なら波乗り状態。扉に着いたら南へ1歩自動で歩く。
- 地続きの接続（offset の扱いは `src/fieldmap.c` の Fill*Connection に従う）。

### コスト（`Costs`）
- 項目：歩行、走行倍率、波乗り、段差、ワープ、接続、波乗りの開始と終了、いあいぎり／いわくだき、野生遭遇、トレーナーの視線、徘徊NPC。
- いずれも重み（実測値ではない）で、変更できる。

### 能力（`Caps`）
- 走行、なみのり、いあいぎり、いわくだき。

### NPCの扱い（`Options.npc_policy`）
- `block_all`（既定）：すべてのNPCを初期位置の障害物とする。
- `block_unflagged`：非表示フラグを持つNPCを無視する。
- `ignore`：NPCをすべて無視する。
- 倒した・いなくなったNPCは `hidden_npcs` で個別に外せる。

### 診断
- 経路が見つからないときは、ふさいでいるNPCが最少の経路を探し直し、そのNPCを候補として返す（例：お月見山B2Fの化石）。
- 経路上の座標イベントには注意を付ける。`Options.vars` にVARの値を与えると、起動するマスを避ける。

### 出力
- 1マスごとの手順と、コントローラ向けにまとめた指示列（同じ方向の連続移動を1つにまとめ、ワープなどは独立した指示にする）。

## 既知の制限（未対応）

- **未対応の床**：氷、滑る床、回転床、水流、強制歩行、滝登り。通行不可として扱い、結果に「未対応床接触」として出す。
- **未対応の移動**：自転車の坂、怪力岩の押し出し、ダイビング、そらをとぶ、あなぬけ、テレポート。
- **NPC**：経路探索では、移動するNPCを初期位置で判定し、徘徊範囲はコストで近似している。マップ進入時のスクリプトによる位置変更（`setobjectxyperm` など）は、ストーリー再生（`simulation/fieldsim.py`）でだけ反映している。
- **ストーリー再生**：
  - 徘徊・巡回するトレーナー（WANDER / WALK_SEQUENCE）の位置は予測できない。
  - ワープ暗転中の入力の扱いが分からないため、サント・アンヌ号（story12）以降は一致しない。
- **フラグとVAR**：ゲーム状態は `GameState` で与える。story11 までは、再生で得た段階ごとの状態が使える。それ以降の状態は、呼び出し側が実際の進行（画面認識など）に合わせて追跡する。
- **removeobject**：347件中49件は対象を静的に決められず未解決。実行時の値（`VAR_TEMP_4`、話しかけ相手のいないイベント内の `VAR_LAST_TALKED`、プレイヤー）に依存するため。
- **トレーナーの視線**：向きが固定のものは正確。回転するものは4方向すべてを候補にしている。視線を遮る判定は衝突ビットによる近似。
- **向き**：向きは状態に含めていない（矢印ワープや扉では、押し始めに1回向きを変える入力が入ることがある）。
- **MAP_DYNAMIC**：行き先が直前のマップで決まるワープ19件は、行き先が分からないので使わない。
- **日本語**：マップ名の日本語は未収録（`UNKNOWN`）。日本語版・Switch版との一致は未検証。
- **アイテム**：10件は中身を特定できなかった（`UNKNOWN`）。
- **未実装**：画像認識による位置推定（OpenCV）、コントローラ連携（DRY_RUN）、閉ループ制御。

## 自動進行（`scripts/autoplay.py`）

画面を見ながら、ストーリーの手順（`data/story_replay/procedure.json`、`scripts/build_procedure.py` で作る）を実行する。

```powershell
python scripts/build_procedure.py                                   # 手順を作る（story0〜11）
python scripts/autoplay.py --stages story1-story11 --allow-gift      # 仮想ゲームで検証（実機に触れない）
python scripts/autoplay.py --real --allow-real --stages story2-story3 --start-op 5 --last-op 1   # 実機
```

- 実機は OBS 仮想カメラ（`AUTONSW_CAM`、既定3）と COM4 の PABotBase2 を使う。レポートは書かない。
- ポケモンをもらう手順（色違いの乱数調整の対象）、色違いや判定できない野生のポケモンでは止まる。
- 野生戦はHP3割未満で逃げ、戦闘のあとHP5割未満ならポケモンセンターで回復する。
- 記録は `logs/autoplay_*` に出す。

## 道具の回収と努力値回収
```
python scripts/collect_items.py --maps MAP_PALLET_TOWN_RIVALS_HOUSE --state story3:2 --start MAP_PALLET_TOWN_PROFESSOR_OAKS_LAB,6,4,UP
python scripts/ev_train.py --map MAP_ROUTE1 --start MAP_VIRIDIAN_CITY_POKEMON_CENTER_1F,7,4,UP --target Speed=252
python scripts/autoplay.py --stages story4 --collect
```
- 既定は仮想ゲーム（DRY_RUN）。実機は `--real --allow-real`（COM4 のみ）。`--where` に、いまいるマップを指定する。
- 道具は `src/navigation/items.py`（落ちている・隠し・もらえる道具）。取った記録は `data/story_replay/collected.json`。
- 努力値は `data/story_replay/ev_tally.json`。目的外の努力値をくれる相手からは逃げる。色違い・判定できない相手・戦闘中の判断が要る はい/いいえ では止まる。進化は B でキャンセルする。

## 画面の文字の読み取りと見張り（`src/recognition/ocr.py`, `textwatch.py`）
```
python scripts/ocr_watch.py                 # 自動進行を動かしていないときに、カメラの文字を見張る
python scripts/ocr_watch.py --tail 20       # 記録（logs/ocr_stream.jsonl）の最後の20件。Claude にはこれを渡す
python scripts/ocr_watch.py --image a.png   # 1枚の撮影画像を読む
```
- 字形は pokefirered の `graphics/fonts/japanese_{normal,male,female}.png`（色番号 1 が文字）。会話は話し手の性別で字形が違う
  （ジョーイさんは female と画素単位で一致）。戦闘の文は normal。文字の間隔は字形ごとに 10〜11 で、行ごとに当てはめる。
- 撮影画像は縮小せず、GBA の各画素の中心の色を取る（`sample_gba`）。縮小（INTER_AREA）でぼかすと読めない。
- 自動進行（autoplay / ev_train / goto）は、画面を見るたびに同じ見張りを動かし、確定した文を `logs/ocr_stream.jsonl`
  （DRY_RUN は `ocr_stream_dry.jsonl`）に書く。止まったときは最近の文を一緒に表示する。
- 文から分かったこと（`src/recognition/text_events.py`）を戦闘の判断に使う:
  野生の種類（「やせいの 〜が とびだしてきた」。画像では色違いだけを見る）、逃げた・捕まえた・倒した（結果の確認）、
  自分のポケモンが倒れた・全滅（止まる）、レベル・覚えた技（party.json を直す）、ニックネームの問い（いいえ）、
  技を忘れるかの問い（止まる）、進化（キャタピー・トランセルだけ進化させ、ほかは B でキャンセル）、場に出ている自分のポケモン。
- 日本語のポケモン名・技名は、手元の Pokemon Automation のリソース（`external/PA/.../Resources`）をその場で読む（コピーしない）。
- 文の言い回しは英語版のソースに無いので、キーワードで判定している。実機で確かめた文以外は、記録を見て直す。
