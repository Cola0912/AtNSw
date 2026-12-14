# FRLG 全自動攻略システム 仕様書（今の作り）

- 対象: `games/frlg`（ポケットモンスター ファイアレッド日本語版。Nintendo Switch 2 の「GBA - Nintendo Switch Online」で動かす）
- 基準: 2026-12-09、コミット `55489fd` の時点のコードを読んで書いた。2026-12-10 の変更（16 章）を反映した。コードに書かれていないことは書かず、確かめられなかったことは「未確認」とした。
- 古い文書との関係: `docs/仕様書.md`（2026-12-06 時点）・`docs/現状.md`・`README.md` には、その後に変わった内容（進化の扱い、セーブの扱い、自転車・そらをとぶ・均等なレベル上げ など）が反映されていない。食い違うときは、この文書とコードを正とする。
- ゲーム由来の素材（`sources/`・`data/`・`logs/` の中身）は載せない。ファイルの役割だけを書く。

---

## 1. 全体像

```
pret/pokefirered（逆アセンブルのソース）
   │ parsers/ → database/（SQLite・NumPy・JSON）→ navigation/world.py（世界モデル）
   │                                             └ rendering/（地形画像 = 位置推定の見本）
   ▼
OBS 仮想カメラ 3 番 ─▶ recognition/（位置推定・画面の種類・文字・戦闘画面・メニュー）
                          │
                          ▼
             controller/runner.py（閉ループの実行部）◀── scripts/autoplay.py（段階・手順・巡回の指揮）
               │  ├ navigation/（経路探索・台本で閉じるマス・そらをとぶ）
               │  ├ battle/（ダメージ計算・技選び・捕獲・技の入れ替え）
               │  ├ controller/safety.py（安全監視）
               │  └ telemetry/（デバッグ表示へ UDP）
               ▼
controller/pad.py ─▶ COM4（M5Stack の PABotBase2）─▶ Switch 2 に Pro コントローラーとして入力
```

- メモリの読み取り・ROM の改変はしない。ゲームの状態は「画面で読んだこと」と「自分で付けている記録」だけで持つ。
- 既定は **DRY_RUN（仮想ゲーム `controller/virtual.py`）**。実機は `--real --allow-real` を両方付けたときだけ動く。
- ローカルで処理を回し、自動では決められない場面では `Stop` 例外で止まる（止まった理由と最近の画面の文をログに出す）。

---

## 2. 実機の入出力

### 2.1 入力（コントローラー）— `src/controller/pad.py`
| クラス | 役割 |
|---|---|
| `DryRunPad` | 入力を記録し、仮想ゲーム（`VirtualGame.on_press`）へ渡す。`queue_holds` は 1 区間ずつ渡し、仮想ゲームが戦闘などに変われば残りを捨てる |
| `RealPad` | `lib/autonsw/pabb2.py`（PABotBase2）で M5Stack に送る。`allow_real=True` でないと作れない。ポートは `KNOWN_PORTS = {"COM4"}` 以外を拒否する |

- `press(button, ms, release_ms)`: 押して離して待つ（`wait=True`）。
- `queue_holds([(ボタン列, ms), ...])`: 離さずに続けて押す状態を予約する（`send_state`）。最後に 60ms のボタンなしを送る。待たない（`busy()` で終わりを見る）。
- `cancel()`: 予約を全部取り消し、30ms のボタンなしを送る。
- `status(query=True)`: デバッグ表示用に接続状態（Switch とつながっているか・操作できるか）・ファームの版・スリープ防止の設定を問い合わせる。
- `_ensure_keepalive()`: M5Stack の独自ファームの拡張（`lib/autonsw/m5stack_ext.py`）があれば、Switch の自動スリープ防止を `ALWAYS`（FRLG 用の小さな右スティック入力）にする。`RNG_LOCK` 中は触らない。公式ファームでは何もしない。
- `scripts/keepalive.py`: 自動進行を動かしていない間にスリープを防ぐ別の道具。COM4 を使うので自動進行と同時には動かさない。

### 2.2 画面（キャプチャ）
- `scripts/autoplay.py` の `RealSource` → `lib/autonsw/capture.py` の `Capture(index)`（別スレッドで最新の画像を持つ。OpenCV/DirectShow、1920x1080）。カメラ番号は `--cam`、既定は環境変数 `AUTONSW_CAM` か 3（OBS 仮想カメラ）。
- `frame(max_age=0.15)` で取る。撮影スレッドが読み込んでからの経過を `last_age_ms` に残す（デバッグ表示の「映像との時間差」）。
- GBA 画面の切り出し: `recognition/localize.py` の `gba_rect`（1920 幅で (180, 0, 1560, 1040)、6.5 倍）→ `to_gba` で 240x160 に縮小。文字・メニューは縮小せず `ocr.sample_gba`（GBA の各画素の中心の色）で読む。
- 映像が取れない（OBS の終了・仮想カメラの停止）と、`Runner.observe` が安全監視の停止（予約入力の取り消し → `Stop`）にする。

---

## 3. ディレクトリ

| 場所 | 役割 |
|---|---|
| `src/parsers/` | pokefirered のマップ・タイルセット・挙動・台本・出現・種族・定数を読む |
| `src/database/` | 解析結果を `data/database/frlg_maps.sqlite` などに出す（`scripts/build_database.py`） |
| `src/rendering/` | 地形画像・見本を描く（`scripts/render_maps.py`、境界ブロックは `scripts/render_borders.py`） |
| `src/navigation/` | 世界モデル `world.py`、経路探索 `pathfind.py`、台本で閉じる・開くマス `closures.py`、進行の状態 `gamestate.py`、そらをとぶ `fly.py`、道具 `items.py` |
| `src/recognition/` | 位置推定・画面の種類・文字・文の出来事・戦闘画面・HP の数字・メニュー・向き・性格・名前 |
| `src/controller/` | 実行部 `runner.py`、入力 `pad.py`、安全監視 `safety.py`、仮想ゲーム `virtual.py`、育成の設定 `run_settings.py` |
| `src/battle/` | データ `data.py`、ダメージ計算 `calc.py`、技選び `brain.py`、捕獲率 `catch.py`、トレーナー `trainers.py`、技の忘れ方 `learn.py`・`moveplan.py`、秘伝技 `hm_plan.py`、回復の道具 `items.py`、技の記録 `move_log.py` |
| `src/rng/` | 乱数調整の計算 `frlg.py` |
| `src/simulation/` | フィールドの模擬 `fieldsim.py`、ストーリー再生 `replay.py`、手順づくり `procedure.py` |
| `src/state/` | 図鑑の記録 `dex.py`、進み具合 `progress.py`、状態の統合管理 `game_state.py`（第1版。runner には未接続） |
| `src/telemetry/` | デバッグ表示への送信 `client.py`、停止時の保存とデータセット `dump.py`、手持ち欄の絵 `game_ui.py` |
| `scripts/` | 実行の入口（下の各章） |
| `debug_ui/` | OBS ブラウザーソース・スマホ用の表示（HTML/CSS/JS） |
| `tests/test_all.py` | 単体・結合の試験（`def test` は 140 個） |
| `early_tools/` | 初期の道具（今の進行では使っていない） |

パスの基準は `src/common/paths.py`（`ROOT`=games/frlg、`DATA`、`LOGS`、`PFR`=sources/pokefirered、`LIB_AUTONSW`、`EXTERNAL` など）。

---

## 4. 画面認識

### 4.1 画面の種類 — `src/recognition/screen.py`
- `ScreenClassifier.classify(gba)` が次のどれかを返す: `black` / `yesno` / `battle_menu` / `battle` / `dialog` / `field_or_other`。
- 方法: 実機の撮影から切り出した枠の見本（`data/templates/ui/`、公開しない）と、枠の辺だけをマスク付きの相関で比べる。辺ごとに数 px のずれを許し、低い方の点を使う。
- しきい値（`THRESH`）: yesno 0.75（かつ dialog ≥ 0.7）、battle_menu 0.75、battle_box 0.75、dialog 0.8、戦闘中の はい/いいえ `yesno_b` 0.8（かつ battle_box ≥ 0.75）。
- `cursor(gba)`: はい/いいえ の矢印が「はい」「いいえ」のどちらか（暗い画素の多い方。差が小さければ None）。
- `text_waiting(gba)`: 明るい文の枠に送りの赤い ▼ が出ている（看板など普段と違う枠も会話として扱う）。
- `sign_box(gba)`: 看板の灰色の枠（最後のページは ▼ が出ないので枠で見る。色の付いた帯は除く）。
- `field_or_other` は「フィールドかどうかは位置推定で決める」という意味。

### 4.2 位置推定 — `src/recognition/localize.py` と `Runner.observe`
- 見本: 描画した地形画像（`data/templates/MAP_*.png`、1 マス 16px、人・主人公なし）。画面がマップの外にはみ出す所は、ゲームと同じく境界ブロック（`data/templates/border/`）で埋める。
- `Localizer.locate(gba, prior, top, accept)`: `prior`（直前のマップと隣のマップ、行き先のマップとその隣）を先に等倍で照合し、`accept` 以上ならそれを返す。無ければ全マップを 1/4 縮小で粗く探し、上位を等倍で確かめる。照合は `TM_CCOEFF_NORMED`。
- 霧のマップ（ポケモンタワー 1〜7F）は高域を取った画像で照合し、点に `FOG_BOOST` を足す。
- 主人公のマスは画面の x=112..128, y=72..88。止まっているときは画面がマスに揃う（ずれ `STILL_OFFSET` = 3px 以内）。
- `Runner.observe(prior, expect, strict)` の決め方:
  1. `black`/`field_or_other` で、フラッシュ前の暗い洞窟（中央だけ明るく四隅が真っ暗）なら予想位置にいるとみなす（`_dark_guess`）。
  2. `field_or_other` 以外の種類はそのまま返す。▼ や看板の枠が見えれば `dialog`。
  3. 位置推定。マップの外（縁に貼った隣のマップ）に当たった結果は捨てる。
  4. 見た目が同じマップ（ポケモンセンター・ショップ・ゲートの建物など `SAME_LOOK`）は、いまの位置・先に調べるマップからつながりで近い方を採る（`_disambiguate_same_look`）。予想したドアの行き先と同点なら予想を採る。
  5. 予想位置（`expect`）・直前の位置の一致が最良より `NEAR_MARGIN`=0.03 以内なら予想を採る（同じ模様が続く場所の対策）。
  6. 最良が `FIELD_ACCEPT`=0.72 未満で、直前の位置・行き先から遠いときは、近く（3 マス以内）の候補が `LOW_ACCEPT`=0.55 以上で大きく負けていなければそちらを採る。
  7. `LOW_ACCEPT`（霧のマップは `FOG_LOW_ACCEPT`=0.38）〜0.72 の位置は、`_low_accept_ok`（直前の位置か行き先と同じマップで 3 マス以内、つながったマップの候補より 0.15 以上・つながっていないマップより 0.08 以上高い。同じ座標でよく合う別の階があれば採らない）を満たすときだけフィールドとみなす。
  8. フィールドとみなしたら、マップが変わったときに `logs/last_pos.json` を書く。外に出たらフラッシュは消えたとみなす。
  9. どれでもなければ `unknown`。
