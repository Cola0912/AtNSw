# firmware/m5stack-pabb2 — PABotBase2 互換の M5Stack GRAY 用ファームウェア（作業中）

M5Stack GRAY（ESP32）を、Pokémon Automation（PA）からも AutoNSW からも今までどおりコントローラーとして使いつつ、
内蔵の LCD・物理ボタン・スピーカーで状態の表示・操作・安全監視（緊急停止など）を足すためのファームウェア。
FRLG 専用にせず、どのゲームでも使える共通部品として作る。

## 今の状態（2026-12-07）

- Phase 0 の調査を終えた → [docs/phase0_調査報告.md](docs/phase0_調査報告.md)
  - 今使っている公式 PABotBase2-ESP32 ファームは **ソースから作り直せない**（本体のソースが非公開）。
  - そのため PABotBase2 互換のファームを独自に作る。通信層は PA の MIT ソースを無改変で使う。
- 設計の方針 → [docs/設計方針.md](docs/設計方針.md)
- 実装済みの取り決め → [docs/仕様書.md](docs/仕様書.md)
- ホストで動く試作（通信層＋メッセージ層＋コマンドキュー＋緊急停止）ができた。
  変更していない `lib/autonsw/pabb2.py` から接続して 21/21 合格。
- Switch のスリープ防止（Phase 14、既定 OFF）と、それを操作する拡張プロトコル（0xF0〜）をホストで実装した。
  PC 側は `lib/autonsw/m5stack_ext.py`（公式ファームには何も送らない）。結合試験 33/33 合格。
  **スリープを実際に防げるかは実機で未確認。**
- Bluetooth で Switch に NS1 のワイヤレス Pro コントローラーとしてつなぐ部分を作った（BTstack v1.8.3）。
  振る舞いの層（`src/core/ns1_pro_protocol`）はホストで試験済み。BTstack とのつなぎ（`esp32/main/bt_ns1_backend`）を含む
  ESP32 のファームのビルドが通った（ESP-IDF v6.1、アプリ 約 483 KB）。取り決めは [仕様書](docs/仕様書.md) の 5 章。
- 拡張に診断（`GET_DIAGNOSTICS` 0xF1。Switch との接続の段階・回数・送る間隔など）を足した。結合試験 34/34 合格。
- 実機の確かめの道具 `tools/hw_check.py` と手順 [docs/実機確認手順.md](docs/実機確認手順.md) を用意した。
- 今の M5Stack（公式ファーム）のフラッシュ全体のバックアップを取った（2026-12-07、`external/backup/`）。
- LCD の表示（5 ページ）と物理ボタン（A・B でページ送り、C で緊急停止、緊急停止中の C 長押しで解除）を作り、実機で確かめた（[仕様書](docs/仕様書.md) の 6 章）。
- LCD の設定メニュー（スリープ防止のモード・間隔、画面の明るさ・暗くする／消すまでの時間、最初のページ。モード以外は NVS に保存）を作った。
  実機（2026-12-08）で、保存・再起動の後の読み込み・保存の間の送る間隔（最大 24.0ms）を確かめた（仕様書 6.3・7.2）。
- まだないもの: スピーカー、拡張の残り（テレメトリー・一時停止など）。
- 2026-12-07 に実機に書き込み、Switch 2 でペアリング・ボタン・スティック・送る間隔（約 16ms）・電源の入れ直しの後の自動の再接続を確かめた
  （[仕様書](docs/仕様書.md) の 7.2）。Switch のスリープのときの動きと PA での接続は未確認。公式ファームに戻すときは手順書の 9。

## 構成

| 場所 | 中身 |
|---|---|
| `src/core/` | ESP-IDF に依らない論理（メッセージ層 `pabb2_device`、`command_queue`、Switch 側の境界 `controller_backend.h`、スリープ防止 `keepalive`、拡張の定義 `autonsw_ext_protocol.h`、表示の省電力 `display_power.h`、NS1 Pro の振る舞い `ns1_pro_protocol`、ボタン `buttons.h`、使う字だけのフォント `u8g2_subset`、設定メニューの値と保存の形 `ui_settings`） |
| `esp32/` | ESP-IDF のプロジェクト（`main/`・`components/btstack_config/`・`partitions.csv`・`sdkconfig.defaults`）。`src/core` と PA の通信層をそのまま使い、`main/bt_ns1_backend` で BTstack につなぐ。LCD は `main/ui_task`、設定の保存は `main/settings_store` |
| `tools/` | `hw_check.py`（実機の確かめ）・`input_check.py`（本体設定の動作チェックの画面で使う入力）。どちらも FRLG の育成が動いていたら COM4 を開かない |
| `src/platform/common/` | PA の通信層が読む非公開のファイルの代わり（`PabbTime.h`・`LocalMutex.h`・`Tools/ResetListener.h`・`PABotBase2_Config.h`） |
| `tests/host/` | ホストの試験（CRC32C、コマンドキュー、スリープ防止、NS1 Pro の振る舞い、ボタン、フォント、設定、`pabb2.py` との相互接続、拡張との結合） |
| `third_party/pa_arduino_source/` | PA の Arduino-Source から写したファイル（MIT、無改変）。取得元は `UPSTREAM.md` |
| `docs/` | 調査報告・設計方針・仕様書・実機確認手順 |

