# Phase 0 調査報告: 今の PABotBase2-ESP32 ファームウェアは作り直せるか

調査日: 2026-12-07。実機（COM4）は開いていない。BIN の解析はすべて手元のファイルをオフラインで行った。

## 結論

1. **公式の PABotBase2-ESP32 ファームウェアは、ソースから作り直せない。**
   ファームウェア本体（Bluetooth で NS1 Pro コントローラーを模倣する部分、メッセージの振り分け、
   デバイス側のコマンドキュー、ESP32 への移植部分）のソースはどこにも公開されていない。
   公開されているのは BIN と、PC 側のソース、通信プロトコルの部品（MIT）だけ。
2. **BIN の書き換えもしない。** 配布の条件は「非営利なら無償」とだけ書かれていて、改変の許可は書かれていない。
   技術的にも、非公開のコードに機能を差し込むのは壊れやすい。
3. **代わりに、PABotBase2 互換のファームウェアを独自に作る。** 通信層は PA が MIT で公開している
   デバイス側の部品をそのまま使える。ホスト上の試作で、変更していない `lib/autonsw/pabb2.py` から
   つなぎ、21 項目すべてに合格した（後述）。残る大きな仕事は、Bluetooth で NS1 Pro コントローラーを
   模倣する部分と、LCD・ボタン・スピーカー。

## 1. 公開されているもの・されていないもの

### 公開されているソース