- `strict=True`（旋回中の定期確認）では予想位置に寄せない。
- `--where MAP` / `--where MAP,x,y` で始めのマップ・座標を与えられる。

### 4.3 文字の読み取り — `src/recognition/ocr.py`
- 字形は pokefirered の `graphics/fonts/japanese_{normal,female,male}.png`（会話は話し手の性別で字形が違う）。文の中の数字は欧文の幅の狭い字形（`latin_normal`、送り 6px）。ゲームの画像はその場で読み、保存しない。
- 手順: GBA の各画素の中心の色を取る → 枠の中を「地から最も遠い色」で 2 値化 → 最初の数マスで字形・間隔（10〜12）・開始位置を当てはめる → 1 字ずつ全字形と照合（±1px のずれを許す）。
- `read_text(frame, kind)` / `read_gba(g, kind)`。`kind` は `dialog` / `battle` など（`BOXES`）。
- `textfix.py`: 名前の辞書（`names.py`）で 1 字違いがちょうど 1 つだけのときに直すなど、文脈で補正する。補正前の文も残す。
- `names.py`: 日本語のポケモン名・技名 → `SPECIES_*` / `MOVE_*`。手元の Pokémon Automation のリソース（MIT、`external/PA/...`）をその場で読む（表は写さない）。

### 4.4 文の見張り — `src/recognition/textwatch.py`（`TextWatcher`）
- 状態: `EMPTY` → `TYPING` → `STABLE`（同じ文が 0.2 秒以上・2 回以上の撮影で続いた）→ `READY` → `COMMITTED` → `CLOSED`。
- 表示し終わった根拠: `arrow`（赤い ▼）、`choice`（はい/いいえ・戦闘コマンドが出た）、`stable`（STABLE で文が「!」「?」「。」「……」で終わる）、`next`（別の文に替わった・枠が閉じた。途中までなら `partial`）。
- 確定した文は 1 文 1 回だけ出来事にする（`pop_events`）。表示途中の文からは、倒れた・状態異常・全滅だけを警戒（`pop_alerts`）として出す（記録は更新しない）。
- 識別子: `event_id = <session_id>:<message_id>:<番号>`。`battle_id`・`encounter_id` は runner が戦闘の始まりに付ける。
- 起動し直した直後（120 秒以内）に前回最後に確定した文と同じ文を確定したら、二重の出来事にしない（`logs/text_state.json`）。
- 実機では `Runner.start_text_thread(15.0)` で別スレッドが毎秒 15 回読む（主の処理がボタンを押して待つ間に文が途中で切れないように）。
- 書くもの: `logs/ocr_stream.jsonl`（確定した文）、`logs/event_ledger.jsonl`（出来事と処理済みの印）、`logs/ocr_samples/`・`logs/ocr_seq/`・`logs/ocr_low/`（読みにくかった画面など）。DRY_RUN は `*_dry` の別ファイル。

### 4.5 文から出来事を取り出す — `src/recognition/text_events.py`
英語版のソースに日本語の文が無いので、決まった言い回しのキーワードで判定する（`parse(text)`）。runner（`_text_events`）での使い方:

| 出来事 | 使い方 |
|---|---|
| `wild_appear` | 野生の種類（文） |
| `fled` / `opp_fled` / `caught` / `opp_fainted` | 戦闘の結果 |
| `trainer_won` | 相手のトレーナーが 1 人に決まっていれば「勝った記録」（`defeated_extra.json`）に足す |
| `fainted`（自分） | 野生戦・トレーナー戦では HP を 0 とし、次のポケモンを出す（`_send_out`）。それ以外（固定シンボルの戦闘など）は止まる |
| `blackout` | 止まる（全滅） |
| `level_up` / `learned` | 手持ちの記録（レベル・技）を直す。レベル進化するなら進化の処理へ |
| `want_learn` / `forget_q` / `giveup_q` | 技を覚える・忘れるの問い（7.7） |
| `nickname_q` | 次の はい/いいえ に いいえ |
| `evolving` | 進化しかけている種類（7.8） |
| `what_do` | 場に出ている自分のポケモン |
| `trainer_send` | 相手のトレーナーが出したポケモン |
| `stage` | 能力の段階（-6〜+6）。自分の側は場のポケモンと名前が合うときだけ |
| `cond` / 治った文 | 状態異常・混乱・メロメロ（`MAJOR_CONDS` は戦闘のあとも残る） |

### 4.6 戦闘画面 — `src/recognition/battle.py`・`hpdigits.py`
- 相手の種類: 1) HP 枠の名前（`opp_name`。一致度 0.6 以上・2 番目と 0.12 以上の差）、2) 「やせいの 〜が とびだしてきた」の文、3) どちらも無いときだけ出現表の種類の絵との照合。
- 色違い: 決めた種類の正面画像（pokefirered の `front.png`）を通常色・色違いの色で描き、どちらに近いか（`MonRecognizer.identify`）。曖昧なら `None`。
- `hp_fraction` / `opp_hp_fraction`: HP バーの色の長さ。`wild_gender`: 名前の枠の ♂（青）♀（赤）。`caught_mark`: 図鑑に「捕まえた」と登録済みの印。
- `battle_hp`: 自分の HP の数字（日本語版だけ出る「38/ 40」）。バーと 0.2 以上食い違えば使わない。ただし最大 HP が前に読んだ値と 3 以内なら数字を信じる。
- `opp_level`: 相手の「Lv」の数字。確からしさ 0.9 以上、かつ野生なら出現表の範囲内のときだけ使う。範囲から大きく外れる（確からしさ 0.95 以上・範囲 ±2 の外）なら、トレーナー戦として扱い直す。

### 4.7 メニュー — `src/recognition/menus.py` ほか
- `start_menu`（START メニューの項目とカーソル）、`party_screen`（手持ち画面: 種類・レベル・HP・性別・選んでいる枠）、`party_submenu`（手持ちの小メニュー）、`read_party_message`。
- `facing.py`: 主人公の向きを絵で読む（デバッグ表示だけ。進行には使わない）。
- `nature.py`: 「〜な せいかく。」から性格と補正。

---

## 5. 進行の仕組み

### 5.1 `scripts/autoplay.py` の引数

| 引数 | 意味 |
|---|---|
| `--stages A-B` | 実行する段階の範囲（既定 `story1-story3`） |
| `--start-op N` / `--last-op N` | 最初の段階をこの手順から始める / 最後の段階をこの手順で終える |
| `--real --allow-real` | 実機で動かす（両方必要） |
| `--cam N` / `--port COM4` | カメラ番号 / ポート |
| `--where MAP[,x,y]` | 始めのマップ（座標も与えられる） |
| `--allow-gift` | もらう・固定シンボルの手順も実行する（DRY_RUN の検証用） |
| `--defer-rng` | もらう・固定シンボルの手順で止まらず、`rng_pending.json` に書いて先へ進む |
| `--collect` | 手順の合間に、いるマップの道具を集める。段階の後に、通っただけのマップの道具も集める（`item_sweep`） |
| `--collect-maps M1,M2` | 始めに道具を取りに行くマップ |
| `--all-trainers` | 段階の後に、通ったマップのまだ戦っていないトレーナーと戦う（`trainer_sweep`） |
| `--hm-slaves` / `--slave-battles N` | 秘伝技要員がいなければ捕まえる（`hm_slaves`）/ 1 マップの野生戦の上限（既定 120） |
| `--dex-sweep` / `--sweep-battles N` | 段階の後に、通ったマップの草むらで図鑑に無い種類を捕まえる / 上限（既定 40） |
| `--balance` / `--balance-gap N` / `--balance-battles N` | 均等なレベル上げ / 許すレベルの差（既定 5）/ 1 匹の野生戦の上限（既定 60） |
| `--heal-first` / `--no-heal-first` | 始めに回復する / しない（既定: 実機で HP の記録が無ければ回復する） |
| `--no-catch` | 道中の野生を捕まえない |
| `--ball-reserve N` | 投げずに残すボール（既定 5、色違い用） |
| `--ace-prep` | 任意コード実行の準備（10 章）だけを行い、段階は進めない |
| `--no-telemetry` | デバッグ表示へ送らない |
| `--wild-rate R` | 仮想ゲームの遭遇率（検証用） |

