# AutoNSW

Nintendo Switch のゲームを、PC から自動で遊ぶための個人用のリポジトリ（非公開）。
コントローラは M5Stack（PABotBase2-ESP32 ファーム）を COM4 で操作し、映像はキャプチャボード（OBS 経由）で見る。
ゲームのメモリ読み取りや改造はしない。画面の画像だけで判断する。

## 構成

| 場所 | 中身 | 担当・状態 |
|---|---|---|
| [`lib/autonsw/`](lib/autonsw/) | 共通部品。`pabb2.py`（PABotBase2 の PC 側）、`capture.py`（映像の取得）、`selftest.py`（接続・入力・映像の確認）、`snap.py` | 両方のゲームで使う |
| [`games/frlg/`](games/frlg/) | ポケモン ファイアレッド（Switch Online）の自動攻略。地図データベース、位置推定、自律移動、戦闘・捕獲・育成 | Claude。詳細は [games/frlg/README.md](games/frlg/README.md)、[仕様書](games/frlg/docs/仕様書.md) |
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
| `work/` | 実機の撮影画像などの作業用 | ゲーム画面そのもの |
| `games/frlg/data/`・`games/frlg/logs/` | 撮影画像から切り出した見本・地図の描画などの生成物、手持ちの記録、実機のログ | ゲーム由来・個人の進行 |
| `games/champions/data/*.sqlite3` | PokéAPI の CSV から作るデータベース | 作り直せる・大きい |

外部のリポジトリはサブモジュールとして登録している（中身は含めず、使う版だけを記録する）:
- `games/frlg/sources/pokefirered` … [pret/pokefirered](https://github.com/pret/pokefirered)（ファイアレッドを分解して作り直したソース。公式のソースではない）
- `games/champions/vendor/{damage-calc,pokeapi,pokemon-showdown}` … smogon・PokeAPI のリポジトリ

取り込むとき: `git clone --recurse-submodules https://github.com/Cola0912/AutoNSW` （後からなら `git submodule update --init`）

## 機器を使うときの決まり

- 書き込んでよいシリアルポートは COM4 だけ。ポートを pyserial で直接開かない（ESP32 がリセットされ、Switch との接続が切れる）
- COM4 とカメラは同時に1つのプログラムしか使えない。FRLG とチャンピオンズで使うときは、使い始めと終わりを `作業記録.md` に書く
- Switch 本体の設定（画面の明るさなど）は変えない
- ファイアレッドでは許可なくレポート（セーブ）を書かない
