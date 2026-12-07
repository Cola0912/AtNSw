# 取り込んだ外部のソース: PokemonAutomation/Arduino-Source（MIT）

- 取得元: https://github.com/PokemonAutomation/Arduino-Source
- コミット: `d606a8483c693e164cb5393a7250e881006c6aa0`（2026-12-04 "Pixel rmsd masked neon (#2000)"）
- ライセンス: MIT（同じフォルダーの `LICENSE`、Copyright (c) 2021 Alexander J. Yee）
- 中身は変えていない。元のフォルダー構成のまま置き、`#include "Common/..."` がそのまま通るようにしている。

## 取り込んだファイル

| ファイル | 役割 |
|---|---|
| `Common/PABotBase2/ReliableConnectionLayer/PABotBase2_PacketProtocol.h` | パケットの構造・オペコード・接続プロトコルの版 |
| `Common/PABotBase2/ReliableConnectionLayer/PABotBase2_PacketParser.*` | 受信したバイト列からパケットを切り出し CRC を確かめる |
| `Common/PABotBase2/ReliableConnectionLayer/PABotBase2_PacketSender.*` | 送信・ACK 待ち・再送 |
| `Common/PABotBase2/ReliableConnectionLayer/PABotBase2_StreamCoalescer.*` | 順不同で届いたストリームの組み立て直し |
| `Common/PABotBase2/ReliableConnectionLayer/PABotBase2FW_ReliableStreamConnection.*` | デバイス側の通信層（上の部品をまとめたもの） |
| `Common/PABotBase2/PABotBase2_MessageProtocol.h` | メッセージ層のオペコードと版 |
| `Common/PABotBase2/Controllers/PABotBase2_Controller_NS1_OemController.h` | NS1 コントローラーのメッセージ |
| `Common/ControllerStates/NintendoSwitch_OemController_State.*` | NS1 の入力レポート 0x30 の構造と中立の状態 |
| `Common/SerialPABotBase/SerialPABotBase_Protocol_IDs.h` | プログラム ID・コントローラー ID |
| `Common/CRC32/*` | CRC32C（ESP32 は汎用版 `pabb_CRC32_Basic.c`、x86 のホスト試験は SSE4.2 版） |
| `Common/Cpp/StreamConnections/{PollingStreamConnections,StreamInterface}.h` | 通信層の抽象 |
| `Common/Compiler.h` | コンパイラーごとの定義 |

## 公開されていないため AutoNSW で書いたもの

`PABB2_FIRMWARE` を定義すると、通信層は次のファイルを読む。公式ファームウェアの実装は非公開なので、
`src/platform/common/` に同じ名前で独自に用意した。

- `PabbTime.h`（時刻の型）、`LocalMutex.h`（排他）、`Tools/ResetListener.h`（セッションの張り直しの通知）、
  `PABotBase2_Config.h`（バッファの大きさ）

## 更新のしかた

`external/ref/Arduino-Source` を新しいコミットにしてから、上の表のファイルを `git show <commit>:<path>` で写し直し、
このファイルのコミットを書き換える。そのあと `tests/host` の試験をすべて通す。