`main()` の流れ: 手順を読む（`load_procedures`）→ 世界モデル・位置推定・画面判定を作る → 実機なら `RealSource`・`RealPad`、DRY_RUN なら `VirtualGame`・`DryRunPad` → テレメトリー → 実機なら `last_run.json` を書き、進み具合の記録と文の見張りのスレッドを始める → `setup_catching`（捕獲の方針と各フックを Runner に入れる）→ `--where` の位置 → 実機なら始めに手持ち画面を読んで `party.json` を合わせる（`party_tool.reconcile`）→ 必要なら回復 → `--collect-maps` → `--ace-prep` なら準備だけ → 段階ごとに `run_stage`、その後に `item_sweep`・`trainer_sweep`・`hm_slaves`・`dex_sweep`・`balance`（指定したものだけ、この順）→ 終わりに `logs/autoplay_<mode>_<時刻>_summary.json` を書く。`Stop` で止まったら理由と最近の文 8 件をログに出す。

### 5.2 手順のファイル（段階 stage・手順 op）
- `data/story_replay/procedure.json`: 他者の攻略スクリプトから抽出した操作の年表を自作のシミュレータで再生し、`scripts/build_procedure.py`（`simulation/procedure.py` の `build`）で作る。story0〜story11（クチバまで）。元スクリプトは実行も複製もしない（ライセンスのため。抽出データも頒布しない）。
- `data/story_replay/procedure_own.json`: 自分で書いた道のり（`data/routes/*.json`。いまは `12_ssanne` 〜 `25_blaine`）を `scripts/route_build.py` が仮想ゲームで通して作る。立つマス・向き・状態は仮想ゲームで決める。
- `load_procedures()` は procedure.json に procedure_own.json を続ける（状態の番号 `state_before`・`state_start`・`state_end` を後ろの分だけずらす）。
- 1 つの段階: `stage`（名前）、`start`、`state_start`、`state_end`（ある場合）、`ops`。`snapshots` は GameState（フラグ・VAR・倒したトレーナー）の一覧。
- 1 つの手順の主なキー: `op`、`map`・`x`・`y`（立つマス）、`face`、`script`、`answers`（はい/いいえの答えの列）、`battle`・`trainers`、`state_before`、`expect_after`、`note`、ほかに `gift_mon`・`static_encounter`・`catch_static`・`wild_fight`・`warp_map`・`through`・`menu`・`move`・`item`・`dest`・`from_index`・`to_index`・`n`・`maps`・`flags_set`。

手順の種類（`Runner._run_op_body`）:

| op | 動き |
|---|---|
| `talk` | 立つマスへ行き、向いて A。会話・はい/いいえは `answers` の順。シルフのカードキーの扉は、押す前と後の正面の画面の差（`DOOR_OPEN_DIFF`=12）で開いたかを確かめ、3 回まで試す。開けた扉のフラグは `flags_extra.json` に足す。ジョーイさんなら回復したとみなす |
| `step_on` | 座標イベントのマスを踏む。途中で別のイベントが起きたら続けて向かう（30 回まで）。起きなければ「済んでいる」とみなす |
| `trainer` | 見つかる位置まで歩く（途中で見つかっても同じ戦闘） |
| `enter` / `goto` | その位置へ歩く。`through` があれば、そのマスの座標イベントを通ってよい |
| `vermilion_trash` | クチバジムのゴミ箱のしかけを、調べた文で解く（12 回まで） |
| `teach_hm` | ひでんマシンを覚えさせる（`teach_hook`。わざマシンは止まる） |
| `mart` | 店員の前で買う（`mart_hook`） |
| `field_move` | 手持ちの画面からフィールドの技を使う（いまはフラッシュだけ。ほかの技は止まる） |
| `elevator` | 操作盤を調べ、階を選ぶ。`MAP_DYNAMIC` のワープの行き先を `dynamic_warp` に入れる |
| `dex_gate` | 図鑑の捕まえた数が `n` に届くまで、`maps` の草むらで捕まえる（`dex_hook`） |

`Runner.run_op` の前処理:
- 1 回しか使えない手順（台本名に `Tutor`、答えの文に `CanOnlyBeLearnedOnce` など。`once_only`）は実行せず `once_pending.json` に書いて飛ばす。
- もらう・固定シンボル（`gift_mon`・`static_encounter`）は、`catch_static` が付いたもの以外は止まる（`--defer-rng` なら `rng_pending.json` に書いて飛ばす）。`catch_static`（カビゴン）はボールが 1 個以下なら止まる。
- `menu` の手順は `allow_menu` が無ければ飛ばす。
- ジムリーダー・ライバル・ボス・チャンピオンとの戦闘の手順なら `level_hook`（5.9）。
- HP がトレーナー戦なら `trainer_hp`=0.8、それ以外は `heal_hp`=0.5 に届かない、または `needs_heal()` なら先に回復する。回復できる所へ行けなくても、戦わない手順か、HP が 3 割以上あれば進む。

### 5.3 段階の実行 — `Runner.run_stage`
各手順の前に: 停止予約を確かめる（最初の手順以外）→ その手順の `state_before` の GameState を作り、`flags_extra.json` のフラグと、拾って消えたボールのフラグ（`collected.json` の `FLAG_HIDE_*`）を足す → 進み具合（`autoplay_progress.json`）を書く → `run_op` → 自転車の登録などの `after_op_hook` → `--collect` なら、次の手順がこのマップを離れるときに残りの道具を集める。

### 5.4 閉ループの基本 — `wait_field`
フィールドに戻り、立ち止まった位置が 2 回続けて同じになるまで（`settle_s` があればその秒数続くまで）、会話・戦闘を `handle_ui` で 1 回ずつ進める。
- 戦闘の始まり: 直前が会話なら（または手順が戦う手順なら）トレーナー戦、フィールドから直接なら野生戦。野生の出ないマップの戦闘はトレーナー戦扱い。
- 戦闘が終わってフィールドに戻ったとき: 結果（文で確かめた結果を優先）を記録し、`on_wild_result`・`on_battle_end` を呼び、混乱などを消し、向きを「分からない」に戻し、HP の記録（`party_hp.json`）を書く。
- ワープの床に乗った直後は、マップが変わるまで待つ（0.15 秒ずつ最大 16 回）。
- 自転車に乗れないマップに入ったら降りたとみなす。
- 判定できない画面: 戦闘中は 120 回で止まる（4・8・30 回目に、倒れたあと手持ち画面が開いていないかを見る）。戦闘外は 25 回で止まる（6・14 回目に START メニューが残っていれば B で閉じる）。
- 戦闘外で `timeout_presses × 4` 回の観測でもフィールドに戻らなければ止まる。

### 5.5 移動 — `goto` と `_walk_chain`
`goto(goal, gs, ctx, allow_coord, stop_on_ui)` は `max_steps`（既定 600）回まで、毎回経路を探し直して進む。
1. 外のマップに出た最初の 1 回だけ、そらをとぶを考える（5.6）。
2. 暗い洞窟ならフラッシュを使う（`_auto_flash`）。
3. `plan()` で経路を探す（6 章）。無ければ止まる（「経路なし」）。
4. 先頭の 1 歩が いあいぎり/いわくだき なら向いて A → はい（`field_obstacle`。消した木・岩はマップを出るまで経路から外す）、なみのりの始めなら向いて A → はい（`surf_start`）。
5. 自転車に乗れる所なら乗る（5.6）。自転車で通れない床の手前では SELECT で降りる。
6. 向きが合っていて、続けて歩けるなら `_walk_chain`。予定の所へ 2 回続けて着けなかったら、その goto の間は使わない。
7. それ以外は 1 区間（同じ向きの普通の歩き、最大 `max_hold`=8 マス）を長押しで歩く。押す長さは `hold_ms`（n マス目の途中で離す。向きが分からないときは「合っている」「違う」の両方で n マス目に入る真ん中）。1 マスは向きが合っていれば 80ms、違えば 160ms、自転車なら 50ms。
8. 押したあと `wait_field` で位置を確かめる。実機では押した長さと進んだマス数を `logs/move_calib.jsonl` に残す。
9. 予定と違う所に着いたら、その場から探し直す。3 回違ったら、その goto の間は 1 マスずつ 50ms で押す。歩きのつもりで予定の倍より大きく進んだら、自転車に乗っているとみなす。同じ「予定 → 着いた所」が 3 回続いたら止まる（自転車なら降りて歩く）。
10. 動けず会話も起きない: 2 回目で 400ms 長く押して試し、3 回目でそのマスをふさがっているとみなして（`blocked`、30 個まで）探し直す。
11. 戦闘・会話のあとに `needs_heal()` なら回復しに行く（`heal_on_the_way`。回復できる所が無くても HP 3 割以上なら進む）。
12. 予定と違う所に着いたとき・フィールドで戦闘外なら、停止予約を確かめる。

`_walk_chain`: 普通の歩き・マップの接続だけが続く区間（最大 `MAX_CHAIN`=40 マス、自転車で通れない床の手前まで）を、方向ごと・速さごとの区間に分け、`pad.queue_holds` で離さずに続けて予約する。
- 1 マスの時間: 歩き 16 フレーム、走り 8 フレーム（B を押しながら）、自転車 6 フレーム（59.7275fps）。方向の切り替えは、その区間の最後の 1 マスの真ん中。
- 歩いている間は画面の種類だけを見張り、フィールド以外になったら残りを取り消す。
- 着いた所が予定と違えば、その場から探し直す。自転車の速さで押したのに半分も進まないことが 2 回続けば、乗っていないとみなす。
- 戻り値: `ok` / `stuck` / `single`（2 マス未満）/ `ui_stop` / `heal`。

