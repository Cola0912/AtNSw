@ 初代レッド戦: RamScript の中から呼ばれ、e-Reader 型のトレーナー戦を始めて、相手の手持ちを 6 匹に差し替える。
@
@ 呼ばれ方（tools/red_event/module_builder.py が組む）:
@   スクリプト  callasm 0x081C73B1  A0 E1  <ここ>
@   ScrCmd_callasm（0x0806D00C）は ScriptReadWord のあと _call_via_r0 を呼ぶ。ScriptReadWord を出たとき
@   r2 = 引数の 3 バイト目の番地、r3 = ScriptContext（r1 は戻り先なので使えない。2026-12-13 エミュで固まって分かった）。
@   0x081C73B0 は ROM の _call_via_r2（bx r2）。引数の 3 バイト目を 4 バイト境界に置くので ARM で入り、
@   引数の残り 1C 08 と次の A0 E1 が 1 つの命令 0xE1A0081C（mov r0, r12, lsl r8。害なし）になる。
@   その次（下の entry）から、ARM で自分の番地を r1 に取り、Thumb に切り替える。
@
@ SaveBlock1 は戦闘に入るたびに 0〜124 バイト動く（SetSaveBlocksPointers）。だからこのコードは
@ どこに置かれても動くように書く（番地はすべて入口 r6 からの差か、固定の RAM・ROM の番地）。
@
@ 番地（switch_jp_fr、docs/red_event_research.md）
    .equ SB2PTR,          0x0300423C   @ gSaveBlock2Ptr
    .equ VAR_8004,        0x02036FF0   @ gSpecialVar_0x8004
    .equ START_SPECIAL,   0x080EB159   @ StartSpecialBattle（Thumb）
    .equ ENEMY_PARTY,     0x02023F88   @ gEnemyParty
    .equ EREADER_OFF,     0x4A0        @ SB2 の battleTower.ereaderTrainer
@ --defsym で渡すもの
@   HDR_OFF    入口から見た、e-Reader トレーナーの見出し（12 バイト）の位置
@   PARTY_OFF  SB2 の中の、レッドの手持ち（100 バイト × 数）の位置
@   PARTY_LEN  手持ちのバイト数
@   RESUME_OFF 入口から見た、戦闘のあとに続ける位置（waitstate の命令）
@   HOOK_BASE  戦闘中の常駐コードを読み込む先（gSaveDataBuffer の中。battle_hook.s の説明）
@ 常駐コードはフラッシュの区画 30 に入っている（tools/red_event/pack_flash.py）。見出し +0x30 に入口、+0x34 に saved の番地。
@ 区画に 'RED' 版 2 が無ければ、常駐は入れずに戦闘だけ始める（絵も肩書きも FRLG のまま）。
    .equ INTR_VBLANK,     0x03002740   @ gIntrTable の VBlank の口
    .equ READ_FLASH,      0x081C6071   @ ReadFlash(区画, 位置, 写し先, 長さ)
    .equ MAGIC,           0x02444552   @ 'RED' 版 2
    .equ RESET_MAP_MUSIC, 0x08074A01   @ ResetMapMusic（sMapMusicState = 0 など）
    .equ PLAY_CHOSEN_BGM, 0x08046EDD   @ PlayMapChosenOrBattleBGM(曲)。e-Reader 型は 0（普通のトレーナー戦の曲）で呼ばれる
    .equ PLTT_UNFADED,    0x02037128   @ gPlttBufferUnfaded（続く 0x400 バイトが gPlttBufferFaded）

    .text
    .arm
    .global entry
entry:
    sub     r1, pc, #8              @ r1 = entry（ARM の pc は 8 先を指す）
    add     r12, pc, #1             @ pc は entry+12 を指す → Thumb で entry+12 へ
    bx      r12

    .thumb
    .syntax unified
thumb_start:
    push    {r4-r7, lr}
    adds    r7, r3, #0              @ ScriptContext
    adds    r6, r1, #0              @ 入口の番地（スクリプトの中）

    @ e-Reader トレーナーの見出し（unk0・クラス・連勝数・名前 8・ID・EasyChat 18 語）を SB2 へ写す
    ldr     r0, =SB2PTR
    ldr     r0, [r0]
    ldr     r1, =EREADER_OFF
    adds    r1, r0, r1              @ 写し先
    ldr     r2, =HDR_OFF
    adds    r2, r6, r2              @ 写し元
    movs    r3, #0x34               @ 見出し 0x34 バイト（EasyChat の空の語まで）
1:  ldrb    r4, [r2]
    strb    r4, [r1]
    adds    r2, #1
    adds    r1, #1
    subs    r3, #1
    bne     1b

    @ VAR_0x8004 = 2（e-Reader トレーナー戦）
    ldr     r0, =VAR_8004
    movs    r1, #2
    strh    r1, [r0]

    @ StartSpecialBattle（相手の 3 匹を作り、画面の切り替えと曲を始める。戦闘はまだ始まらない）
    @ 「画面が一瞬モノクロになる」: unfaded と faded の 1024 色を 4 階調（0・10・21・31）の灰色にする。
    @ 戦闘への切り替えの間はこの色のまま。戦闘のあとはフィールドを作り直すので元の色に戻る
    ldr     r0, =PLTT_UNFADED
    movs    r1, #1
    lsls    r1, r1, #10             @ 1024 色