## ホストの試験の動かし方（COM ポートは使わない）

C++17 のコンパイラー・CMake・Ninja が要る（この PC では Strawberry Perl 同梱の MinGW g++ 13.2 で確認）。

```powershell
cmake -S firmware/m5stack-pabb2/tests/host -B $env:TEMP\m5pabb2-host -G Ninja -DCMAKE_BUILD_TYPE=Release
```
```powershell
cmake --build $env:TEMP\m5pabb2-host
```
```powershell
& "$env:TEMP\m5pabb2-host\test_crc32_basic.exe"; & "$env:TEMP\m5pabb2-host\test_command_queue.exe"; & "$env:TEMP\m5pabb2-host\test_keepalive.exe"; & "$env:TEMP\m5pabb2-host\test_ns1_pro_protocol.exe"; & "$env:TEMP\m5pabb2-host\test_buttons.exe"; & "$env:TEMP\m5pabb2-host\test_u8g2_subset.exe"; & "$env:TEMP\m5pabb2-host\test_ui_settings.exe"
```
```powershell
python firmware/m5stack-pabb2/tests/host/test_pabb2_interop.py "$env:TEMP\m5pabb2-host\pabb2_host_device.exe"
```
```powershell
python firmware/m5stack-pabb2/tests/host/test_keepalive_interop.py "$env:TEMP\m5pabb2-host\pabb2_host_device.exe"
```

## ESP32 用のビルド（書き込みはしない）

道具は `external/`（GitHub に上げない）に置く。

| もの | 場所 | 版 |
|---|---|---|
| ESP-IDF | `external/toolchains/esp-idf-v6.1` | v6.1（公式ファームと同じ） |
| ESP-IDF の道具（コンパイラーなど） | `external/toolchains/espressif`（`IDF_TOOLS_PATH`） | xtensa-esp-elf-gcc 15.2.0 |
| BTstack | `external/toolchains/btstack` | v1.8.3（2026-10-23） |
| LovyanGFX | `external/toolchains/LovyanGFX` | v1.3.1（LCD の描画と日本語フォント） |

```powershell
$env:IDF_TOOLS_PATH='F:\AutoNSW\external\toolchains\espressif'; . F:\AutoNSW\external\toolchains\esp-idf-v6.1\export.ps1
```
```powershell
idf.py -C firmware/m5stack-pabb2/esp32 -B $env:TEMP\m5pabb2-esp32 -DSDKCONFIG="$env:TEMP\m5pabb2-esp32\sdkconfig" build
```

生成物と `sdkconfig` はビルド用のフォルダーにだけ置き、リポジトリには入れない（既定値は `esp32/sdkconfig.defaults`）。
書き込み（`idf.py flash`）は COM4 だけに、利用者の許可を得てから。FRLG の自動操作が COM4 を使っている間はしない。
手順は [docs/実機確認手順.md](docs/実機確認手順.md)（書き込み・確かめ・元に戻す）。

ESP32 のビルドは BTstack を `external/toolchains/btstack` から読む（環境変数 `BTSTACK_ROOT` で変えられる）。
ホストの試験も、そこに BTstack があれば HID 記述子の大きさを BTstack の解析器で確かめる（`-DBTSTACK_ROOT=` で変えられる）。
LovyanGFX も同じく `external/toolchains/LovyanGFX` から読む（`LOVYANGFX_ROOT`）。無いと ESP32 のビルドは止まる。ホストの試験は、あれば本物のフォントでも確かめる。

相互接続試験は、模擬デバイスを 127.0.0.1 の TCP で動かし、`pabb2.py` の `serial.Serial` を試験の中だけ
`socket://` に差し替えてつなぐ。`pabb2.py` 自体は変えない。

## 守ること

- 実機への書き込み・消去・読み出し（COM4 を開く操作）は、利用者の許可を得てから。FRLG の自動操作が動いている間は COM4 を開かない。
- 書き込みの前に、今のフラッシュ全体をバックアップする（`external/backup/`、GitHub に上げない）。
- 公式ファームの BIN は書き換えない・取り込まない。
- 外部のソースを使うときは、ライセンスと著作権表示を残す（PA: MIT。BTstack: 個人の非商用のみ。LovyanGFX: MIT・BSD-2-Clause、IPA フォントは IPA フォントライセンス）。
