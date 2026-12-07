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
- ESP32 用のビルドが通った（ESP-IDF v6.1）。今は UART0 の上で通信層・メッセージ層・コマンドキュー・スリープ防止を
  動かす骨組みで、Switch 側は入力を捨てる代役（`esp32/main/main.cpp`）。BTstack v1.8.3 の HID の例も ESP-IDF v6.1 で
  ビルドできることを確かめた。
- 今の M5Stack（公式ファーム）のフラッシュ全体のバックアップを取った（2026-12-07、`external/backup/`）。
- まだないもの: Bluetooth の NS1 Pro の模倣、LCD・ボタン・スピーカー、拡張の残り（診断・テレメトリー・一時停止など）。
- **実機には何も書き込んでいない。** 公式ファームのまま動いている。

## 構成

| 場所 | 中身 |
|---|---|
| `src/core/` | ESP-IDF に依らない論理（メッセージ層 `pabb2_device`、`command_queue`、Switch 側の境界 `controller_backend.h`、スリープ防止 `keepalive`、拡張の定義 `autonsw_ext_protocol.h`、表示の省電力 `display_power.h`） |
| `esp32/` | ESP-IDF のプロジェクト（`main/`・`partitions.csv`・`sdkconfig.defaults`）。`src/core` と PA の通信層をそのまま使う |
| `src/platform/common/` | PA の通信層が読む非公開のファイルの代わり（`PabbTime.h`・`LocalMutex.h`・`Tools/ResetListener.h`・`PABotBase2_Config.h`） |
| `tests/host/` | ホストの試験（CRC32C、コマンドキュー、スリープ防止、`pabb2.py` との相互接続、拡張との結合） |
| `third_party/pa_arduino_source/` | PA の Arduino-Source から写したファイル（MIT、無改変）。取得元は `UPSTREAM.md` |
| `docs/` | 調査報告・設計方針・仕様書 |

## ホストの試験の動かし方（COM ポートは使わない）

C++17 のコンパイラー・CMake・Ninja が要る（この PC では Strawberry Perl 同梱の MinGW g++ 13.2 で確認）。

```powershell
cmake -S firmware/m5stack-pabb2/tests/host -B $env:TEMP\m5pabb2-host -G Ninja -DCMAKE_BUILD_TYPE=Release
```
```powershell
cmake --build $env:TEMP\m5pabb2-host
```
```powershell
& "$env:TEMP\m5pabb2-host\test_crc32_basic.exe"; & "$env:TEMP\m5pabb2-host\test_command_queue.exe"; & "$env:TEMP\m5pabb2-host\test_keepalive.exe"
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

```powershell
$env:IDF_TOOLS_PATH='F:\AutoNSW\external\toolchains\espressif'; . F:\AutoNSW\external\toolchains\esp-idf-v6.1\export.ps1
```
```powershell
idf.py -C firmware/m5stack-pabb2/esp32 -B $env:TEMP\m5pabb2-esp32 -DSDKCONFIG="$env:TEMP\m5pabb2-esp32\sdkconfig" build
```

生成物と `sdkconfig` はビルド用のフォルダーにだけ置き、リポジトリには入れない（既定値は `esp32/sdkconfig.defaults`）。
書き込み（`idf.py flash`）は COM4 だけに、利用者の許可を得てから。FRLG の自動操作が COM4 を使っている間はしない。

相互接続試験は、模擬デバイスを 127.0.0.1 の TCP で動かし、`pabb2.py` の `serial.Serial` を試験の中だけ
`socket://` に差し替えてつなぐ。`pabb2.py` 自体は変えない。

## 守ること

- 実機への書き込み・消去・読み出し（COM4 を開く操作）は、利用者の許可を得てから。FRLG の自動操作が動いている間は COM4 を開かない。
- 書き込みの前に、今のフラッシュ全体をバックアップする（`external/backup/`、GitHub に上げない）。
- 公式ファームの BIN は書き換えない・取り込まない。
- 外部のソースを使うときは、ライセンスと著作権表示を残す（PA: MIT。BTstack: 個人の非商用のみ）。