### 5.6 走り・自転車・なみのり・そらをとぶ
- 走り: `FLAG_SYS_B_DASH`（ランニングシューズ）があり、マップが走るのを許し、床が走れない種類でないマス（`run_tile`）。`run_ok=False` で使わない。
- 自転車: SELECT（`MINUS`）に登録してあれば使う（`bike_ok`。登録は `after_op_hook` がハナダの自転車屋の手順のあとに `TeachTool.register_key("じてんしゃ")` で行い、`bike.json` に記録）。乗れるマップで、この先 `BIKE_MOUNT_MIN`=6 マス以上自転車で進めるとき乗る（`maybe_mount`）。乗れないと言われたマップは `no_bike_maps` に入れ、何も登録されていなければ `bike_ok=False`。DRY_RUN では乗らない。
- なみのり: ピンクバッジ（`FLAG_BADGE05_GET`）と、手持ちのだれかが覚えていること。いあいぎり・いわくだきも同様（ブルー・`FLAG_BADGE06_GET`）。
- そらをとぶ（`maybe_fly`・`navigation/fly.py`）: オレンジバッジ（`FLAG_BADGE03_GET`）・だれかが覚えている・外のマップ・なみのりしていない・`fly_ok`。歩きの経路の重み（コスト）が `FLY_COST`=45 より大きく、行ったことのある回復地点（`FLAG_WORLD_MAP_*`）のどれかから歩く分と 45 の合計が歩きより小さければ、いちばん速い所へとぶ。地図のカーソルは `cursor_start`（今の位置から）→ `cursor_moves`（横を先に 1 マスずつ）で動かし、`fly_hook`（`PartyTool.fly`）で手持ち画面から使う。1 回の goto でとぶのは 1 回まで。使えなかったら `fly_ok=False` にして歩く。カントーだけ（ナナシマは未対応）。

### 5.7 回復 — `needs_heal` と `heal`
- 回復が要る: 最後に読んだ HP が 0.5 未満、手持ちのだれかの HP の記録が 0.5 未満、自分の状態異常を文で読んだ、主力の攻撃技の残り PP が 2 以下（`main_pp`）、先頭の攻撃技の残り PP の合計が 2 以下（`lead_pp`）。
- 主力の技 = 回復してから実際に最も多く選んだ攻撃技（まだなら 威力×タイプ一致 が最大）。最大 PP が 10 以下の技（メガトンキックなど）は、半分以上の強さの別の攻撃技に PP が残っていればそちらを主力とみなす。
- `heal(gs)`: マップのつながりで 3〜8 先までのポケモンセンター（看護師の 2 マス下）で、経路の重みがいちばん小さい所へ行き、上を向いて A。「はい」と答えた記録で回復を確かめ、HP・PP を満タン、状態異常なしにする（`_healed`）。3 回やり直して駄目なら止まる。
- センターまでの重みが `item_walk_min`=40 以上で、回復の理由が道具で直せるもの（HP・だれのか分かっている状態異常。PP・倒れたポケモンは除く）だけなら、先に `item_hook`（バッグの道具）を試す。
- 回復したあと、同じ町のショップで回復の道具・ボールを買い足す（`shop_hook`。1 回の起動で 1 町 1 回）。
- 均等なレベル上げの途中で、理由が先頭の育てるポケモンの HP・PP だけなら回復しない（`balance_skip_heal`）。
- HP の記録は `logs/party_hp.json` に残し、手持ちの顔ぶれが同じなら次の起動で読み直す。

### 5.8 道具集め・トレーナー巡り・図鑑埋め・秘伝技要員
- 道具集め（`Runner.collect_items`）: `navigation/items.py` の `pickups`（落ちている道具・隠し道具・人からもらう道具 `GIFTS`）のうち取っていないものを、いちばん近い順に取る。`approaches` の位置から向いて A。会話が起きたら `collected.json` に記録する（ボールはフラグも立てる）。行けない道具は後回し。
- 手順で拾った道具（`_EventScript_Item` の台本）も拾い済みに記録する（`_mark_op_item`）。
- トレーナー巡り（`trainer_sweep`、`--all-trainers`）: 段階で通ったマップの、まだ戦っていないトレーナー（ジムリーダー・ライバル・ボス・チャンピオン・四天王は除く）に、近い順に正面から話しかけて戦う。メールバグに使うダブルバトルの相手（`MAIL_DOUBLES`）は `data/research/mail_glitch.json` に `{"done": true}` が書かれるまで戦わない。行けない人・途中で経路が無くなった人は次に通ったときに試す。勝ったら `defeated_extra.json` に書く（実機のみ）。
- 図鑑埋め（`dex_sweep`、`--dex-sweep`）: 通ったマップの草むらの種類のうち図鑑に無いものを、ボールが予備＋2 より多いあいだ捕まえる。上限・草むらへ行けない、は見送って先へ進む。
- 秘伝技要員（`hm_slaves`、`--hm-slaves`）: `HM_SLAVES`（ニドラン♂の系統: いあいぎり・かいりき・いわくだき・ニドキングでなみのり / オニスズメの系統: そらをとぶ）が手持ちにいなければ、通ったマップの草むらで捕まえる。ボールが足りなければ近くのショップで買う（`restock`）。DRY_RUN では捕まえたとみなす。

### 5.9 レベル上げ — `level_hook`・`ready_check`・`train_member`・`balance`
- `level_hook`（ジムリーダー・ライバル・ボスの手順の前）: 相手の最高レベル＋3（リーダー・チャンピオン・ボス）または＋2（ライバル）に、手持ちの最高レベルが届かなければ、`GRIND_MAPS`（相手ごとの近くの草むら）で野生と戦って上げる（最大 400 戦）。そのあと回復。DRY_RUN では飛ばす。
- `ready_check`: 撃ち合いの見込み（`battle.brain.matchup`）で、相手のどのポケモンにも手持ち（図鑑のためだけのポケモン `role: "dex"` を除く）のだれかが 0.9 以上で勝てるかを見る。足りなければ、いちばん少ないレベル上げ（＋1〜8、余裕にさらに＋1）で足りるポケモンを先頭にして育てる（`train_member`）。＋8 でも足りなければ止まる。
- `train_member(k, goal, gmap, gs)`: k 番目を手持ち画面で先頭に並べ替え（`PartyTool.swap`）、いちばん強いポケモンを「主に戦うポケモン」にして gmap で育てる（最大 300 戦）。終わったら `role: "main"` のポケモンを先頭に戻して回復する。
- 均等なレベル上げ（`balance`、`--balance`）: 手持ち（`role: "dex"` を除く）の最高レベル − `balance_gap` に届かないポケモンを、低い順に 1 匹ずつ先頭にして育てる。`role: "main"`（リザードン系統）は最優先で、ほかの育てるポケモンの最高レベルまで上げる。場所は段階で通ったマップ（無ければとなりのマップ）の草むらのうち、野生の最高レベルが「いちばん強いポケモン − 3」以下で最も高い所。野生の相手より先頭が 2 以上高ければ自分で戦い、そうでなければ主に戦うポケモンへ入れ替えて経験値を分ける。上限まで戦ったら次の段階で続ける。終わったらメイン（無ければいちばん強いポケモン）を先頭に戻して回復する。

### 5.10 野生戦を待つ — `grind`
- `grass_pair` でいちばん近い草むらへ行き、その 1 マスで **その場で向きを変え続けて** 野生を待つ（`spin_grind`。FRLG はマスの中心にいる瞬間ごとに出現を判定するため。`_spin_until_ui`）。
- 向きは上→右→下→左の順。押下 40ms・間隔 160ms。毎回画面の種類を確かめる。始めて 5 回目と 40 回ごとに厳密に位置を確かめ、0.02 以上よく合う別の位置なら直す。
- 戦闘のあとの向きは「直前に押した 3 回のどれか」の集合として持ち、次はそのどれとも違う向きから回す。
- `done()` が真になるまで。野生戦が `max_battles` に届いたら止まる（呼ぶ側が「野生戦の上限」を見て先へ進むことがある）。戦闘ごとに停止予約と回復の要否を確かめる。

### 5.11 停止予約
- `scripts/request_stop.py "理由"`（または デバッグ表示の停止ボタン → `run_control.request_stop`）が `logs/stop_request.json` を置く。DRY_RUN は `stop_request_dry.json`。
- runner は「フィールドで戦闘外」のときだけ確かめる（`check_stop_request`: 手順の区切り・grind の各戦闘の前・goto で予定と違う所に着いたとき）。予約があれば消して `StopRequested` で止まる。
- autoplay の巡回（図鑑埋め・秘伝技要員・均等なレベル上げなど）は `StopRequested` を見送らずにそのまま止まる。
- 再開: `run_control.resume` が `logs/last_run.json` の指定と `logs/autoplay_progress.json` の段階・手順で始め直す（動いている自動操作があれば始めない）。

---

## 6. 経路探索 — `src/navigation/`

### 6.1 `pathfind.py`
- 状態は `(map_id, x, y, 高さ, なみのり中か)`。マップ内は A*、マップ間は `find_route`（マップグラフで候補マップを絞り、タイル単位の Dijkstra。見つからなければ候補を広げ、最後は全マップ）。
- 移動の規則は pokefirered に合わせる: 衝突ビット、方向ブロック、高さの不一致と更新、段差、なみのりの開始・終了、ワープ（踏む型・矢印・階段・扉）、ワープ到着時の自動 1 歩、地続きの接続、回転床（ロケット団アジト。止まる床かぶつかる所まで滑る）。
- 経路の 1 歩の種類（`action`）: `walk`・`run`・`connection`（普通の移動）、`ledge`、`surf_start`・`surf_stop`、`warp_step`・`warp_door`・`warp_arrow`・`warp_stair`、`spin`、`cut`・`smash`。
- 重み（`Costs`。実測ではない）: 歩き 1、走り ×0.5、なみのり 0.5、段差 1.5、ワープ 6、なみのりの開始 6・終了 1、いあいぎり/いわくだき 8、野生の出るマス 2（runner は `encounter_cost`=20 で作る）、未対戦トレーナーの視線 30、歩き回る人 2。
- `Options`: `npc_policy="state"`（GameState のフラグで人の出現を決める）、`allow_coord`（踏んでよい座標イベント）、`blocked_tiles`、`open_tiles`、`hidden_npcs`、`dynamic_warp`。
- 経路が無いときは、人・座標イベントを通れるとみなして探し直し、ふさいでいる人・イベントの候補を返す（`blocking_npc_candidates`・`blocking_coord_events`）。
- 未対応: 氷・滑る床・水流・強制歩行・滝登り・かいりきの岩・ダイビング・あなぬけ・テレポート（通れないとして扱う）。

