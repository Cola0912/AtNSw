# tools/installer — 実機に送り込む道具

ゲームは Switch 版の日本語ファイアレッド（実機・改造なし）。PC からはコントローラーのボタンだけで
データを送る（1 バイト 33 ms ＝ 30 B/s）。

## 入口

| 道具 | はたらき |
|---|---|
| `boot.py` | 立ち上げの共通手順。`open_v2_module()` がキャッシュ → だめなら ACE から入れ直す |
| `hexpad2_io.py` | 画面に出る 16 進エディタ（hexpad v2）との会話。dump / write / hash / call / copy |
| `fastio.py` | まとまったデータを送る。`send_sparse()` は違う所だけ送る。失敗したら間隔を広げる |
| `modules.py` | RAM の区画（A/B/AB/C/D/H）と台帳。重なりを拒否し、キャッシュの札を作る |

## 組み立てる物

| 道具 | 出来る物 |
|---|---|
| `install_resident.py` | 常駐コード（VBlank フック、B+SELECT で起きる） |
| `install_launcher2.py` | ボックス名 ACE から常駐コードを入れる小さな橋 |
| `install_stage1.py` | セーブの中の受け口（キャッシュの札を見て、合えばそのまま呼ぶ） |
| `install_fastboot.py` / `install_fastin.py` | 受信部（ヘッダーと検証つき／生のまま） |
| `install_v2_ram.py` | hexpad v2 本体（992 バイト） |
| `install_npc.py` | NPC から呼ばれる飛び台（印を立てる／セーブの stage1 を呼ぶ） |
| `install_gift.py` | 箱の空き枠にポケモンを入れる飛び台 |

## ゲームの中身を扱う

| 道具 | はたらき |
|---|---|
| `ramscript.py` | RamScript（NPC に話しかけたとき走るスクリプト）の組み立てと書き込み |
| `gametext.py` | 日本語 → ゲームの文字コード |
| `objects.py` | いまのマップに出ている NPC の一覧（番号・座標） |
| `walk.py` | ぶつかった所を壁として覚えながら歩く |
| `pokemon.py` | ポケモン 1 匹ぶん（80 バイト）の読み書きと、配布用に作る `make()` |
| `give_mon.py` | 作った 1 匹を箱の空き枠に入れる（`--dex` で図鑑の旗も） |
| `dex.py` | 図鑑の「見た（3 か所）・捕まえた」の旗 |
| `migrate_save.py` | セーブの中の置き場所の控え・確認・書き換え |

## よく使う流れ

```powershell
python frlg_debug_system/tests/device/run_device_cache.py          # v2 を開いて確かめる
python frlg_debug_system/tests/device/run_device_npc.py --obj 4 --walk   # 独自 NPC
python frlg_debug_system/tools/installer/give_mon.py --species 151 --level 5 --shiny
```

## 触らない所

箱 1 の 16〜19 番目、箱 3 の 2・3 番目（ピカチュウと 0xFFC9）、箱 12〜14、
SaveBlock2+0xC98〜0xE17（完成版エディタ）、SaveBlock2+0xF20 以降（暗号の鍵）。