3:  ldrh    r2, [r0]
    movs    r5, #31
    adds    r3, r2, #0
    ands    r3, r5                  @ 赤
    lsrs    r4, r2, #5
    ands    r4, r5                  @ 緑
    lsrs    r2, r2, #10
    ands    r2, r5                  @ 青
    adds    r3, r3, r4
    adds    r3, r3, r4
    adds    r3, r3, r2              @ 赤 + 2 緑 + 青（0〜124）
    lsrs    r3, r3, #5              @ 段 0〜3
    movs    r4, #10
    muls    r4, r3, r4
    lsrs    r3, r3, #1
    adds    r4, r4, r3              @ 0・10・21・31
    lsls    r3, r4, #5
    orrs    r3, r4
    lsls    r4, r4, #10
    orrs    r3, r4
    strh    r3, [r0]
    adds    r0, #2
    subs    r1, #1
    bne     3b
    ldr     r2, =START_SPECIAL
    bl      call_r2
    .if BGM_SONG
    ldr     r0, =BGM_SONG               @ 曲を差し替える（同じフレームなので、元の曲は鳴らない）
    ldr     r2, =PLAY_CHOSEN_BGM
    .else
    @ 初代の曲は下で常駐（field_start）が鳴らす。ゲームの PlayNewMapMusic はその場では鳴らさず「次のフレームの
    @ MapMusicMain で鳴らす」予約をするだけなので、予約を消す（m4aMPlayStop で止めても次のフレームで鳴り出し、
    @ ボールが転がる切り替えの間ずっと第 3 世代の曲が流れた。ユーザーの指摘 2026-12-14）。前の曲は m4aMPlayAllStop 済み
    ldr     r2, =RESET_MAP_MUSIC
    .endif
    bl      call_r2

    @ 相手の手持ちを、SB2 に置いた 6 匹に差し替える（暗号・検査値つきの 100 バイトそのまま）
    ldr     r0, =SB2PTR
    ldr     r0, [r0]
    ldr     r1, =PARTY_OFF
    adds    r0, r0, r1              @ 写し元
    ldr     r1, =ENEMY_PARTY        @ 写し先
    ldr     r2, =PARTY_LEN
2:  ldrb    r3, [r0]
    strb    r3, [r1]
    adds    r0, #1
    adds    r1, #1
    subs    r2, #1
    bne     2b

    @ 戦闘中の常駐コードを入れる
    ldr     r4, =HOOK_BASE
    ldr     r0, =INTR_VBLANK
    ldr     r5, [r0]                @ r5 = いまの VBlank の口
    ldr     r1, [r4]                @ 前に読み込んだものがまだ動いていたら、先に外す
    ldr     r2, =MAGIC
    cmp     r1, r2
    bne     5f
    ldr     r1, [r4, #0x30]
    cmp     r5, r1
    bne     5f
    ldr     r1, [r4, #0x34]
    ldr     r5, [r1]
    str     r5, [r0]
5:  ldr     r0, =READ_FLASH         @ 区画 30 の見出し 0x40 バイト
    mov     r12, r0
    movs    r0, #30
    movs    r1, #0
    adds    r2, r4, #0
    movs    r3, #0x40
    bl      call_r12
    ldr     r1, [r4]
    ldr     r2, =MAGIC
    cmp     r1, r2
    bne     6f                      @ 区画に中身が無い
    ldrh    r3, [r4, #8]
    adds    r3, #0x40               @ 見出し＋常駐コード
    ldr     r0, =READ_FLASH
    mov     r12, r0
    movs    r0, #30
    movs    r1, #0
    adds    r2, r4, #0
    bl      call_r12
    ldr     r1, [r4, #0x34]
    str     r5, [r1]                @ saved = 元の口
    ldr     r1, [r4, #0x30]
    ldr     r0, =INTR_VBLANK
    str     r1, [r0]                @ 口を常駐の入口へ
    .if BGM_SONG == 0
    movs    r2, #0x41
    adds    r2, r2, r4              @ 常駐の頭の field_start: 場面転換の始まりから初代の曲を鳴らす
    bl      call_r2
    .endif
6:
    @ スクリプトの続きを waitstate へ進める（このコードの中身を命令として読ませない）
    ldr     r0, =RESUME_OFF
    adds    r0, r6, r0
    str     r0, [r7, #8]            @ ctx->scriptPtr

    pop     {r4-r7}
    pop     {r0}
    bx      r0

call_r2:
    bx      r2
call_r12:
    bx      r12

    .pool
