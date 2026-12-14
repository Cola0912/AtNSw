# AutoNSW

Nintendo Switch のゲームを、PC から自動で遊ぶための個人のリポジトリ。

> 非公式のファンの作品です。任天堂・株式会社ポケモン・ゲームフリーク・クリーチャーズとは関係ありません。
> ゲームの ROM・画像・音などの著作物は含めていません（「リポジトリに含めないもの」を参照）。動かすには自分で持っているソフトが要ります。

コントローラは M5Stack（PABotBase2-ESP32 ファーム）を COM4 で操作し、映像はキャプチャボード（OBS 経由）で見る。
自動攻略は画面の画像だけで判断する。ROM・本体（CFW）の改造はしない。
ファイアレッドの自作イベント・デバッグ機能（`games/frlg/frlg_debug_system/`）は、普通のソフトとセーブデータのまま、ゲーム内のバグ（任意コード実行）で入れる。

## AI で書いています

このリポジトリのコード・文書・コミットは、すべて AI のコーディングエージェントが書いています。
作者は何を作るかを決めて指示し、Switch の実機で動きを確かめています。

- [Claude Code](https://claude.com/claude-code)（Anthropic）… ファイアレッド（`games/frlg/`）、共通部品（`lib/`）、M5Stack のファーム（`firmware/`）など、ほぼ全部
- [Codex](https://openai.com/codex/)（OpenAI）… ポケモンチャンピオンズ（`games/champions/`）

AI が書いたものなので、間違いが残っているかもしれません。実機に書き込む道具は、自分のセーブのバックアップを取ってから使ってください。

## 構成

| 場所 | 中身 | 担当・状態 |
|---|---|---|
| [`lib/autonsw/`](lib/autonsw/) | 共通部品。`pabb2.py`（PABotBase2 の PC 側）、`capture.py`（映像の取得）、`selftest.py`（接続・入力・映像の確認）、`snap.py` | 両方のゲームで使う |
| [`games/frlg/`](games/frlg/) | ポケモン ファイアレッド（Switch Online）の自動攻略。地図データベース、位置推定、自律移動、戦闘・捕獲・育成 | Claude。詳細は [games/frlg/README.md](games/frlg/README.md)、[仕様書](games/frlg/docs/仕様書.md) |
| [`games/frlg/frlg_debug_system/`](games/frlg/frlg_debug_system/) | ファイアレッドに任意コード実行でデバッグ機能・自作イベント（初代レッド戦など）を入れる一式。mGBA での試験台つき | Claude。[README](games/frlg/frlg_debug_system/README.md)、[仕様](games/frlg/frlg_debug_system/SPEC.md) |
| [`games/frlg/early_tools/`](games/frlg/early_tools/) | ファイアレッドの初期の道具（最初の3匹の厳選 `gensen.py`、乱数 `rng_search.py`、裏ID `sid_helper.py` など） | 以前の版。今の本体は `games/frlg/src` |
| [`games/champions/`](games/champions/) | ポケモンチャンピオンズの対戦の自動化（データ・ダメージ計算・学習した方策） | Codex。引き継ぎは [games/champions/HANDOFF.md](games/champions/HANDOFF.md) |
| [`firmware/m5stack-pabb2/`](firmware/m5stack-pabb2/) | M5Stack GRAY 用の PABotBase2 互換ファーム（LCD・物理ボタン・スピーカー・緊急停止を足す）。調査・設計・ホストの試作 | Claude。作業中、実機には未書き込み。[README](firmware/m5stack-pabb2/README.md) |
| [`作業記録.md`](作業記録.md) | 両方の作業の共通の記録（担当・判断・再現手順・検証結果） | 作業の節目ごとに追記する |

新しいゲームは `games/<ゲーム名>/` に足す。複数のゲームで使う部品は `lib/` に置く。

## リポジトリに含めないもの（手元にだけある）

| 場所 | 中身 | 理由 |
|---|---|---|
| `external/PA/`・`external/downloads/` | Pokémon Automation（SerialPrograms）本体と配布 zip。日本語の名前の表を読む | 他人の配布物・大きい |
| `external/ref/` | 参考にした外部のコード（Arduino-Source、RNG の資料など） | 他人のコード |
| `external/backup/` | M5Stack のファームの書き込み前の全体バックアップ | 機器固有 |
| `work/`・`lib/work/` | 実機の撮影画像・操作の記録などの作業用 | ゲーム画面そのもの |
| `実機データ/` | 自分のソフトから吸い出した ROM・セーブ | 著作物 |
| `games/frlg/data/me.json` | ゲームの主人公の名前（`{"name": "..."}`。作るポケモンの親の名前に使う。無ければ「レッド」） | 個人の情報 |
| `games/frlg/data/`・`games/frlg/logs/` | 撮影画像から切り出した見本・地図の描画などの生成物、手持ちの記録、実機のログ | ゲーム由来・個人の進行 |
| `games/champions/data/*.sqlite3` | PokéAPI の CSV から作るデータベース | 作り直せる・大きい |

外部のリポジトリはサブモジュールとして登録している（中身は含めず、使う版だけを記録する）:
- `games/frlg/sources/pokefirered` … [pret/pokefirered](https://github.com/pret/pokefirered)（ファイアレッドを分解して作り直したソース。公式のソースではない）
- `games/champions/vendor/{damage-calc,pokeapi,pokemon-showdown}` … smogon・PokeAPI のリポジトリ

取り込むとき: `git clone --recurse-submodules https://github.com/Cola0912/AtNSw` （後からなら `git submodule update --init`）

## 環境を作る（ほかの PC で再現する）

Windows 11 で確かめている。コマンドは PowerShell で、リポジトリの一番上から打つ。

1. 取り込む（外部のリポジトリはサブモジュール）

   ```powershell
   git clone --recurse-submodules https://github.com/Cola0912/AtNSw
   ```

2. Python 3.12 の依存を入れる（版は `requirements.txt` に固定）

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. 道具（リポジトリに含めない。各自で入れる）

   | 道具 | 版 | 置き場所・使う所 |
   |---|---|---|
   | ffmpeg | 7 以上（9.0.1 で確認） | PATH に通す。動画づくり（`games/frlg/scripts/make_red_event_video.py`） |
   | Node.js | 22（22.14.0 で確認） | チャンピオンズ（`games/champions/`、`npm install`） |
   | mGBA | 0.10.5（win64） | `external/toolchains/mgba/mGBA-0.10.5-win64/`。frlg_debug_system の試験台 |
   | Arm GNU Toolchain（arm-none-eabi） | 15.2.Rel1 | `external/toolchains/armgnu/`。frlg_debug_system の機械語づくり |
   | ESP-IDF・BTstack | v6.1・v1.8.3 | `external/toolchains/`。M5Stack のファーム（[README](firmware/m5stack-pabb2/README.md)） |
   | Pokémon Automation（SerialPrograms） | 0.71.6（Windows x64） | `external/PA/SerialPrograms-0.71.6-Windows-x64/`。日本語の名前の表・乱数の表を読む（MIT。無くても試験は飛ばして通る） |

4. ゲームのデータ（著作物なので含めない。自分の持っているソフトから用意する）

   - ファイアレッドの ROM: `games/frlg/data/research/rom/switch_jp_fr.gba`（Switch 版の日本語版。mGBA の試験台が使う）
   - 初代の赤・緑の ROM: `実機データ/Game Boy/`（初代レッド戦の絵・曲を取り出す。`tools/red_event/identify_rom.py` で照合）

5. 地図のデータベースと画像を作る（サブモジュールの pokefirered から。合わせて 2 分ほど）

   ```powershell
   cd games/frlg; python scripts/build_database.py; python scripts/render_maps.py; cd ../..
   ```

6. 試験（まっさらに取り込んで 1〜5 をしたあと、どちらも通ることを確かめた）

   ```powershell
   python -m pytest -q games/frlg/frlg_debug_system/tests
   ```
   ```powershell
   python -m unittest discover -s games/frlg/tests
   ```

7. 実機（任意）: M5Stack（PABotBase2 互換ファーム）を USB でつなぎ、キャプチャボードの映像を OBS の仮想カメラ・WebSocket で受ける。
   COM ポート・カメラ番号は各自の環境に合わせる（下の決まりは作者の環境）。

## 機器を使うときの決まり

- 書き込んでよいシリアルポートは COM4 だけ。ポートを pyserial で直接開かない（ESP32 がリセットされ、Switch との接続が切れる）
- COM4 とカメラは同時に1つのプログラムしか使えない。FRLG とチャンピオンズで使うときは、使い始めと終わりを `作業記録.md` に書く
- Switch 本体の設定（画面の明るさなど）は変えない
- ファイアレッドでは許可なくレポート（セーブ）を書かない

## ライセンス

このリポジトリのコードと文書は [MIT ライセンス](LICENSE)。ただし次は元のライセンスに従う。

- `firmware/m5stack-pabb2/third_party/pa_arduino_source/` … Pokémon Automation（Arduino-Source）の一部。MIT（[LICENSE](firmware/m5stack-pabb2/third_party/pa_arduino_source/LICENSE)）
- サブモジュール（`games/frlg/sources/pokefirered`、`games/champions/vendor/*`）… それぞれのリポジトリのライセンス。中身はこのリポジトリに含まない
- `games/champions/data/`・`games/champions/runs/` の対戦のデータ・記録 … Pokémon Showdown のデータ（MIT）と公開リプレイから取った物

ポケモンの名前・ゲームの仕組みなどの権利は任天堂・株式会社ポケモン・ゲームフリーク・クリーチャーズにある。