| 場所 | 中身 | ライセンス |
|---|---|---|
| [PokemonAutomation/Arduino-Source](https://github.com/PokemonAutomation/Arduino-Source) `Common/PABotBase2/` | メッセージ層の定義、コントローラーごとのメッセージ、**通信層（PC 側 CC と デバイス側 FW の両方）** | MIT（Copyright (c) 2021 Alexander J. Yee） |
| 同 `Common/ControllerStates/`・`Common/CRC32/` | NS1 の入力レポートの構造、CRC32C | MIT |
| 同 `SerialPrograms/` | PA 本体（PC 側）。接続・版の確認・コマンドキューの管理 | MIT |

手元の写し: `external/ref/Arduino-Source`（コミット `d606a84`、2026-12-04。浅い・一部だけの取得）。

### 公開されていないもの（ファームウェア本体）

- 通信層が `PABB2_FIRMWARE` のときに読む `PabbTime.h`・`LocalMutex.h`・`Tools/ResetListener.h`・`PABotBase2_Config.h`。
  GitHub 全体のコード検索でも、`#include` している Arduino-Source 以外に見つからない。
- メッセージの振り分け、デバイス側のコマンドキュー、NS1 Pro コントローラーの模倣（HID 記述子・SDP・サブコマンド・
  SPI フラッシュの模倣・入力レポートの送り方）、ESP32 への移植部分、`sdkconfig`、BTstack の設定。
- BIN 内のソースのパスから、開発者の手元の非公開リポジトリ `Firmware/`（その下に `3rdParty/btstack`）で作られていると分かる。

### PokemonAutomation の他のリポジトリ

| リポジトリ | 中身 |
|---|---|
| `Packages` の `Firmware/` | BIN と UF2 だけ（ESP32・ESP32-S3・Pico 1W/2W・RP2040・RP2350）。README は「PABotBase は非営利なら無償。それ以外は管理者に連絡」 |
| `Microcontroller` | 文書とリリースだけ（2025-03 から非推奨） |
| `ComputerControl` | 文書とリリースだけ |

## 2. 今のファームウェアの正確な版と構成（BIN から読んだ値）

対象: `PABotBase2-ESP32-2026101400.bin`（PA SerialPrograms 0.71.6 に同梱。`Packages` の同名ファイルと同じ版）

| 項目 | 値 |
|---|---|
| 大きさ・SHA-256 | 700,048 バイト、`81bd1cd707e054ab78cc39f5b39903eeeab7781edb8cef529836c913347a5185` |
| 形式 | 0x0 に書く結合済みイメージ（0x1000 ブートローダー、0x8000 パーティション表、0x10000 アプリ） |
| アプリの名前・版 | `PABotBase2-ESP32-btstack`、版 `8906680-dirty`（非公開リポジトリの短いハッシュ。未コミットの変更あり） |
| ビルド日時 | 2026-10-14 22:41:26 |
| ESP-IDF | **v6.1** |
| アプリの大きさ | 634,512 バイト、6 区画、エントリー 0x40081a58 |
| ヘッダーのフラッシュ設定 | 2MB・DIO・40MHz |
| 対応チップの版 | v0.0〜v3.99（M5Stack GRAY の ESP32-D0WDQ6 rev v1.0 を含む） |
| Bluetooth スタック | **BTstack**（ESP32 の VHCI 経由、Classic の HID デバイス）。BLE の SM のコードも入っている |
| ペアリング情報の保存 | BTstack の TLV（`btstack_tlv_esp32.c`）とリンクキーの DB（`btstack_link_key_db_tlv.c`）→ ESP-IDF の NVS。名前空間は文字列 `BTstack` と推定（未確認） |
| 見えるタスク | `main_task`、`btstack_thread`、`ipc_task`、入力レポートを送るループ `run_report_loop()`。優先度とコアは BIN から読めない |
| OTA | なし（otadata・ota パーティションがない） |

パーティション表:

| 名前 | 種別 | オフセット | 大きさ |
|---|---|---|---|
| nvs | data/nvs | 0x9000 | 0x6000（24KB） |
| phy_init | data/phy | 0xF000 | 0x1000 |
| factory | app | 0x10000 | 0x100000（1MB） |

PA と接続したときに機器が返した値（作業記録.md、2026-12-05 の SerialPrograms.log）:
921,600bps、接続プロトコル 2026061800、パケットの最大 64 バイト、並べ替えの窓 128、プログラム ID 0x10、
fw 2026101400、名前 `PABotBase2-ESP32`、コントローラー 0x1180/0x1181/0x1182、コマンドキュー 255。

## 3. 機器とバックアップ

- 機器（`esptool flash-id`、2026-12-05）: ESP32-D0WDQ6 rev v1.0、240MHz、水晶 40MHz、フラッシュ 16MB（GigaDevice）、
  USB-UART は CP2104。MAC は機器固有なのでここには書かない（作業記録.md を参照）。
- 公式資料（docs.m5stack.com/en/core/gray）と指示の GPIO は一致した:
  LCD ILI9342C（MOSI 23、CLK 18、CS 14、DC 27、RST 33、BL 32。MISO なし）、ボタン A=39・B=38・C=37、スピーカー 25（DAC）、
  I2C SDA 21・SCL 22（IP5306 0x75、MPU6886 0x68、BMM150 0x10）。TF カードが同じ SPI（MISO 19、CS 4）。
  公式資料はフラッシュを 16MB と 4MB の両方で書いていて食い違う。この機器は 16MB（実測）。
  基板の版（IMU が MPU6886 か、画面が IPS か）は実機の起動時に I2C と表示で確かめる。
- 既存のバックアップ: `external/backup/M5Stack-GRAY_98f4ab6cebb4_full16MB_20261205.bin`
  - 16,777,216 バイト、SHA-256 `c42026b8f446b04c8a9a7446b9857b7e13399ab30fc65ebaed8278ecfaa262dc`（同名の `.sha256` と一致。今日も計算し直して一致）
  - 取得: 2026-12-05、`esptool read-flash 0 ALL`、`verify-flash` で一致を確認済み
  - **中身は PABotBase2 を書く前の状態**（Arduino のプログラム、ESP-IDF v4.4.1、2022-04-20）
- 今の状態（公式 PABotBase2 を書いた後）のバックアップ: 2026-12-07 に取得（10 章）。

## 4. ライセンスのまとめ

| もの | 条件 | このプロジェクトでの扱い |
|---|---|---|
| Arduino-Source（PABotBase2 の通信層・定義） | MIT | 写して使う。`third_party/pa_arduino_source/` に LICENSE と取得元を置く |
| 公式 PABotBase2 ファームウェア（BIN） | 「非営利なら無償」。改変・再配布の条件は書かれていない | 書き換えない・中身を取り込まない。元に戻す用に手元で使うだけ |
| BTstack（BlueKitchen） | BSD 型＋「個人の利益のためだけ、商用・金銭目的でない」こと（第 4 条）。商用は別契約 | AutoNSW は非公開の個人用なので条件の範囲。配布しない |
| ESP-IDF（Bluedroid を含む） | Apache-2.0 | 使ってよい |
| NS1 Pro コントローラーの資料 | dekuNukem/Nintendo_Switch_Reverse_Engineering（ライセンスなし）、Brikwerk/nxbt（MIT）、joycontrol（GPL-3.0） | 資料は仕様の理解に使い、文章は写さない。コードを参考にするなら MIT の nxbt だけにし、著作権表示を残す。GPL のコードは写さない |
| LCD の描画（M5GFX・LovyanGFX など） | 未確認 | 採用前に確かめる |

## 5. 拡張に使えるところ（公式の仕組みとの関係）

- メッセージ層の版は `PABB2_MESSAGE_PROTOCOL_VERSION = 2026061806`。PA は版の上位（÷100）が 20260618 か、
  下位がプログラム ID ごとの最小値以上かを確かめる。
- PA は **プログラム ID 0x00（未指定）も同じ版で受け付ける**。独自ファームは公式の ESP32 の ID（0x10）を名乗らず、0x00 を返す。
- 使われているメッセージのオペコード: 0x00〜0x04、0x10〜0x14、0x20〜0x26、0x30〜0x37、0x40〜0x43、0x82、0x90〜0x98、0xA0〜0xAC。
  **独自の拡張に使ってよい予約領域や仕組みは定められていない。**
- PA は処理できないメッセージをデバイスから受けると、その回の受信処理を途中でやめる
  （`PABotBase2_DeviceHandle.cpp`）。後ろにある完了通知などの処理が次の受信まで遅れるので、
  **PA が接続しているときは標準以外のメッセージを一切送らない。** `CQ_COMMAND_DROPPED`（0x40）も PA は処理しない。
  知らない要求への `REQUEST_DROPPED`（0x10）は PA が読み飛ばすので安全。
- 通信層の帯域外の情報（`INFO_*`）は PA が捨てるだけなので、診断の文字列などに使える余地はある。

## 6. ホスト上の試作と試験の結果

ESP-IDF なしで動く形で、実機と同じコードをホストで組んだ（`tests/host`）。

- 通信層: PA の `PABotBase2FW_ReliableStreamConnection` ほか（MIT、無改変）
- 非公開の 4 ファイルの代わり: `src/platform/common/`（独自）
- メッセージ層とコマンドキュー: `src/core/`（独自。実機でもそのまま使う）
- 模擬デバイス: UART の代わりに 127.0.0.1 の TCP、Switch の代わりに状態を時刻つきで記録

ビルド: Strawberry Perl 同梱の MinGW g++ 13 系＋CMake＋Ninja。警告なし。

| 試験 | 結果 |
|---|---|
| `test_crc32_basic`（ESP32 で使う汎用版 CRC32C の検査値） | 合格 |
| `test_command_queue`（順の実行・時間のずれ・キャンセル・置き換え・緊急停止・満杯） | 合格 |
| `test_pabb2_interop.py`（**変更していない `pabb2.py`** から接続） | **21/21 合格を 5 回続けて** |

相互接続試験で確かめたこと: ハンドシェイク（ASK_RESET・版・パケットサイズ・窓）、機器情報、コントローラー種別の切り替え、
REQUEST_STATUS、ボタンとスティックの値、100ms×50 の時間（PC から見て 5.000〜5.032 秒、デバイス側の予定の幅 4901〜4902ms）、
キャンセル、開き直し、PC→デバイスの 3% を壊したときの CRC での破棄と再送からの回復（順番どおり・重複なし）、
緊急停止（中立に戻る・その後の入力を出さない・完了と偽らない・状態の取得は続く）。

デバイス側の 1 回ごとの間隔は 98〜102ms の揺れがあった。記録したのは模擬デバイスのループが状態を切り替えた時刻で、
Windows のタイマーの粗さによる遅れ。予定の時刻は前の終わりから数えるので遅れは積み重ならない（幅で確認）。

## 7. 未確認のこと

- 公式ファームの細かな動作: キューが空のときに最後の状態を保つか中立に戻すか（試作は安全のため中立）、
  ASK_RESET で予約を捨てるか、`CQ_COMMAND_FINISHED` の時刻の単位、知らない要求への応答、
  `REQUEST_SESSION_NUM`（0x30）と `PLAYER_LIGHTS` 要求（0x93）の応答の形。実機で公式ファームと比べて確かめる。
- 公式 PA 本体（SerialPrograms）からの接続は、まだ試していない（実機かホストの仮想 COM が要る）。
- ~~NVS のペアリング情報の名前空間~~ → `BTstack` と確定（10 章）。ただしリンクキーの保存場所は未解明。
- 公式ファームのタスクの優先度・コア（BIN からは読めない）。独自ファームでは自分で決める。
- 基板の版（IMU・画面の種類）。

## 10. 追記（2026-12-07）: 今の状態のバックアップと NVS の中身

利用者の許可を得て、COM4 でフラッシュ全体を読み出した（書き込み・消去はしていない）。

- ファイル: `external/backup/M5Stack-GRAY_<MAC>_full16MB_20261207_pabb2-official.bin`（GitHub に上げない）
  - 16,777,216 バイト、SHA-256 `d9ec04027dbd9a210c00137ffb91c6ef6817c0712ddf3bb30bff8664da97a644`（同名の `.sha256`）
  - `esptool read-flash 0 ALL`。921,600bps では 31% でデータ化け（`Corrupt data`）になり失敗、460,800bps で成功（約 6 分 40 秒）。
    esptool は読み出しの最後にデバイス側の MD5 と照合する。読み出しの後は FRLG の育成が COM4 を使うため、`verify-flash` はしていない。
- 中身: パーティション表は公式どおり（nvs 0x9000/0x6000、phy_init 0xF000/0x1000、factory 0x10000/1MB）。
  アプリは `PABotBase2-ESP32-btstack`、版 `8906680-dirty`、ESP-IDF v6.1、2026-10-14 22:41:26 のビルド。0x110000 より後ろはすべて 0xFF。
- NVS の名前空間は `BTstack` と `phy` の 2 つだけ。
  - `phy`: 無線の補正値（`cal_data`・`cal_mac`・`cal_version`）
  - `BTstack`: `SMER`・`SMIR`（BLE のセキュリティマネージャーの鍵）だけ
  - **Classic のリンクキー（BTstack のリンクキー DB のタグは `B` で始まる）は NVS にない。** 公式ファームが Switch との
    ペアリングをどこに・どう持っているかは未解明（電源を切っても自動で再接続できた記録はある）。独自ファームは BTstack の
    リンクキー DB（TLV→NVS）に保存する。
- 元に戻すときは、この全体バックアップを `write-flash --flash-mode keep --flash-freq keep --flash-size keep 0x0` で書けば、
  NVS も含めて今の状態にそっくり戻る（COM4、利用者の許可が要る）。
