# チャンピオンズ対戦基盤／Claude・Codex 引き継ぎ

## 2026-12-06 JST の作業記録

担当は Codex。FRLG と並行する独立プロジェクトの初回実装。編集先は champions_rl 配下、共通の入口は親ディレクトリの「作業記録.md」。今回の対戦と評価はすべてローカルで実行した。

### 現行シーズンと対戦形式

公式のランクバトル M-9 は 2026-12-02 11:00 ～ 2027-01-06 10:59 JST、レギュレーションは M-D。シングルとダブルがある。参加可能なポケモンと大会ごとの詳細は公式の対象一覧・ゲーム内の「ルールを確認」を参照する。[公式シーズン告知](https://news.pokemon-home.com/en/page/884.html)

初回はシングルを採用。Showdown の gen9championsbssregmd で6匹を登録し、3匹を順番付きで選出する。レベル50、種族の重複と同一道具の重複に制限がある。チーム全体を TeamValidator で検証してから学習を開始する。技の優先度・素早さによる行動順、交代、PP、状態異常、天候、特性、道具、メガシンカ、勝敗は同じ対戦エンジンが処理する。ダブルの M-D 形式も上流にあるが、今回の方策・行動生成・評価はシングル専用。[対戦形式の固定版](https://github.com/smogon/pokemon-showdown/blob/7aa073fb2e466ad984fa24619312f87e42543a46/config/formats.ts)

### データと計算

data/gen3.json ～ gen9.json と data/champions.json に、各環境の標準種・フォルム、タイプ、種族値、特性、技候補、技の物理特殊・威力・命中・PP・優先度・対象、道具とタイプ相性を保存した。キーは Showdown ID、日本語名・説明は上流の翻訳状況により英語へフォールバックする。技候補は各世代の取得経路から作る。個々の技の組み合わせやシーズンの登録可否はチーム検証で判断する。タイプ表の damageTaken は攻撃タイプをキーに 0 等倍、1 弱点、2 半減、3 無効。原表には状態異常などのキーも含まれる。

図鑑の件数はフォルム込みで順に392、530、701、858、1,014、814、911、424。各世代は Showdown の代表ルールに対応し、同世代の各ソフト固有の出現場所・ストーリー・バージョン別入手経路は対象外。Champions は独立した mod を使う。[データ・翻訳の出典](https://github.com/smogon/pokemon-showdown/tree/7aa073fb2e466ad984fa24619312f87e42543a46/data)

damage.js は世代別 Smogon Damage Calculator を利用する。Champions は専用世代を指定し、evs 欄には能力ポイントを入力する。各能力 0～32、合計66まで。example.json を複製して攻撃側・防御側・技を変更できる。英語名を使用。天候等は field、急所等は moveOptions に渡す。結果はダメージ幅、乱数別ダメージ、相手の最大HP、計算条件を含む。命中判定を含む期待値ではなく命中時の値。例はかえんほうしゃで HP187 に134～162ダメージ。通常ヒットの全16乱数について独立の Showdown 計算と一致。全技や実機との差分検証は今後の課題。[計算実装の固定版](https://github.com/smogon/damage-calc/tree/70dfff311e16ec61a71c6d1cbf315b5e7cfb1a8b/calc)

### 学習・評価

train.js は表形式の初回訪問モンテカルロ制御を使う。終局報酬は勝ち+1、負け−1、引き分け0。探索率0.22。状態は場の双方の種・フォルムと通常行動／死に出しの区別。学習する行動は使用可能な技、メガシンカ付きの技、控えへの交代。初期選出は両陣営ともランダム。両者が同じ固定6匹と固定技・道具を使い、相手は毎手合法な選択肢から一様に選ぶ。HP残量・状態異常・相手の見せ合い構成を方策の状態には含めていない。

2,000戦（seed 1～2000）で98状態を学習。評価は別の seed 100000000～100000299 を使い、比較する両方策で初期条件を揃えた。保存方策は253勝47敗、ランダム方策は136勝164敗。保存済み policy.json を読み直した別プロセスでも再現。評価集計は evaluation.json。未見の構築、対人戦、実機ランクマッチでの勝率は未測定。

### 現在の環境で再実行

PowerShell でこのフォルダーに移動して実行する。train は policy.json と evaluation.json を更新するため、過去実験と比較する場合は先に両ファイルを別名で保存する。

~~~powershell
Set-Location F:\AutoNSW\games\champions
node dex.js
node damage.js example.json
npm.cmd test
node train.js eval 300
node train.js train 2000 300
~~~

### 上流から再構築

Git と Node.js 22.18 以上を使用する。今回のホストは 22.14.0 で、Showdown のエンジンバージョン警告が出たがビルド・学習・検証が通った。既存の vendor は固定リビジョンにある。以下は vendor が空の新規作業コピー用。

~~~powershell
git clone https://github.com/smogon/pokemon-showdown vendor/pokemon-showdown
git -C vendor/pokemon-showdown checkout 7aa073fb2e466ad984fa24619312f87e42543a46
git clone https://github.com/smogon/damage-calc vendor/damage-calc
git -C vendor/damage-calc checkout 70dfff311e16ec61a71c6d1cbf315b5e7cfb1a8b
Push-Location vendor/pokemon-showdown
npm.cmd ci --omit=dev --no-audit --no-fund
node build
Pop-Location
node build-calc.js
node dex.js
npm.cmd test
~~~

### Claude・Codex の次回作業

作業開始時に親の作業記録とこのファイルの末尾を読み、作業中の担当・対象ファイルを確認する。節目ごとに日付、変更理由、実行コマンド、結果、未確認項目を追記する。FRLG と共有するキャプチャ・コントローラーに接続する作業は、先に利用状況を記録・調整する。

次の評価課題は固定6匹への適応と一般化の切り分け。相手の構築を学習用と評価用に分け、タイプ相性で選ぶ相手とも対戦させる。その後、HP・状態異常・既知の技・選出を観測と行動に追加する。ダブルでは2体同時の合法手、技の対象、同じ控えへの二重交代制約を別途実装する。実機観測と入力接続は未着手。

### 2026-12-06 JST 追記　作品単位の全国図鑑（Codex）

ユーザーの「第3世代から」はゲームタイトルの範囲を指す。ルビーとサファイア、FR と LG を個別の作品として検索する。ポケモンの母集団は全国図鑑全種。既存の世代別対戦データは対戦エンジン用として併用する。

PokéAPI 固定版の CSV 全187表を data/pokemon.sqlite3 に取り込んだ。全国図鑑 No.1～1025 の連番を確認。pokemon テーブルは能力等を持つ個体データ1,351行、pokemon_forms は外観差などを含む1,579行。種・フォルム、名称、種族値、タイプ、特性、過去の変更、進化条件、タマゴグループ、図鑑説明、学習技・習得方法、出現場所・条件、所持道具などの原表を SQL で利用できる。作品検索は第3世代以降の44バージョン（コロシアム・XD・DLCの版別レコードを含む）。[原データ](https://github.com/PokeAPI/pokeapi/tree/5787c890a4d0650e4c624bf1d17e5e7286b4500c/data/v2/csv)

~~~powershell
Set-Location F:\AutoNSW\games\champions
python titles.py titles
python titles.py lookup ルビー ザングース
python titles.py lookup sapphire 335
python titles.py lookup チャンピオンズ ヒードラン
~~~

検索結果の national_variants は全国図鑑側の全形態で、各作品への登場可否を表さない。末尾 current は原資料の現行値。過去値の原表は pokemon_stats_past、pokemon_types_past、pokemon_abilities_past。野生出現と図鑑説明は版別、技は原資料の版グループ別。空欄は資料に該当行がないことを示す。配布・交換・転送を含む入手可否の判定には使わない。チャンピオンズの対戦用フォーム・習得技は champions_battle_forms を参照する。

検証ではザングースのルビー野生出現4行、サファイア0行、両作の技習得50行を確認。チャンピオンズのメガヒードランの技候補、ルビー指定でも全国No.1025を検索できること、DB整合性、既存テスト5件を確認した。学習済み方策の更新は行っていない。

DBを再構築するには、現在のチェックアウトで python titles.py build を実行する。新規コピーでは以下で原資料を復元する。

~~~powershell
git clone --filter=blob:none --sparse https://github.com/PokeAPI/pokeapi vendor/pokeapi
git -C vendor/pokeapi checkout 5787c890a4d0650e4c624bf1d17e5e7286b4500c
git -C vendor/pokeapi sparse-checkout set data/v2/csv
python titles.py build
~~~

### 2026-12-06 JST　学習用公開対戦ログの調査（Codex）

Showdown の search.json に format=gen9championsbssregmd または gen9championsvgc2026regmd を指定。公開結果の id から https://replay.pokemonshowdown.com/{id}.json を取得し、formatid・ターン・勝敗を検証。data/replay_samples に形式別1戦の主要イベント抜粋を保存した。BSS の 2724827827 は8ターン、技13件。VGC の 2724826767 は7ターン、技20件。switch には先発と死に出しも含まれる。抜粋は状態復元用の完全ログではない。学習取り込み時は source の原ログを利用する。

今回のBSS検索先頭51件のうち39件に名前が bot を含む参加者がいた。名前による目安であり、プレイヤー種別の確定ラベルではない。模倣学習では投稿者・対戦者の偏り、強制交代や技が出る前のひんし、同一リプレイの分割漏れに注意する。別の候補は Hugging Face の cameronangliss/vgc-battle-logs（過去ルールのダブル）と MunchStats の実機使用率。今回は取得可能性の調査で、既存方策の再学習は行っていない。

### 2026-12-06 JST　M-Dシングル公開ログを使った初回学習（Codex）

実験先は runs/replay-md-01。公開リプレイ101戦をID重複排除して保存。Botを名前に含む側の手、変身・イリュージョンの候補を含む対戦、結果不明や行動を抽出できない対戦などを除き、77戦から635件（同一試合内で対面・行動を重複排除）を採用した。ターン開始時の対面に、実行された技・メガシンカ付き技・技の前に確認できた任意交代の候補を対応付けた。これは公開情報に基づく近似で、構築と投稿者の偏りがある。

公開ログの行動頻度で対面別の行動価値を初期化し、自分側の種が同じ場合は対面をまたぐ弱い初期値も利用した。実際の強化学習で更新された初期化済みの状態・行動ペアは28。固定6匹・対ランダムで4,000戦。ログ初期化なしの対照も同じseed 40001～44000で4,000戦。双方とも新規方策として作成、以前の方策は比較対象として保管した。

評価は未学習の共通seed 110000000～110000499で各500戦。公開ログ＋強化学習440勝、同数の強化学習のみ439勝、公開ログのみ259勝、旧方策426勝、ランダム261勝。全条件引き分け0。公開ログ導入の差は1勝で、効果の確証には至らない。異なる構築・対人・実機は未評価。従来の自動テスト5件成功。

再現は champions_rl から python runs/replay-md-01/fetch.py（requests使用、ids.json固定、取得済みならスキップ）、node runs/replay-md-01/experiment.js。実験フォルダ内の policy.json と results.json に出力する。

### 2026-12-06 JST　M-D シングル構築探索・採用（Codex）

公式M-9告知（https://news.pokemon-home.com/en/page/884.html）と公開ログ101件の見せ合いを参照。種族の組み合わせから6候補を手設計し、持ち物・技・配分を含む全チームをM-DのTeamValidatorで検証。train.js の play に任意の双方の構築・局面評価を渡せるよう拡張し、既存呼び出しの既定値を保持した。6候補それぞれ同一seedで1,600戦、合計9,600戦を新規学習。技威力・相性などのスコアに終局報酬から学ぶ行動価値を加算。相手は5構築で、75%が相性・技威力を使う方策（12%探索）、25%がランダム。両者の6→3選出はランダム。

選定320戦の勝数は晴れ224、ボーマンダ攻撃223、先制技217、ラティオス217、鋼フェアリー212、旧構築175。最多勝の晴れを選び、学習・選定と異なる6匹の組み合わせ4種類に各160戦、同一条件で比較した。晴れ429/640、同じ予算で学び直した旧構築328/640、旧構築と前回の保存方策126/640。晴れを採用。採用後、別seedで保存ファイルから421/640を再確認。対人・実機評価は未実施。4種類は手設計で、種族や個体設定は学習時と一部共通。次点とは選定段階で1勝差であり最適性未確定。

採用構築はリザードンY、フシギバナ、ガブリアス、アシレーヌ、ドドゲザン、ミミッキュ。正確な技・道具・性格・能力ポイントは runs/team-md-01/team.txt、方策と構築は adopted.json、結果は results.json と confirmation.json。採用モデル起動は champions_rl から npm.cmd run battle:adopted、別seedでの確認は npm.cmd run battle:adopted -- 740000。探索再現は node runs/team-md-01/search.js。既存モデルを比較用に保存、自動テスト5件成功。

### 2026-12-06 JST　見せ合い選出の学習と採用（Codex）

採用していた晴れと前回次点のメガボーマンダ構築の2種類について、相手の公開種族6匹だけを参照し、先発1＋順序を区別しない控え2の60候補を比較する選出器を実装。種ごとの先発・採用、タイプ相性や3匹のカバー範囲を特徴とする線形モデルで、各4,000戦の終局報酬を学習した。対戦中の方策は固定（晴れは保存値を利用。次点は以前と同じ条件の1,600戦で再現）。相手の選出は一様ランダムとタイプ相性を半数ずつ、対戦中の判断は前回通り。探索用5構築、評価4構築、追加検証4構築は6匹の組み合わせが異なり、種や技セットを共有する。特定の対戦相手への有利不利は残る。

各段階800戦。勝数はランダム／タイプ相性／学習選出の順。晴れは評価578/526/663、追加検証551/507/477で安定せず。メガボーマンダは評価502/577/675、追加検証506/606/720。採用条件は両ベースラインに対し前半・後半とも勝数増、同一seedの勝ち差の近似95%区間下限が正、かつ別4構築の追加検証でも通過。通過したメガボーマンダ＋学習選出を採用。晴れ構築の旧方策と旧評価手順は runs/team-md-01 に保管。実機・対人は未評価。

実行は champions_rl で npm.cmd run battle:adopted（新方策675/800を再現）。6匹から推論する例は node runs/preview-md-01/adopted.js pick Heatran Rotom-Wash Garchomp Mimikyu Gholdengo Golisopod（英語種名6個、出力先頭が先発）。モデルと構築は runs/preview-md-01/rush-model.json と team.txt。再学習は node runs/preview-md-01/preview.js sun または rush、追加検証はそれぞれ末尾に confirm を追加する。結果は各構築の -result.json と -confirmation.json。既存自動テスト5件成功、両構築と評価4相手で60候補の一意性・選出内重複なしを確認。旧晴れ方策の評価は node runs/team-md-01/search.js adopted。

### 2026-12-06 JST　ユーザー指定の長期目標（Codex）

チャンピオンズ実機の公式ランクバトル・シングルでトレーナーランキング1位を取る。到達を記録する際はシーズン、日時、ゲーム内順位、レート、使用構築・方策の版、順位の確認画面を残す。シーズン中の最高順位と終了時の最終順位をそれぞれ記録する。現状はシミュレーターの選出評価まで。実機での対戦・順位は未検証。

次の検証対象は実機録画1試合。見せ合い6匹、各ターンで見えたHP・状態・行動候補から、採用方策の選出と技・交代を再現できるか確認する。読み取りが難しい場面や、シミュレーター内部情報に依存した判断を記録し、実機評価への課題として共有する。

### 2026-12-06 JST　ユーザー提供の実機AI事例（Codex）

動画 https://www.youtube.com/watch?v=ZXoP4k9W6vg&t=16s 。投稿者「消されたくないAI」の説明欄によれば、ずんだもんAIがシーズンM-7の実機ダブルで構築・選出・行動を決定し、期間中1位（2266.575）、最終700位台。構築はM-3ダブル33位・242位のパーティを使用したと記載。順位・操作過程は投稿者報告であり独立検証していない。公式プレビュー画像では16秒付近は導入、2分22秒付近にパーティの表示を確認。説明欄の章は0:32仕組み、2:09初戦、8:22構築、14:00首位をかけた対戦、19:43最終順位。案件の目標は実機シングルのまま。この動画は手法・記録方法の参考。シングル実機1試合の通し検証は引き続き未実施。

### 2026-12-06 JST　実機入力・映像の初回確認（Codex）
OBS経由の映像を autonsw/capture.py の index 3 で確認。HOME上のファイアレッドからCOM4経由で右3回を送信し、チャンピオンズへのカーソル移動を映像で検証。Aを1回送りユーザー選択画面に到達。cola／まかぐの2ユーザーが表示され、選択前で停止。証跡は work/champions_selected.png と work/champions_launch.png。COM4とカメラを解放。

### 2026-12-06 15:40 JST　リポジトリの整理（Claude）
ユーザーの指示で F:\AutoNSW を GitHub の Cola0912/AutoNSW（非公開）にまとめた。champions_rl は games/champions に移した（中身は変えていない。作業場所は F:\AutoNSW\games\champions）。共通の autonsw は lib/autonsw（capture.py・pabb2.py はここ）。vendor/ の3つはサブモジュール、data/pokemon.sqlite3 はリポジトリに含めない（PokéAPI の CSV から作り直せる）。

### 2026-12-06　cola実機編成（Codex）
チーム1の1番手にドラパルト、2番手にミミッキュを登録。3番手は既存アシレーヌ。ボックス98/100から、未登録・使用不可技2個のスターミー1匹をHOMEに帰し、完了表示を確認。次にボーマンダ、サーフゴー、ルカリオを探す。既存パーティ組み替え・HOME遠征・利用機会の薄い個体による空き確保はユーザー承認済み。
