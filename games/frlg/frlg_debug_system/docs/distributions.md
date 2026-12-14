# 配信ポケモン（第 3 世代）とふしぎなおくりもの

- 2026-12-12 ユーザー「当時の配信限定ポケモンも全部再現して」。答え: 色は「色違いにせず再現」、地域は「海外の配信も含める」、
  入れ方は「ホームに移したら次を入れる」。
- 2026-12-13 ユーザー「エンテイとライコウとか、ホウオウ、ルギアとかイベント入手のポケモンも全部ね」「アンノーンも全部の種類作って」
  「配信のフラグも用意して。不思議なおくりもののカードとか」。

## 組み立て

- `tools/installer/dist3.py`（実機に触らない）、検査は `tools/installer/dist3_check.py`
- 一覧（PKHeX master から書き写し、`data/events/` に置く。gitignore）:
  `wc3_common_jp_eggs.csv`（80）・`wc3_international.csv`（97）・`pcjp.csv`（58）・`pcny.csv`（50）＝ 285 匹
- 書き込みは `tests/device/run_device_shiny_dex.py --batch dist1`（先の 178 匹）/ `--batch dist2`（残り 107 匹）

## 決まり

- PID と個体値は配信の作り方どおり（PKHeX CommonEvent3・MystryMew・ChannelJirachi・PCJPFifthAnniversary・EncounterGift3*）。
  乱数の始まり（seed）は配信の決まりの範囲（16 ビット・0〜213・ミュウの表・配信機の結果に合う物など）から選び、
  個体値の合計が高い方から 12 個の中から 1 つ選ぶ（全部同じ PID にならないように）。範囲の外は使わない。
- 32 ビットの seed を使う配信（BACD_U・BACD_U_AX・Method_2）は 20 万個、チャンネルのジラーチは 2 万個から選ぶ。
- 親の性別は seed の 5 回目（E）・6 回目（F）の呼び出しから（RandD3 / RandS3 / RandS7 / RandSG15）。この対応は
  PKHeX の説明から組んだもので、PKHeX の GetGender の全文は読んでいない。
- タマゴは孵した体（ホームはタマゴを受け取らない）。ルビーだけの配信はルビーで孵した体（親 `RUBY_TRAINER`、
  出会った場所 32）、ほかはこの記録で孵した体（出会った場所 146 = 4 の島）。どちらも Lv5・出会ったレベル 0・なつき度 120。
- ボールはモンスターボール、配信の出会った場所は 255。言語の指定が無い配信（Aura のミュウ・CHANNEL のジラーチ）は英語。
- PCNY の ID は 1〜2999 から、PCJP の親の名前は 6 都市（6 回目はサッポロ以外の 5 都市）から選ぶ。

## チケットとふしぎなカード

- `tests/device/run_device_ticket_flags.py`: しんぴのチケット・オーロラチケットをだいじなものに足し、
  FLAG_SYS_MYSTERY_GIFT_ENABLED・FLAG_ENABLE_SHIP_NAVEL_ROCK / BIRTH_ISLAND・FLAG_RECEIVED_*_TICKET を立てる。
- ふしぎなカード本体（SaveBlock1+0x3120〜）は今は書かない。ゲームはカードを正しいと認めるのに RamScript
  （SaveBlock1+0x361C〜）も正しいことを求め（ValidateSavedWonderCard → ValidateRamScript）、RamScript の場所には v2 エディタが
  入っている。RamScript を正しい形にすると、配達員に話しかけたとき v2 を台本として走らせてしまう（trywondercardscript）。

## 2026-12-13 HOME に送れるか（実機）

- HOME（Ver.4.1.0）の GBA シリーズれんどうは、出身が FR/LG でない個体を送れない（タマゴの絵に🚫）。
  配信のうちルビー・サファイア出身の 149 匹はすべてこれ。FR で孵した体のタマゴ配信は送れる（なみのり を覚えた
  Pichu Egg with Surf は ひでんわざ で送れない）。詳しくは `tools/installer/home_rules.py`、実機の確かめは
  `tools/device/home_check.py`。