### 6.2 `Runner.plan` が経路探索に足すもの
- `TRAINER_BARRIERS`: 倒すまで柵が閉じるマス（ロケット団アジト B1F・B4F）。
- `FLAG_OPENS`: フラグで通れるようになるマス（クチバジムの扉）。
- `closures.tiles_for`（`closures.py`）: マップを読み込むたびの台本（`MAP_SCRIPT_ON_LOAD`）の `setmetatile` を、フラグ・倒したトレーナーの条件ごとに読み、いまの状態で閉じる・開くマスを決める（シルフのカードキーの扉など）。VAR の比較は読まない。
- `FLAG_COORD_PASS`（フラグで起きなくなる座標イベント。グレンジムの扉）、`HARMLESS_COORD`（踏んでも何も起きない床。クチバ港）、`TEXT_ONLY_COORD`（フラグがあれば会話だけで通れる床。ふねのチケット）。目的地そのものなら足さない。
- `blocked`（実際に進めなかったマス。同じマップにいる間だけ）、`temp_hidden`（消した木・岩）。
- 能力: 走り（シューズ）、なみのり・いあいぎり・いわくだき（バッジと技）。

### 6.3 `gamestate.py`
- `GameState`: `flags`・`vars`・`defeated_trainers`・`vars_complete`・`unknown_vars`。人は自分のフラグが立っていれば出ない。`FLAG_TEMP_*` は常に出る扱い、`VAR_TEMP_*` は明示されない限り不明。
- 手順の状態（`snapshots`）に、実機で増えたもの（`flags_extra.json`・拾ったボールのフラグ・`defeated_extra.json`）を足して使う。

---

## 7. 戦闘

### 7.1 戦闘画面ごとの処理 — `Runner.handle_ui`
- 戦闘中の会話・文・はい/いいえは、文を読み終えてから送る（`_read_stable`、最大 1.5 秒）。戦闘外の会話は表示し終わるまで待ってから B（`_text_ready`）。
- 文送りのボタン（`_battle_key`）: 進化を許すなら A、キャンセルする種類（`cancel_evolution`。既定は空）や、だれが進化するか分からないときは B。
- 技を忘れるかの問いの文のあとは、はい/いいえ に答えるまで文送りを押さない（`_hold_for_question`。判定できないまま続けば止まる）。

### 7.2 戦闘コマンドの画面（`battle_menu`）で毎ターンすること
1. 前のターンの技の結果を記録する（`_move_turn_end`）。眠り・こおりで技が出なかったら PP を戻す。
2. 自分の HP を読む（バーと数字）。場のポケモンの HP の記録を直す。
3. トレーナー戦: 相手の名前枠で種類を確かめる（`_check_trainer_mon`）。
4. 野生戦の最初: `check_wild`（種類・色違い・性別・図鑑の印・レベル）。**色違いなら止まる。種類か色違いかが分からなくても止まる。**
5. 野生戦の方針を 1 回だけ決める（`wild_policy`。7.3）。サファリゾーンでは必ず逃げる。ポケモンタワー 6F のガラガラ（幽霊）は倒す。固定シンボル（`static_catch`）は必ず捕まえる。捕まえる対象でも HP が `catch_hp`=0.6 未満なら逃げる。
6. 方針が「戦う」で、場のポケモンが主に戦うポケモンでなければ入れ替える（入れ替えられなければ逃げる）。方針が「育てる」なら先頭の育てるポケモンで戦う（`max_train_turns`=8 で逃げる）。
7. 捕まえる途中で HP が減ったら、主力（HP 半分以上）に入れ替えてボールだけ投げる。無理なら逃げる。安全監視が居続けを認めなければ逃げる。ボールが予備まで減ったら逃げる。
8. 捕まえる: 弱らせられれば弱らせ（`_weaken`）、そうでなければボールを投げる（`throw_ball`）。
9. 野生戦で混乱・命中が 2 段以上下がったら逃げる（`_hindered`）。
10. HP が `run_hp`=0.3 未満、または方針が「逃げる」なら逃げる。固定シンボルの戦闘で逃げる場面になったら止まる。まきつく・ありじごくなどで逃げられないときは、捕まえたい相手ならボール（倒されないなら）か倒さない技、そうでなければ技で戦う。
11. 野生戦では安全監視の `approve_attack`（色違いでないと確かめた相手だけ攻撃してよい）。
12. トレーナー戦では形勢を見て入れ替える（`_tactical_switch`、7.5）。
13. 技を選んで出す（7.4）。PP を 1 減らし、技の記録（`move_log.jsonl`）を始める。

### 7.3 野生の方針（`autoplay.setup_catching.policy`）
優先の順:
1. `force_fight`（この手順の野生は倒す）→ 戦う。
2. 任意コード実行の準備で捕まえに来た種類（`runner.ace_want`）→ 捕まえる（ボール 2 個以上）。ほかは逃げる。
3. 秘伝技要員の候補 → 捕まえる（ボールが予備より多いとき）。
4. 図鑑に未登録（戦闘中の図鑑の印が無い、または印が読めず `dex.json` に無い）→ 捕まえる（ボールが予備より多いとき）。
5. 均等なレベル上げ中 → 先頭が相手より 2 以上高ければ「育てる」、そうでなければ「戦う」（入れ替えて経験値を分ける）。先頭の HP が少なければ「戦う」。
6. レベル上げ中（`leveling`）→ 戦う。それ以外 → 逃げる。

捕まえたら（実機）: `ev_tally.json` の `caught`・`caught_log`、`dex.json` に登録、`party.json` に足す（レベルは戦闘画面で読めた値、無ければ出現表の見込み。役割 `role` は 固定シンボル `static` / 秘伝技要員 `hm` / それ以外 `dex`）。手持ちが 6 匹なら `box.json` に足す。

### 7.4 技の選び方 — `battle/brain.py`・`calc.py`
- ダメージは第 3 世代の式（`((2L/5+2)×威力×A/D)/50`、やけどで物理半減、+2、急所 2 倍、タイプ一致 1.5、相性、乱数 85〜100% の 16 通り）。固定ダメージの技、能力の段階（`gStatStageRatios`、急所のときの扱いも）、命中の段階、急所の率（1/16、上がりやすい技は 1/8）を入れる。
- 相手の情報（`_opp_info`）: 野生は種類・画面のレベル（無ければ出現表の中央）・その レベルで覚える最後の 4 つの技・個体値 15。トレーナーは「〜を くりだした」と名前枠の種類で、そのマップのトレーナーの手持ちデータ（`trainers.guess_mon`。この戦闘で見た種類と画面のレベルで絞る）から、レベル・技・個体値（`iv×31/255`）を使う。人が 1 人に決まったときだけ `trainer_id` にする。
- `pick_move`: 同じ技を出し続けたときの倒すまでの期待ターン数が最小の技。差が `TURN_TIE`=0.1 以内なら PP の残りが多い技。PP 0 の技は選ばない。
- `matchup`: 相手に倒されるまでに出せる回数のうちに倒す確率が高い技が別にあれば、そちらに選び直す（命中の低い技で外して先に倒されないため）。
- 野生戦で危なくない（相手が倒すのに 4 ターン以上）ときは、命中 0.9 未満・PP 8 未満の技を温存し、期待ターン数の増えが 1 以内の確かな技を使う（`_spare_move`）。
- 相手が分からないときは、PP の残っている威力の高い技（ノーマル以外を優先）を出す（`_blind_move_index`）。
- 技の画面のカーソルは 2x2（`move_cursor_presses`）。

### 7.5 入れ替え・道具・倒れたとき
- 入れ替え（`_press_switch`・`_switch_to`）: 戦闘コマンド → ポケモン → カーソルを合わせ → いれかえる。実機では「手持ち画面が開いた・カーソルが目的の位置・小メニューが いれかえる」を画面で確かめてから A。違えば B で戻ってやめる。入れ替え先の HP が分からない・0.5 未満なら入れ替えない。
- 形勢による入れ替え（トレーナー戦、`_tactical_switch`）: 場のポケモンの勝つ確率が 0.7 未満（相手の HP が 15% より多いとき）、または混乱・命中低下なら、勝つ確率が max(0.6, いま＋0.25) 以上の控えに入れ替える。1 戦 3 回まで。同じ相手に引っ込めたポケモンは戻さない。
- 戦闘中の道具（`_battle_item`）: 入れ替え先が無いとき、回復の道具・ねむり/まひを治す道具で勝つ確率が 0.25 以上上がるなら使う（1 戦 2 回まで、`battle_item_hook` → `BagTool`）。
- 倒れたとき（`_send_out`）: 主に戦うポケモン（HP が分かっていて半分以上）を、いなければ HP が分かっていて半分以上のうちレベルがいちばん高いポケモンを、手持ち画面で確かめて出す。並びが分からない・出せるポケモンがいなければ止まる。野生戦では「つぎの ポケモンを つかいますか?」に はい。

### 7.6 捕獲
- 状態異常（`_status_before_catch`・`brain.status_move`）: ねむり・まひ の技があれば先に使う（ねむり優先、1 戦 3 回まで）。どく・やけど の技は使わない（倒しうるため）。
- 弱らせる（`_weaken`・`brain.weaken_move`）: 急所に当たっても倒さない技のうち、いちばん削れる技（1 戦 3 回まで）。安全な技が無ければ、安全な技を持つ控えに 1 回だけ入れ替える（`_switch_for_weaken`）。テレポートを覚えている相手（ケーシィ）は弱らせずにすぐ投げる。
- 投げる（`throw_ball`）: バッグ → 右 2 回（ボールのポケット）→ ボールを選ぶ → つかう。最大 8 回（固定シンボルは 40 回）。モンスターボールの残り（記録）が 0（固定シンボルは 1）以下なら止まる。投げるたびに記録の数を減らす（`on_throw` → `ev_tally.json` の `balls`）。
- 実機では、ポケットの先頭という決まりだけで投げない（2026-12-10、`_confirm_ball`・`recognition/bag.py` の `ball_choice`）: 選んでいる行の名前が投げてよいボール（`ALLOWED_BALLS` = モンスターボール）か、個数が読めるかを画面で確かめる。マスターボールなど別の行ならモンスターボールの行へ動かしてから読み直す。画面の個数が記録と違えば読み直し、3 回同じなら画面の数に合わせる（合わせたあとも残りの決まりで止まる）。つかう の前に小メニューのカーソルが「つかう」と読めるかも確かめる。どれかが確かめられなければ B でバッグを閉じて止まる。
- 捕獲率の表示（`battle/catch.py`）: pokefirered の `Cmd_handleballthrow` と同じ式。相手の最大 HP は個体値 15・努力値 0 の見積もり。表示だけで判断には使わない。

