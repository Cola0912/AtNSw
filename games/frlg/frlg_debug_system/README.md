# frlg_debug_system

Switch 版ポケットモンスター ファイアレッド・リーフグリーン（日本語版）に、任意コード実行（ACE）と既存のバイナリエディタ（flag3 RAM writer）を使って、ゲーム内デバッグシステムを導入するための開発一式。
本体の改造・CFW・ROM の書き換えは使わない。実機への導入はゲーム内の操作と ACE だけで行う。

- 仕様: [SPEC.md](SPEC.md)
- 調査: [RESEARCH.md](RESEARCH.md)
- アドレス: [docs/addresses.md](docs/addresses.md)、実体は `profiles/<版>/profile.json`（版ごとに一元管理）
- メモリ配置: [docs/memory_map.md](docs/memory_map.md)
- 設計: [docs/architecture.md](docs/architecture.md)

## 確かさの表し方

すべての事実に次のどれかを付ける。`derived` と `unknown` は、実機で確かめるまで書き込みに使わない。

| 記号 | 意味 |
|---|---|
| `confirmed_device` | Switch 実機で確かめた |
| `confirmed_emulator` | エミュレーターで確かめた（Switch 版の確認にはならない） |
| `source` | 資料に明記されている |
| `derived` | 資料と pokefirered（英語版）から推定した |
| `unknown` | 未確定 |

## 公開しないもの

ゲーム由来のデータ（ROM の中身、エディタのボックス名、flag3 の機械語とその逆アセンブル）は、このフォルダに入れない。
それらは `games/frlg/data/research/ace/`（git に入れない）に置き、道具は実行時にそこから読む。

## 試験

```powershell
python -m pytest -q games/frlg/frlg_debug_system/tests
```