### 7.7 技を覚える・忘れる
- 「わすれさせますか?」「あきらめますか?」の問いで、覚えようとしている技とポケモンを文から決める（読めなければ問いの文・手持ちから。決まらなければ止まる）。
- 覚えないと決めた技（`data/run_settings.json` の `decline_moves`）は断る。
- それ以外は `battle/moveplan.py` の `choose_forget_plan`: この先の強い相手（`BOSSES` のうち倒していない最初の 4 人）のポケモンへの「1 ターンに削れる割合」の重み付き平均で、技の組み合わせの点数を比べ、0.02 より上がるときだけ入れ替える。ひでん技は忘れない。カモネギの はたきおとす・バリヤードの リサイクル は必ず覚え・忘れない（`MUST_LEARN`・`MUST_KEEP`）。この先の相手が分からなければ `battle/learn.py` の技の値うちで決める。
- 忘れる技は、はい のあと技の画面で下へ k 回 → A。
- `scripts/move_plan.py` で、手持ちの技の組み合わせの見積もりを表にできる。

### 7.8 進化
- 進化は既定で許す（`cancel_evolution` は空。`evolve_ok` は既定 False だが、`_battle_key` はキャンセルする種類でなければ A を押す）。文（「〜の ようすが」）やレベル進化の表から進化を知り、手持ちの記録を直す（`_party_evolve`）。

### 7.9 技の記録
- `battle/move_log.py`（`MoveLog`）: 技ごとに 見積もり・当たったか・急所・相手の HP の減り・倒したか を `logs/move_log.jsonl` に書く（実機のみ）。`scripts/move_stats.py` で表にする（`ocr_stream.jsonl` からも当たり外れを数える）。

---

## 8. 手持ち・パソコン・バッグ・ショップ・技の道具（実機専用。画面を読んで確かめながら押す）

どれも、期待と違う画面になったら押さずに止まる（各スクリプトの `Stop`）。レポートには進まない。

| スクリプト | 主な関数 | 内容 |
|---|---|---|
| `scripts/party_tool.py` | `PartyTool.open_party` / `read` / `swap(a,b)` / `field_move(slot,name)` / `fly(slot,moves)` / `nature(slot)` / `close_party`、`reconcile`・`save_screen` | START でカーソルが「ポケモン」と読めたときだけ A。手持ち画面を読み、`party.json` を画面に合わせる（技・PP・努力値は近いものから引き継ぐ）。読んだ画面は `party_screen.json` に残す。コマンド: `read` / `swap i j` / `lead 種類` |
| `scripts/pc_tool.py` | `PCTool.deposit([(slot, 種類)])`、`record_deposited` | ポケモンセンターのパソコンであずける。先頭はあずけない。小メニューの矢印が 1 行目（あずける）のときだけ A。**にがすは決して選ばない**。あずけたら列が 1 つ減ったことを確かめる。`name_check=False` で名前の照らし合わせを省ける（任意コード実行の準備では手持ち画面で先に確かめてから並びの番号であずける）。`party.json` から外して `box.json` に足す |
| `scripts/bag_tool.py` | `BagTool.open_from_field` / `open_in_battle` / `read_all` / `use_on(item, slot, in_battle)` / `close_to_field` / `back_to_battle` | バッグの「どうぐ」を読む・道具を手持ちに使う。結果の文と HP を読む。`bag.json` を直す |
| `scripts/mart_tool.py` | `MartTool.buy(index, price, qtys)` | 店員の方を向いた状態から買う。個数の窓で最大にし、文から最大の個数と合計を読み、欲しい数以下なら はい。読めなければ いいえ で止まる |
| `scripts/teach_tool.py` | `TeachTool.open_tm_case` / `teach(move, slot, forget_idx)` / `register_key(name)` / `list_tms` / `close_case` | わざマシンケースからひでんマシンを覚えさせる、たいせつなもの（自転車）を SELECT に登録する |

回復の道具の決まり（`battle/items.py`）: 回復量・値段・店の品の並びは pokefirered から。バッグの記録（`bag.json`）に無い道具は持っていないものとして扱う。フィールドでの使用（`item_hook`）は、手持ち画面で HP を読み、記録で足りるときだけ、HP をトレーナー戦の目安（0.8）まで戻す分と状態異常を直す分を使う。買い足し（`shop_hook`・`shopping_list`）は記録の数が少ない分を、ボールが 10 個未満なら先にボールを買う。

ひでんマシンを覚えさせる相手（`battle/hm_plan.py` の `teach_target`）: 秘伝技要員を優先（覚えられるかは `tmhm_learnsets.h`）。忘れる技は、この先の強い相手への効き目がいちばん下がらない技。**わざマシン（`ITEM_TM*`）は使わずに止まる**（1 回しか使えないため）。

---

## 9. 乱数調整

### 9.1 計算 — `src/rng/frlg.py`
- 乱数: `s' = s × 0x41C64E6D + 0x6073`（32 ビット）。もらう・固定シンボルは Method 1（消費 n のあと 2 回で PID、2 回で個体値）。色違いは `(TID ^ SID ^ PID上位 ^ PID下位) < 8`。
- 初期シード: タイトルで A を押すまでの ms で決まる。表は Pokémon Automation の `FR_Jpn.json`（`external/PA/...`。写さずにその場で読む。列は `Mono / Help / A`）。
- 待ち時間（`timings`）: タイトル = 遅れ ＋ 補正(フレーム)×1 フレーム − 845ms、つづきから = (フレーム ＋ 補正)×1 フレーム、ゲームの中 = (消費 ＋ 補正 ＋ 160)×1 フレーム ÷ 2（Switch 版はゲームの中で 1 フレームに 2 消費）。
- 既定の補正 `CALIB = {"seed": 15.0, "csf": 0.5, "ingame": -1.2}`。
- `search`（性格・最低の個体値・色違いで候補を探す）、`identify`（読んだ性格・実数値・性別から当たったシード・消費を割り出す）、`neighbors`、`stats`。

### 9.2 実機の自動化 — `scripts/rng_gift.py`
- 対象（`TARGETS`）: もらう（ラプラス・コイキング・イーブイ・サワムラー・エビワラー・化石 3 種）と固定シンボル（16 ばんどうろのカビゴン・ミュウツー・伝説の鳥 3 種・ホウオウ・ルギア・デオキシス・ミュウ）。種類ごとに狙う性格と最低の個体値を持つ。
- 流れ: ホームでゲームを終了 → 起動 → 起動の黒い画面でホームへ（`reset_to_home`）→ ホームで A → タイトルで決まった ms 待って A → つづきからで決まったフレーム待って A → B → ゲームの中で決まった時間待って対象ごとの押し方（`blind_sequence`）。この間は M5Stack にコマンドの列でまとめて送り、拡張があれば `RNG_LOCK` で囲む。
- 判定: もらうポケモンは手持ちの最後の「つよさをみる」で性格・色違いの星・実数値・性別を読む（`check_summary`）。固定シンボルは戦闘の画面で絵の色を照らす（`check_battle`）。
- 当たり: もらうポケモンはレポートを書いて終える。固定シンボルは戦闘のまま止まる（捕まえるのは人。マスターボールは使わない）。絵で見分けられなければリセットせずに止まる。
- 外れ（もらうポケモン）: 実数値から当たったシード・消費を割り出し、その回にちょうど当たる補正を記録して、タイトルは平均・ゲームの中は中央値で補正を直す。タイトル・つづきからの補正は本体の値として `_global` にも書く。
- 前提: autoplay を止めてある。`com4_users()` で COM4 を使うこのリポジトリのスクリプト・SerialPrograms が動いていれば始めない。手持ちが 6 匹なら（もらうポケモン）始めない。`--save-first` で先にレポートを書く。
- 引数: `--target`・`--list`・`--plan`（候補と待ち時間を出すだけ。実機に触らない）・`--probe`（ホーム → 終了 → 起動 → ホームまで試す）・`--save-first`・`--resets N`・`--pick N`・`--slot N`・`--cam`・`--port`。
- 記録: `data/story_replay/rng_state.json`（`_global` の補正と、対象ごとの `pick`・`calib`・`tries`・`implied`・`misses`・`done`・`result`・`shiny_in_battle`）、`logs/rng_gift.log`、`logs/rng/`（画面）。立つ位置（`stand`）が確かめられていない対象は注意を出す。ミュウの手順は未定（任意コード実行の方法が決まってから）。

### 9.3 自動進行との関係
- 自動進行は、もらう・固定シンボルの手順で止まるか、`--defer-rng` で `rng_pending.json` に書いて先へ進む。乱数調整は自動進行を止めてから `rng_gift.py` で別に行う。

---

## 10. 任意コード実行の準備 — `scripts/ace_prep.py`（`autoplay.py --ace-prep`）

メールバグ（任意コード実行の前提。手順の調べ書きは `data/research/ace_plan.md`、公開しない）に要る手持ちをそろえる。済んだものは `party.json` から決めるので、途中で止まっても続きから始まる。

1. カモネギ（はたきおとす）: 16〜18 ばんどうろでオニスズメを捕まえ、クチバの家で交換する（`FARFETCHD_TRADE`）。Lv21 で はたきおとす を覚えるので、届かなければ 16 ばんどうろで育てる。
2. バリヤード（リサイクル）: 24・25 ばんどうろでケーシィを捕まえ（1 ターン目にボール）、2 ばんどうろの家で交換する（`MIME_TRADE`）。
3. バリヤードを Lv33（リサイクル）まで育てる。
- 捕まえる前に手持ちが 6 匹なら 1 匹あずける（`free_slot`: 先頭・メイン・ひでん技持ち・メールバグに使う種類は残し、図鑑のためだけのもの → レベルの低いもの）。手持ち画面で k 番目が目的の種類だと確かめてから、パソコンで並びの番号であずける。
- 交換（`_trade_real`）: 話しかけて手持ち画面が開くまで A、出すポケモンが k 番目だと画面で確かめて選ぶ。交換のあとの文は A で送り、会話の枠が無い画面が 0.5 秒おきに 4 回続いたら終わり。予定にない はい/いいえ が出たら止まる。交換したフラグを `flags_extra.json` に足す。
- 交換で来たポケモンは `role: "ace"`、技は覚える技の表からの見込み（未確認）として記録する。
- **まだ作っていないもの**: レトロメールを買う・メールバグを起こす（ダブルバトル）・任意コード実行そのもの・道具を増やすこと。

---

## 11. デバッグ表示

### 11.1 構成
```
runner ──UDP 127.0.0.1:47811（JSON、ノンブロッキング）──▶ scripts/debug_server.py ──WebSocket /ws──▶ debug_ui（OBS ブラウザーソース・PC・スマホ）
```
- 送る側は `src/telemetry/client.py`（`Telemetry`。送れなくても動きは変わらない。`--no-telemetry` で止める）。`tm.set`（状態）・`tm.input`（入力）・`tm.battle`（戦闘の判断）・`tm.log`・GBA 画像（最大 5Hz）。
- `debug_server.py`（aiohttp）: 既定は 127.0.0.1:47812。`--lan` で LAN からも見られ、合言葉（`data/debug_ui_token.txt`）付きの機器だけ停止・再開ができる（Cookie 30 日・HttpOnly・SameSite=Strict、5 回間違えると 5 分受け付けない）。ほかのサイトのページからの操作は拒否（`Origin` と `X-FRLG` を確かめる）。
- 自動進行から GBA 画面が 2 秒来ない間は、OBS WebSocket の `GetSourceScreenshot`（読むだけ）で映像キャプチャを取り、GBA 画面を切り出して配る（`obs_feed`、既定 5 回/秒、見ている人がいるときだけ、`--obs-hz 0` で止める）。カメラ・COM4 は開かない。常駐は `scripts/view_server.ps1 start|stop|status`（落ちたら起動し直す）。
- 受信が途絶えたら STALE（2 秒）/ DISCONNECTED（10 秒）。最後の状態を `logs/debug_last.json` に残す。
- 記録ファイル（`party.json`・`ev_tally.json`・`ocr_stream.jsonl` など）を 1 秒ごとに読んで表示する。
- 主な口: `/api/control`（状態）、`/api/control/{stop|cancel|resume}`（停止予約・取り消し・再開。ボタン入力の口は無い）、`/map/{mid}.png`・`/mapmeta/{mid}`（ミニマップ・人・道具・回復地点）、`/gba.jpg`、`/api/stops`、`/ui/party.png`・`/ui/icon/{species}.png`（ゲームの画像から描き、保存しない）。
- 表示: 位置推定の候補、画面分類の一致度、戦闘 AI（技ごとの見積もり・選んだ理由・入れ替えの判断・居続けの判断・捕獲確率）、手持ち（HP・技・PP）、文の見張り、入力、M5Stack と OBS の接続、入力遅延、処理時間 など（詳しくは `debug_ui/app.js`）。

### 11.2 進み具合 — `src/state/progress.py`（`compute()`）
記録ファイルから組み立てる（実機の画面で確かめたものではない）: 段階（`autoplay_progress.json` と procedure_own.json）、バッジ・もらったわざマシン（いまの段階の手順の状態のフラグ）、図鑑（`dex.json`。見つけた数は出さない）、道具（`collected.json` と地図の道具の総数）、わざマシン、乱数調整・メールバグ・任意コード実行（`rng_pending.json`・`rng_state.json`・research の記録）。分からないものは None（表示は UNKNOWN）。

### 11.3 そのほかの調べる道具
- `scripts/ocr_watch.py`（文の見張り・記録の末尾）、`scripts/event_audit.py`（ログと文の出来事の突き合わせ）、`scripts/replay_dump.py`（停止時の保存から認識をやり直す）、`scripts/eval_localize.py`・`scripts/ocr_eval.py`（認識の評価）、`scripts/obs_setup.py`・`scripts/obs_isolation_check.py`（OBS のデバッグシーン）。
- 停止時の保存は共通の `telemetry/dump.dump_stop`（2026-12-10）。autoplay（実機で `Stop`・想定外の例外のとき）と ev_train が呼ぶ。`logs/stops/<時刻>/` に raw.png・gba.png・annotated.png（枠つき）・rois/・preproc/・info.json（停止理由・全候補と一致度・直近の文・直近 30 秒の入力・内部状態・いまの手順 `cur_op`・最後の経路探索 `last_plan`・最近の戦闘の判断 `battle_decisions`・安全監視の拒否・M5Stack の状態 `m5stack`）と、復旧を頼むときの引き継ぎの文 `handoff.md` を書く。`scripts/replay_dump.py` で実機なしに認識をやり直せる。
- 認識データセット（`Collector` → `data/dataset/`）を使うのは `scripts/ev_train.py` だけ。

---

## 12. 記録ファイル（中身はゲームの進行に合わせた手元の記録。公開しない）

### 12.1 `data/story_replay/`
| ファイル | 意味 | 書くもの |
|---|---|---|
| `actions.json` | 他者の攻略スクリプトから抽出した操作の種類・引数（頒布しない） | `import_junari_story.py` |
| `replay.json`・`npc_interactions.csv`・`states/` | ストーリー再生の結果・段階ごとの状態 | `replay_story.py` |
| `procedure.json` | 年表から作った手順（story0〜11） | `build_procedure.py` |
| `procedure_own.json` | 自分で書いた道のりの手順 | `route_build.py` |
| `procedure_full.json` | 未確認（コードから参照する所が見つからない） | 未確認 |
| `party.json` | 手持ち（種類・レベル・技・PP・性別・`role`・`hp_seen` など）。先頭が戦闘に出る | runner（PP・レベル・技・進化）、autoplay（捕獲・並べ替え・技を覚えさせる）、`party_tool`、`pc_tool`、`ace_prep` |
| `party_screen.json` | 手持ち画面を読んだ結果 | `party_tool` |
| `box.json` | ボックスにいるポケモン | autoplay（手持ち 6 匹で捕まえたとき）、`pc_tool` |
| `ev_tally.json` | ボールの数（`balls`）、捕まえた記録（`caught`・`caught_log`）、努力値の記録 | autoplay（ボール・捕獲。実機のみ）、`ev_train.py`、`mart_tool` |
| `dex.json` | 図鑑の「捕まえた」の記録（推定） | `state/dex.py`（捕獲・図鑑の印） |
| `collected.json` | 取った道具 | `navigation/items.mark_collected`（runner） |
| `bag.json` | 数が分かっている道具 | `battle/items.save_bag`（買う・使う・`bag_tool read`） |
| `bike.json` | 自転車を SELECT に登録したか | autoplay の `after_op_hook` |
| `defeated_extra.json` | 手順の状態に無い、実機で勝ったトレーナー | autoplay の `trainer_sweep`、runner（勝った文） |
| `flags_extra.json` | 手順の状態に無い、実機で立てたフラグ（カードキーの扉・交換） | runner、`ace_prep` |
| `rng_pending.json` | 後回しにした、もらう・固定シンボルの手順 | runner（`--defer-rng`） |
| `once_pending.json` | 使わずに飛ばした、1 回しか使えない手順（教え技など）。使うかはユーザーが決める | runner |
| `rng_state.json` | 乱数調整の補正・試した記録・済んだ対象 | `rng_gift.py` |
| `*.bak_*` | 手で直す前の写し | 手作業 |

### 12.2 `data/` のそのほか
`database/`（SQLite）、`processed/`、`maps/`・`templates/`（地形画像・境界ブロック・画面の枠の見本・数字の字形）、`dataset/`（認識データセット）、`routes/`（道のり）、`research/`（`ace_plan.md`・`mail_glitch.json`）、`run_settings.json`（育成の設定。`run_settings.py`）、`debug_ui_token.txt`（デバッグ表示の合言葉）。

### 12.3 `logs/`
| ファイル | 意味 | 書くもの |
|---|---|---|
| `last_pos.json` | 最後に確かめた位置（マップが変わったとき） | runner |
| `last_run.json` | 実機の起動の指定（再開に使う） | autoplay・ev_train |
| `autoplay_progress.json` | 段階・手順の進み具合 | autoplay（`progress_hook`） |
| `autoplay_<real/dry>_<時刻>_summary.json` | 実行の要約（段階・戦闘・停止理由・ログ） | autoplay |
| `autoplay_dry_<時刻>.jsonl` | 仮想ゲームの入力 | `DryRunPad` |
| `stop_request.json` | 停止予約 | `request_stop.py`・`run_control` |
| `current_run.json` | いまの実行のログの場所 | `run_control` |
| `party_hp.json` | 手持ちの HP・状態異常 | runner |
| `move_calib.jsonl` | 押した長さと進んだマス数 | runner（goto） |
| `move_log.jsonl` | 技の記録 | runner（`MoveLog`） |
| `ocr_stream.jsonl`・`event_ledger.jsonl`・`text_state.json`・`ocr_samples/`・`ocr_seq/`・`ocr_low/` | 文の見張り（4.4） | `TextWatcher` |
| `mismatch.jsonl` | 一致の低い位置の原因の手がかり | runner（データセットの収集を有効にしたとき） |
| `stops/<時刻>/` | 停止時の画面と内部状態・引き継ぎの文（`handoff.md`） | `telemetry/dump.dump_stop`（autoplay の実機・ev_train） |
| `debug_last.json`・`debug_server*.txt/log` | デバッグ表示の最後の状態・ログ | `debug_server.py` |
| `rng_gift.log`・`rng/` | 乱数調整のログ・画面 | `rng_gift.py` |
| `hw_run*.log`・`real_*`・`own*.log` ほか | 実行の標準出力などの写し（どれが何を書いたかは未確認） | 未確認 |

---

## 13. 安全の決まり（コードで守っているもの）

| 決まり | どこで |
|---|---|
| **全滅を避ける**: HP 0.5 未満・状態異常・主力の PP 2 以下で回復。トレーナー戦の前は HP 0.8 以上。野生戦は HP 0.3 未満で逃げる。ボスの前はレベルと勝つ見込み（0.9）を確かめて育てる。倒れたら HP が分かっていて半分以上のポケモンだけ出す。全滅の文で止まる | `Runner.needs_heal`・`heal`・`run_op`・`handle_ui`・`_send_out`、autoplay の `level_hook`・`ready_check` |
| **色違いは倒さない・必ず止まる**: 色違い、または色違いかが分からない野生では止まる。安全監視は色違いでないと確かめた相手だけ攻撃を認める | `check_wild`・`SafetyMonitor.approve_attack` |
| **マスターボールを使わない**: 実機では選んでいる行の名前が モンスターボール で個数が読めるときだけ投げる。モンスターボールを 0（固定シンボルでは 1）にしない | `throw_ball`・`_confirm_ball`・`recognition/bag.ball_choice`、`rng_gift`（固定シンボルの色違いは人が捕まえる） |
| **にがすを選ばない**: パソコンの小メニューは矢印が「あずける」の行のときだけ A。先頭はあずけない | `pc_tool.PCTool.deposit_one` |
| **1 回しか使えないものを勝手に使わない**: 教え技などは `once_pending.json` に書いて飛ばす。わざマシンは覚えさせずに止まる | `Runner.once_only`・`_defer_once`、autoplay の `teach_hook` |
| **1 個だけの道具は増やすまで使わない** | コードでの扱いは上の 2 つ（教え技・わざマシン）だけ。ほかの 1 個だけの道具（つきのいし・ふしぎなアメなど）を自動で使う処理は無い（未確認の取りこぼしがないかは未確認） |
| **COM4 は同時に 1 つだけ**: `RealPad` は COM4 以外を拒否。`rng_gift.py` は COM4 を使うプロセスが動いていれば始めない。`run_control.resume` は自動操作が動いていれば始めない。`keepalive.py` は自動進行の前に止める | `pad.py`・`rng_gift.com4_users`・`run_control.running` |
| **実機は明示したときだけ**: `--real --allow-real` が両方要る | 各スクリプト |
| **Switch の設定（明るさ・表示）を変えない**: 認識は正規化相関で明るさの違いを吸収する | `localize.py`・`screen.py` |
| **安全監視（`controller/safety.py`）**: 映像が止まっている（入力 3 回以上のあいだ 4 秒同じ）→ 止まる。野生戦に居続けてよいか（急所なしの最大ダメージが残り HP に届く、または急所で倒される確率が 先頭 1%・入れ替えたポケモン 7% を超える → 逃げる）。コントローラーの例外 → 止まる。止まるときは予約入力を取り消してから | `SafetyMonitor`・`Runner._safety_stop`。`on_localize`（位置の一致が低い状態が続く）は定義だけで、runner から呼ばれていない |
| **分からないときは止まる**: 戦闘中に手順に無い はい/いいえ、技の問いで覚えるポケモンや技が分からない、経路が無い、画面が判定できない状態が続く、ボールを上限まで投げても捕まらない、同じ所を行き来する、固定シンボルで逃げる場面 | runner の各所の `Stop` |
| **ニックネームを付けない** | `handle_ui`（`nickname_q` → いいえ） |
| **セーブ（レポート）**: 自動進行（runner・autoplay）はレポートを書かない。`rng_gift.py` は `--save-first` と当たったときに書く | `rng_gift.save_report` |
| **ゲーム由来の素材を公開しない**: `sources/`・`data/`・`logs/` は `.gitignore`。ゲームの画像・他人の配布物（Pokémon Automation の表）はその場で読み、写さない | `.gitignore`、`names.py`・`rng/frlg.py`・`game_ui.py` |
| **停止はフィールドで戦闘外だけ**（停止予約） | `check_stop_request` |

---

## 14. 未確認・制限（コードから分かること）

- `state/game_state.py`（状態の統合管理）は runner に組み込まれていない。
- 努力値は画面で読めない。`ev_tally.json` の努力値は倒した相手から数えた値。
- バッグの中身は `bag.json` の記録だけで扱う（記録に無い道具は持っていない扱い）。ボールの数も記録（投げた・買った数）で数える。
- 図鑑の記録は自動攻略が見た出来事からの推定（戦闘中の図鑑の印が読めたときだけ確かめる）。
- 文の言い回しはキーワードで判定しているので、実機で確かめていない言い回しは出来事にならない（記録だけ残る）。
- フィールドの技は フラッシュ・いあいぎり・いわくだき・なみのり・そらをとぶ を扱う。かいりき・たきのぼり・ダイビングなどは扱わない（経路探索も未対応）。
- そらをとぶはカントーだけ。ナナシマは未対応。
- 道のり（`data/routes/`）は `25_blaine` まで。その先（サカキ・チャンピオンロード・四天王）の手順は無い。
- 任意コード実行は、手持ちをそろえる所まで（10 章）。
- サファリゾーンの戦闘は扱わない（必ず逃げる）。
- ダブルバトルの扱いは未確認（コードに専用の処理は見当たらない）。
- 仮想ゲーム（`virtual.py`）の戦闘は簡略モデルで、手持ちのレベル・捕獲は記録に反映されない（DRY_RUN ではレベル上げ・秘伝技要員の捕獲は飛ばす）。
- `scripts/ev_train.py`（努力値・捕獲のための草むらでの育成）は今のストーリー進行では使っていないが、`run_settings.json` で止めずに設定を変える仕組み・停止時の保存はこちらにある。

---

## 15. 試験と仮想ゲーム
- `python -m unittest discover -s tests -v`（`tests/test_all.py`、`def test` は 140 個。この文書を書くときには実行していない）。
- 仮想ゲーム（`controller/virtual.py`）: フィールドの模擬（`simulation/fieldsim.py`。pokefirered の台本で動く）を 1920x1080 の画像として見せ、入力で動かす。会話・はい/いいえ・戦闘の枠は実機の撮影から切り出したものを重ねる。暗くしてノイズを足す。
- 仮想ゲームでの検証の例: `python scripts/autoplay.py --stages story1-story3 --allow-gift`。

---

## 16. 変更の記録（2026-12-10〜）

外部の開発指示（2026-12-10）の実装順で進めている。

### 16.1 品質確認（指示の Phase 1）
- 2026-12-10 の時点（コミット `0b77cca`）: `python -m unittest discover -s tests` で 140 件。失敗 0・スキップ 0・予期した失敗 0。
- 古い文書との食い違い: 冒頭に書いたとおり（`docs/仕様書.md`・`現状.md` は進化・セーブ・自転車・そらをとぶ・均等なレベル上げを反映していない）。
- つながっていない・使われていないもの: `SafetyMonitor.on_localize`（呼ぶ所なし）、`state/game_state.py`（runner に未接続）、`recognition/facing.py`（デバッグ表示だけ）、`Collector`（ev_train だけ）、`early_tools/`。
- runner.py の作り（約 4000 行）: 1 つの `Runner` が 観測（`observe`）・移動（`goto`・`_walk_chain`）・回復・手順・戦闘（`handle_ui` とその下）・メニュー操作（入れ替え・ボール）・記録の読み書き（`party.json` ほか）を持つ。共有している状態は `pos`・`facing`・`balls`・`member_hp`・`pp`・`status_bad`・`blocked`・`_ctx`（戦闘中の Ctx）・文の見張り `text` など。autoplay はフック（`policy`・`level_hook`・`item_hook` ほか）で外から振る舞いを足す。大きな分け直しは、既存の動きを守る試験をそろえてから行う。

### 16.2 停止時の診断の共通化（Phase 7 の一部）
- `telemetry/dump.dump_stop`・`handoff_text` を足し、autoplay と ev_train から呼ぶ。`runner_state` は属性が無くても落ちないようにした。
- runner に `cur_op`（いまの手順）・`last_plan`（最後の経路探索の要約）、Telemetry に `battles`（最近の戦闘の判断）を足した。
- 未対応: 位置推定の全候補の一覧は、テレメトリーの最後の frame メッセージにあるものだけ（テレメトリーを切ると残らない）。
- 試験: `TestStopDump`。

### 16.3 ボールの誤選択の防止（Phase 3 の一部）
- 13.3 節・7.6 節のとおり。バッグの画面の読み取りを `scripts/bag_tool.py` から `src/recognition/bag.py` に移した（bag_tool からは同じ名前で使える）。
- 未確認: 戦闘中のボールのポケットの一覧・小メニュー（つかう/やめる）の位置が、フィールドの どうぐ のポケット（2026-12-09 に実機で確かめた座標）と同じこと。違えば投げる前に止まる（誤って投げることはない）。
- まだ: 技・技を忘れる・道具・入れ替え・預け入れ・交換・売買・わざマシン・セーブの名前の確かめ（入れ替え・預け入れ・交換・購入はもともと画面で確かめている。技の選択は名前を読んでいない）。
- 試験: `TestBallConfirm`（4 件）。全体で 145 件・失敗 0。仮想ゲームの story1 は従来どおり（もらう手順で止まる）。
